"""Tests M2-08 du dépôt PostgreSQL (api/depots_pg.py) sur le vrai schéma oltp/schema.sql.

Lancés seulement si FG_TEST_PG_DSN est défini (service postgres de la CI, ou base locale) :
    FG_TEST_PG_DSN="host=localhost port=5432 dbname=postgres user=postgres password=..." pytest tests/test_api_depots_pg.py
La base indiquée est **vidée** (schéma public recréé) : n'utilise jamais une base de travail.
"""

import os
from pathlib import Path

import pytest

DSN = os.getenv("FG_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="FG_TEST_PG_DSN non défini")
CLE = "cle-de-test"


@pytest.fixture(scope="module")
def pg():
    import psycopg

    from api.depots_pg import Postgres

    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        conn.execute(Path("oltp/schema.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO tenants (tenant_id, nom) VALUES ('banque-demo', 'Démo'), ('autre', 'Autre')")
        for tenant, prenom, nom, adresse, ville in [
            ("banque-demo", "Jennifer", "Banks", "561 Perry Cove", "Lyon"),
            ("banque-demo", "Paul", "Martin", None, "Paris"),
            ("autre", "Jean", "Banks", "1 rue Y", "Lyon"),
        ]:
            conn.execute(
                "INSERT INTO clients (tenant_id, prenom_chiffre, nom_chiffre, adresse_chiffre, date_naissance_chiffre,"
                " metier_chiffre, ville, tranche_age) VALUES (%(t)s, pgp_sym_encrypt(%(p)s, %(k)s),"
                " pgp_sym_encrypt(%(n)s, %(k)s), CASE WHEN %(a)s::text IS NULL THEN NULL"
                " ELSE pgp_sym_encrypt(%(a)s, %(k)s) END, pgp_sym_encrypt('1988-03-09', %(k)s), NULL, %(v)s, '30-39')",
                {"t": tenant, "p": prenom, "n": nom, "a": adresse, "v": ville, "k": CLE},
            )
        conn.execute("INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4) VALUES"
                     " ('c1', 1, 'banque-demo', '1234'), ('c3', 3, 'autre', '9999')")
    depot = Postgres(DSN, cle=CLE)
    yield depot
    depot.pool.close()


def test_recherche_dechiffre_cote_serveur_et_reste_dans_la_banque(pg):
    resultats = pg.rechercher("banque-demo", "banks")
    assert [(c["client_id"], c["prenom"], c["nom"]) for c in resultats] == [(1, "Jennifer", "Banks")]
    assert [c["client_id"] for c in pg.rechercher("banque-demo", "lyon")] == [1]
    assert [c["client_id"] for c in pg.rechercher("banque-demo", "2")] == [2]


def test_client_et_cartes(pg):
    c = pg.client("banque-demo", 1)
    assert c["adresse"] == "561 Perry Cove" and c["date_naissance"] == "1988-03-09" and c["metier"] is None
    assert pg.client("banque-demo", 2)["adresse"] is None
    assert pg.client("banque-demo", 3) is None  # autre banque
    assert [k["card_id"] for k in pg.cartes("banque-demo", 1)] == ["c1"]
    assert pg.carte("banque-demo", "c1")["statut"] == "active"
    assert pg.carte("banque-demo", "c3") is None


def test_mauvaise_cle_refusee(pg):
    import psycopg

    from api.depots_pg import Postgres

    autre = Postgres(DSN, cle="mauvaise-cle")
    try:
        with pytest.raises(psycopg.Error):
            autre.client("banque-demo", 1)
    finally:
        autre.pool.close()


def test_audit(pg):
    import psycopg

    pg.tracer("banque-demo", "analyste", "analyste", "lecture_fiche", client_id=1, motif="ALERTE-1",
              objet="client", objet_id="1", ip="10.0.0.7")
    pg.tracer("banque-demo", "testeur", "testeur", "recherche_client", objet="recherche")
    with pg.pool.connection() as conn:
        lignes = conn.execute("SELECT utilisateur, role, action, objet, objet_id, client_id, motif, host(ip) AS ip "
                              "FROM audit_log ORDER BY audit_id").fetchall()
        with pytest.raises(psycopg.errors.RaiseException, match="ajout seul"):
            conn.execute("DELETE FROM audit_log")
    assert lignes == [
        {"utilisateur": "analyste", "role": "analyste", "action": "lecture_fiche", "objet": "client",
         "objet_id": "1", "client_id": 1, "motif": "ALERTE-1", "ip": "10.0.0.7"},
        {"utilisateur": "testeur", "role": "testeur", "action": "recherche_client", "objet": "recherche",
         "objet_id": None, "client_id": None, "motif": None, "ip": None},
    ]


def test_lots_pour_le_reseau(pg):
    fiches = pg.clients_par_ids("banque-demo", [1, 2, 3])
    assert sorted(fiches) == [1, 2] and fiches[1]["prenom"] == "Jennifer"  # le 3 est d'une autre banque
    assert pg.cartes_par_clients("banque-demo", [1, 2, 3]) == {1: ["c1"]}
    assert pg.clients_par_ids("banque-demo", []) == {} and pg.cartes_par_clients("banque-demo", []) == {}


def test_bloquer_une_seule_fois(pg):
    from api.depots import DEJA_FAIT, FAIT

    assert pg.bloquer("autre", "c1") is None  # carte d'une autre banque
    etat, carte = pg.bloquer("banque-demo", "c1")
    assert etat == FAIT and carte["statut"] == "bloquee"
    assert pg.bloquer("banque-demo", "c1")[0] == DEJA_FAIT
    assert pg.bloquer("banque-demo", "inconnue") is None


def test_lister_l_audit(pg):
    pg.tracer("autre", "x", "superviseur", "lecture_fiche", client_id=3)
    lignes = pg.lister("banque-demo")
    assert [ligne["action"] for ligne in lignes][:2] == ["recherche_client", "lecture_fiche"]  # récent d'abord
    assert all(ligne["action"] != "lecture_fiche" or ligne["client_id"] == 1 for ligne in lignes)
    assert lignes[0]["fait_le"].endswith("Z") and lignes[-1]["ip"] == "10.0.0.7"
    assert [ligne["utilisateur"] for ligne in pg.lister("banque-demo", action="lecture_fiche")] == ["analyste"]
    assert pg.lister("banque-demo", client_id=1)[0]["motif"] == "ALERTE-1"
    assert pg.lister("banque-demo", depuis="2999-01-01") == []
    assert len(pg.lister("banque-demo", jusqua="2999-01-01")) == 2


def test_rgpd_demande_d_acces(pg):
    n = pg.demande_rgpd("banque-demo", 2, "acces")
    with pg.pool.connection() as conn:
        ligne = conn.execute("SELECT tenant_id, client_id, type, statut, traitee_le IS NOT NULL AS faite "
                             "FROM rgpd_demandes WHERE demande_id = %s", (n,)).fetchone()
    assert ligne == {"tenant_id": "banque-demo", "client_id": 2, "type": "acces", "statut": "traitee", "faite": True}


def test_rgpd_effacement_atomique(pg):
    assert pg.effacer_client("autre", 1) is None  # client d'une autre banque : rien
    with pg.pool.connection() as conn:
        conn.execute("INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4) VALUES ('c2', 1, 'banque-demo', "
                     "'5555')")
        audit_avant = conn.execute("SELECT count(*) AS n FROM audit_log WHERE client_id = 1").fetchone()["n"]
    demande, cartes = pg.effacer_client("banque-demo", 1)
    assert sorted(cartes) == ["c1", "c2"]
    assert pg.client("banque-demo", 1) is None and pg.carte("banque-demo", "c1") is None
    assert pg.rechercher("banque-demo", "jennifer") == []
    with pg.pool.connection() as conn:
        demande_ligne = conn.execute("SELECT type, statut, client_id FROM rgpd_demandes WHERE demande_id = %s",
                                     (demande,)).fetchone()
        audit_apres = conn.execute("SELECT count(*) AS n FROM audit_log WHERE client_id = 1").fetchone()["n"]
    assert demande_ligne == {"type": "effacement", "statut": "traitee", "client_id": 1}
    assert audit_apres == audit_avant  # l'audit est conservé
    assert pg.effacer_client("banque-demo", 1) is None
