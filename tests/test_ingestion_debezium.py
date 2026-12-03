"""Tests de Debezium -> Kafka -> Redis (M1-07).

Le connecteur et la recopie dans Redis sont testés sans Docker (Redis simulé par fakeredis).
Le test de bout en bout (vrai Debezium) se fait avec deploy/debezium/README.md.
Le test de la table PostgreSQL ne tourne que si FG_TEST_PG_DSN est défini (comme la CI).
"""

import json
import os
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import ClassVar

import pytest

from ingestion.cartes_redis import Compteur, boucle, lire, millisecondes, traiter
from ingestion.debezium import (
    COLONNES,
    NOM,
    TOPIC,
    config_connecteur,
    enregistrer,
    etat,
    main,
)

CARTE = "a" * 64
BANQUE = "banque-demo"


# ---------- connecteur ----------

def test_config_minimise_les_donnees():
    c = config_connecteur({"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "secret", "POSTGRES_DB": "fg"})
    assert c["database.user"] == "u" and c["database.password"] == "secret" and c["database.dbname"] == "fg"
    assert c["table.include.list"] == "public.cartes"
    colonnes = {x.rsplit(".", 1)[1] for x in c["column.include.list"].split(",")}
    assert colonnes == set(COLONNES) == {"card_id", "tenant_id", "statut", "modifie_le"}  # ni client_id, ni 4 chiffres
    assert c["plugin.name"] == "pgoutput"


def test_nom_du_topic():
    c = config_connecteur({})
    remplacement = c["transforms.route.replacement"].replace("$1", r"\1")
    assert re.sub(c["transforms.route.regex"], remplacement, "oltp.public.cartes") == TOPIC == "oltp.banque.cartes"
    assert c["topic.prefix"] == "oltp"


class FauxConnect(BaseHTTPRequestHandler):
    recu: ClassVar[list] = []

    def _repondre(self, corps):
        donnees = json.dumps(corps).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(donnees)))
        self.end_headers()
        self.wfile.write(donnees)

    def do_PUT(self):
        longueur = int(self.headers["Content-Length"])
        FauxConnect.recu.append(("PUT", self.path, json.loads(self.rfile.read(longueur))))
        self._repondre({"name": NOM})

    def do_GET(self):
        FauxConnect.recu.append(("GET", self.path, None))
        self._repondre({"connector": {"state": "RUNNING"}, "tasks": [{"state": "RUNNING"}]})

    def log_message(self, *args):
        pass


@pytest.fixture
def connect():
    serveur = HTTPServer(("127.0.0.1", 0), FauxConnect)
    fil = threading.Thread(target=serveur.serve_forever, daemon=True)
    fil.start()
    FauxConnect.recu = []
    yield f"http://127.0.0.1:{serveur.server_port}"
    serveur.shutdown()


def test_enregistrer_et_etat(connect):
    enregistrer(connect, {"a": "b"})
    enregistrer(connect, {"a": "b"})  # relance : même PUT, pas de doublon
    assert FauxConnect.recu == [("PUT", f"/connectors/{NOM}/config", {"a": "b"})] * 2
    assert etat(connect)["connector"]["state"] == "RUNNING"


def test_main_etat(connect, capsys):
    assert main(["--connect", connect, "--etat"]) == 0
    assert "RUNNING" in capsys.readouterr().out


def test_main_debezium_injoignable(capsys):
    assert main(["--connect", "http://127.0.0.1:9", "--etat"]) == 1
    assert "injoignable" in capsys.readouterr().err


def test_main_base_injoignable(capsys):
    pytest.importorskip("psycopg")
    assert main(["--connect", "http://127.0.0.1:9", "--dsn", "host=127.0.0.1 port=9 connect_timeout=1"]) == 1
    assert "base clients" in capsys.readouterr().err


# ---------- recopie dans Redis ----------

@pytest.fixture
def r():
    fakeredis = pytest.importorskip("fakeredis")
    return fakeredis.FakeRedis(decode_responses=True)


def changement(statut="bloquee", op="u", supprime=False, banque=BANQUE, carte=CARTE, **autres):
    c = {"card_id": carte, "tenant_id": banque, "statut": statut, "modifie_le": "2026-12-03T13:55:00.250000Z",
         "__op": op, "__source_ts_ms": 1796306100250, "__deleted": "true" if supprime else "false"}
    c.update(autres)
    return c


def test_blocage_arrive_dans_redis(r):
    action, _ = traiter(r, changement("active", op="r"))  # état initial (premier démarrage de Debezium)
    assert action == "maj" and r.hget(f"{BANQUE}:carte:{CARTE}", "statut") == "active"
    action, delai = traiter(r, changement("bloquee"))
    assert action == "maj"
    assert r.hgetall(f"{BANQUE}:carte:{CARTE}") == {"statut": "bloquee", "modifie_le": "1796306100250"}
    assert delai is not None


def test_l_api_refuse_la_carte_bloquee(r):
    """Ce que Debezium écrit est bien lu par /score (docs/redis_keys.md, clé 1)."""
    from api.redis_etat import EtatCartesRedis

    traiter(r, changement("bloquee"))
    tx = SimpleNamespace(card_id=CARTE, event_time=1796306200000, transaction_id="t1", merchant="m", category="c")
    fiche = EtatCartesRedis(r).contexte(BANQUE, tx)["fiche"]
    assert fiche["statut"] == "bloquee"


def test_tranche_d_age_conservee(r):
    r.hset(f"{BANQUE}:carte:{CARTE}", mapping={"statut": "active", "tranche_age": "30-39"})
    traiter(r, changement("bloquee"))
    assert r.hgetall(f"{BANQUE}:carte:{CARTE}")["tranche_age"] == "30-39"  # seul le statut change


def test_effacement_rgpd(r):
    traiter(r, changement("active"))
    action, _ = traiter(r, changement("active", op="d", supprime=True))
    assert action == "suppression" and not r.exists(f"{BANQUE}:carte:{CARTE}")


def test_rejouer_ne_change_rien(r):
    for _ in range(3):
        traiter(r, changement("bloquee"))
    assert r.hgetall(f"{BANQUE}:carte:{CARTE}") == {"statut": "bloquee", "modifie_le": "1796306100250"}


def test_banques_separees(r):
    traiter(r, changement("bloquee", banque="banque-2"))
    assert not r.exists(f"{BANQUE}:carte:{CARTE}")
    assert r.hget(f"banque-2:carte:{CARTE}", "statut") == "bloquee"


@pytest.mark.parametrize("c", [
    None,                                       # message vide (tombstone)
    changement(banque="Banque Démo"),           # banque invalide
    changement(carte="x:y"),                    # card_id invalide
    changement(statut="perdue"),                # statut inconnu
    {"card_id": CARTE},                         # message incomplet
])
def test_messages_ignores_sans_planter(r, c):
    assert traiter(r, c)[0] == "ignore"
    assert r.dbsize() == 0


def test_millisecondes():
    assert millisecondes("2026-12-03T13:55:00.250000Z") == 1796306100250
    assert millisecondes(1796306100250) == 1796306100250
    assert millisecondes(1796306100250000) == 1796306100250  # microsecondes
    assert millisecondes(None) is None
    assert lire(None) is None and lire(b'{"a": 1}') == {"a": 1}


class Msg:
    def __init__(self, valeur, erreur=None):
        self._v, self._e = valeur, erreur

    def value(self):
        return self._v

    def error(self):
        return self._e


class FauxConsommateur:
    def __init__(self, messages):
        self.messages, self.valides = list(messages), []

    def poll(self, attente):
        return self.messages.pop(0) if self.messages else None

    def commit(self, message, asynchronous):
        self.valides.append(message)


def test_boucle_valide_apres_ecriture(r, capsys):
    msgs = [Msg(json.dumps(changement("bloquee")).encode()), Msg(b"pas du json"), Msg(None),
            Msg(None, erreur="partition perdue")]
    c = FauxConsommateur(msgs)
    boucle(c, r, Compteur(tous=3), arret=lambda: not c.messages)
    assert len(c.valides) == 3  # le message en erreur n'est pas validé
    assert r.hget(f"{BANQUE}:carte:{CARTE}", "statut") == "bloquee"
    sortie = capsys.readouterr()
    assert "bloquee" in sortie.out and "3 changements" in sortie.out


def test_compteur():
    c = Compteur(tous=2)
    assert c.ajouter("maj", 1200) is None
    assert c.ajouter("maj", 800) == "2 changements (maj : 2) — délai p95 1.2 s"


# ---------- table cartes dans PostgreSQL ----------

DSN = os.getenv("FG_TEST_PG_DSN")


@pytest.mark.skipif(not DSN, reason="FG_TEST_PG_DSN non défini")
def test_preparer_table():
    psycopg = pytest.importorskip("psycopg")
    from ingestion.debezium import preparer_table

    schema = f"debezium_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"CREATE TABLE {schema}.cartes (card_id TEXT PRIMARY KEY, statut TEXT)")
        try:
            dsn = f"{DSN} options='-c search_path={schema}'"
            preparer_table(dsn)
            preparer_table(dsn)  # relance sans erreur
            identite = conn.execute("SELECT relreplident FROM pg_class WHERE oid = %s::regclass",
                                    (f"{schema}.cartes",)).fetchone()[0]
            assert identite == "f"  # FULL : une suppression envoie aussi la banque
        finally:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")
