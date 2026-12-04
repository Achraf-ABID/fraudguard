"""Tests M2-11 : RGPD technique, /rgpd/{id}/export et /rgpd/{id}/erase (docs/api.md § 14 et 15).

« Terminé quand : export JSON complet, effacement rend les données anonymes ».
"""

import json
import time

import fakeredis
import jwt
import mongomock
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth
from api.cartes import EtatCartesMemoire
from api.decision import seuils_par_defaut
from api.depots import AlertesMemoire, AuditMemoire, ClientsMemoire, DecisionsMemoire
from api.depots_mongo import Mongo
from api.graphe import GrapheIndisponible, GrapheMemoire
from api.main import app
from api.redis_etat import EtatCartesRedis, cle_carte, cle_tx
from api.schemas import Transaction

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(app)
IDENTITE = {"prenom": "Jennifer", "nom": "Banks", "adresse": "561 Perry Cove, Lyon", "date_naissance": "1988-03-09",
            "metier": "Psychologue", "ville": "Lyon", "tranche_age": "30-39"}


def jeton(role, tenant="banque-demo"):
    now = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": role, "preferred_username": role,
                       "iat": now, "exp": now + 300, "realm_access": {"roles": [role]}, "tenant_id": tenant},
                      KEY, algorithm="RS256")


def appel(url, role="superviseur", tenant="banque-demo", **kw):
    return client.post(url, headers={"Authorization": f"Bearer {jeton(role, tenant)}"}, **kw)


def tx(i, card):
    return Transaction(transaction_id=f"t{i}", card_id=card, event_time=1_700_000_000_000 + i, amount=10.0 + i,
                       category="grocery_pos", merchant="M1", merch_lat=0, merch_long=0, distance_km=1, city_pop=1)


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    clients = ClientsMemoire()
    clients.ajouter_client(client_id=102, tenant_id="banque-demo", **IDENTITE)
    clients.ajouter_client(client_id=103, tenant_id="banque-demo", prenom="Paul", nom="Martin", ville="Paris",
                           tranche_age="50-59")
    clients.ajouter_client(client_id=900, tenant_id="autre-banque", prenom="Jean", nom="Autre", ville="Lyon",
                           tranche_age="30-39")
    for card, cid, tenant in [("ca", 102, "banque-demo"), ("cb", 102, "banque-demo"), ("cp", 103, "banque-demo"),
                              ("cz", 900, "autre-banque")]:
        clients.ajouter_carte(card_id=card, client_id=cid, tenant_id=tenant, derniers_4="1234")
    decisions = DecisionsMemoire()
    for i, card in enumerate(["ca", "cb", "cp", "ca"]):
        decisions.enregistrer({**tx(i, card).model_dump(), "tenant_id": "banque-demo", "decision": "accepter",
                               "score": 0.1, "model_version": "v", "latence_ms": 1.0, "decide_le": 1})
    alertes = AlertesMemoire()
    alertes.alertes += [
        {"tenant_id": "banque-demo", "alert_id": "a-1", "transaction_id": "t0", "card_id": "ca", "statut": "confirmee",
         "score": 0.9, "commentaire": "Mme Banks a confirmé au téléphone", "cree_le": "2026-12-01T10:00:00Z"},
        {"tenant_id": "banque-demo", "alert_id": "a-2", "transaction_id": "t2", "card_id": "cp", "statut": "ouverte",
         "score": 0.8, "commentaire": "à rappeler", "cree_le": "2026-12-01T11:00:00Z"},
    ]
    cartes = EtatCartesMemoire()
    for card in ("ca", "cb", "cp"):
        cartes.definir("banque-demo", card, tranche_age="30-39")
        cartes.enregistrer("banque-demo", tx(50, card))
    graphe = GrapheMemoire()
    graphe.ajouter("banque-demo", 102, "ca", "M1", nb=3)
    graphe.ajouter("banque-demo", 103, "cp", "M1", nb=1)
    app.state.clients, app.state.decisions, app.state.alertes = clients, decisions, alertes
    app.state.cartes, app.state.graphe, app.state.audit = cartes, graphe, AuditMemoire()
    app.state.seuils = seuils_par_defaut()


# --- 14. Export -----------------------------------------------------------------------------------

def test_export_complet_en_fichier():
    r = appel("/rgpd/102/export")
    assert r.status_code == 200
    assert r.headers["content-disposition"] == 'attachment; filename="rgpd-102.json"'
    assert r.headers["cache-control"] == "no-store"
    doc = json.loads(r.content)
    assert doc["client"] == {"client_id": 102, **IDENTITE}  # en clair : c'est la demande du client
    assert [k["card_id"] for k in doc["cartes"]] == ["ca", "cb"] and doc["cartes"][0]["numero"] == "**** 1234"
    assert sorted(t["transaction_id"] for t in doc["transactions"]) == ["t0", "t1", "t3"]  # pas t2 (autre client)
    assert [a["alert_id"] for a in doc["alertes"]] == ["a-1"] and "tenant_id" not in doc["alertes"][0]
    assert doc["demande_id"] == 1 and doc["banque"] == "banque-demo" and doc["conservation"]
    assert app.state.clients.demandes[0] | {"traitee_le": None} == {
        "tenant_id": "banque-demo", "client_id": 102, "type": "acces", "statut": "traitee", "traitee_le": None}
    assert [(ligne["action"], ligne["client_id"]) for ligne in app.state.audit.lignes] == [("export_rgpd", 102)]


@pytest.mark.parametrize("role", ["testeur", "analyste", "admin"])
def test_export_reserve_au_superviseur(role):
    assert appel("/rgpd/102/export", role).status_code == 403
    assert app.state.audit.lignes == [] and app.state.clients.demandes == []


def test_export_autre_banque_404():
    assert appel("/rgpd/900/export").status_code == 404
    assert appel("/rgpd/102/export", tenant="autre-banque").status_code == 404


# --- 15. Effacement ------------------------------------------------------------------------------

def test_effacement_rend_les_donnees_anonymes():
    r = appel("/rgpd/102/erase", json={"motif": "Demande écrite du 30/11/2026"})
    assert r.status_code == 202
    assert r.json() == {"demande_id": 1, "statut": "traitee",
                        "effets": {"identite_supprimee": True, "cartes_dissociees": 2, "cles_redis_supprimees": 4,
                                   "commentaires_effaces": 1, "graphe": True},
                        "conservation_legale": "transactions conservées anonymisées (obligation légale)"}
    etat = app.state
    # plus rien ne relie une carte à la personne
    assert etat.clients.client("banque-demo", 102) is None
    assert etat.clients.carte("banque-demo", "ca") is None and etat.clients.carte("banque-demo", "cb") is None
    assert etat.cartes.profil("banque-demo", "ca") is None
    assert etat.graphe.existe("banque-demo", "client", 102) is None
    # ce qui reste est anonyme : transactions gardées (obligation légale), commentaire libre effacé
    assert {d["transaction_id"] for d in etat.decisions.decisions if d["card_id"] == "ca"} == {"t0", "t3"}
    assert etat.alertes.alerte("banque-demo", "a-1")["commentaire"] is None
    assert "Banks" not in str(etat.alertes.alertes) and "Jennifer" not in str(etat.decisions.decisions)
    # les autres clients ne sont pas touchés
    assert etat.clients.client("banque-demo", 103) and etat.alertes.alerte("banque-demo", "a-2")["commentaire"]
    assert etat.graphe.existe("banque-demo", "client", 103)
    # l'audit garde la trace de la demande
    assert [(ligne["action"], ligne["client_id"], ligne["motif"]) for ligne in etat.audit.lignes] == [
        ("effacement_rgpd", 102, "Demande écrite du 30/11/2026")]
    assert etat.clients.demandes[0]["type"] == "effacement"
    # la fiche n'existe plus pour personne
    assert client.get("/clients/102", headers={"Authorization": f"Bearer {jeton('superviseur')}"}).status_code == 404
    assert appel("/rgpd/102/erase", json={"motif": "encore"}).status_code == 404


@pytest.mark.parametrize("corps,code", [({}, 400), ({"motif": "   "}, 400), ({"motif": "x" * 301}, 422)])
def test_effacement_sans_motif(corps, code):
    assert appel("/rgpd/102/erase", json=corps).status_code == code
    assert app.state.clients.client("banque-demo", 102) is not None and app.state.audit.lignes == []


@pytest.mark.parametrize("role,url,code", [("analyste", "/rgpd/102/erase", 403), ("admin", "/rgpd/102/erase", 403),
                                           ("superviseur", "/rgpd/900/erase", 404)])
def test_effacement_refuse(role, url, code):
    assert appel(url, role, json={"motif": "Demande"}).status_code == code
    assert app.state.clients.client("banque-demo", 102) is not None
    assert app.state.clients.client("autre-banque", 900) is not None


def test_audit_en_panne_rien_n_est_efface():
    class Panne:
        def tracer(self, *a, **k):
            raise ConnectionError("audit")

    app.state.audit = Panne()
    assert appel("/rgpd/102/erase", json={"motif": "Demande"}).status_code == 503
    assert app.state.clients.client("banque-demo", 102) is not None


def test_copie_en_panne_signalee_sans_annuler_l_effacement():
    class Neo4jEnPanne(GrapheMemoire):
        def effacer_client(self, *a):
            raise GrapheIndisponible("ServiceUnavailable")

    app.state.graphe = Neo4jEnPanne()
    r = appel("/rgpd/102/erase", json={"motif": "Demande"})
    assert r.status_code == 202 and r.json()["a_reprendre"] == ["neo4j"]
    assert app.state.clients.client("banque-demo", 102) is None  # l'identité est bien effacée


# --- Copies réelles : Redis (fakeredis) et MongoDB (mongomock) --------------------------------------

def test_redis_fiche_et_historique_supprimes():
    etat = EtatCartesRedis(fakeredis.FakeRedis())
    etat.definir("banque-demo", "ca", statut="active")
    etat.enregistrer("banque-demo", tx(1, "ca"))
    etat.enregistrer("banque-demo", tx(2, "cp"))
    assert etat.effacer_carte("banque-demo", "ca") == 2
    assert not etat.r.exists(cle_carte("banque-demo", "ca"), cle_tx("banque-demo", "ca"))
    assert etat.r.exists(cle_tx("banque-demo", "cp"))
    assert etat.effacer_carte("banque-demo", "ca") == 0


def test_mongo_alertes_du_client_et_commentaires():
    base = mongomock.MongoClient()["fg"]
    m = Mongo(base)
    base["alerts"].insert_many([
        {"tenant_id": "b", "alert_id": "a1", "card_id": "ca", "commentaire": "Mme Banks", "cree_le": "2"},
        {"tenant_id": "b", "alert_id": "a2", "card_id": "ca", "commentaire": None, "cree_le": "1"},
        {"tenant_id": "b", "alert_id": "a3", "card_id": "cp", "commentaire": "autre client", "cree_le": "3"},
        {"tenant_id": "x", "alert_id": "a4", "card_id": "ca", "commentaire": "autre banque", "cree_le": "4"},
    ])
    assert [a["alert_id"] for a in m.alertes_par_cartes("b", ["ca"])] == ["a2", "a1"]
    assert "_id" not in m.alertes_par_cartes("b", ["ca"])[0]
    assert m.effacer_commentaires("b", ["ca"]) == 1
    assert [a["commentaire"] for a in base["alerts"].find({}, {"_id": 0}).sort("alert_id", 1)] == [
        None, None, "autre client", "autre banque"]


def test_neo4j_effacement_en_ecriture_et_filtre_par_banque():
    from api.graphe import GrapheNeo4j

    appels = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def run(self, requete, **params):
            appels.append((requete, params))

            from types import SimpleNamespace

            resume = SimpleNamespace(counters=SimpleNamespace(nodes_deleted=1))
            return SimpleNamespace(consume=lambda: resume)

    class Driver:
        def session(self, **kw):
            appels.append(kw)
            return Session()

    assert GrapheNeo4j(Driver()).effacer_client("banque-demo", 102) is True
    assert appels[0]["default_access_mode"] == "WRITE"
    requete, params = appels[1]
    assert "DETACH DELETE" in requete and params == {"cle": "banque-demo|102", "tenant": "banque-demo"}
