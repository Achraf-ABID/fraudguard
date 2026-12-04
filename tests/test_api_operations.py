"""Tests M2-12 : /cards/{id}/block, /alerts, /graph/{id}, /audit, /config/thresholds (docs/api.md § 7 à 17)."""

import os
import time

import jwt
import mongomock
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth
from api.cartes import EtatCartesMemoire
from api.decision import appliquer_seuils, seuils_par_defaut
from api.depots import (
    DEJA_FAIT,
    FAIT,
    AlertesMemoire,
    AuditMemoire,
    ClientsMemoire,
    DecisionsMemoire,
)
from api.depots_mongo import Mongo
from api.graphe import REQUETES, GrapheIndisponible, GrapheMemoire, GrapheNeo4j
from api.main import app
from api.regles import ModeleRegles

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(app)
MAINTENANT = int(time.time() * 1000)


def jeton(role, tenant="banque-demo", nom=None):
    now = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": nom or role,
                       "preferred_username": nom or role, "iat": now, "exp": now + 300,
                       "realm_access": {"roles": [role]}, "tenant_id": tenant}, KEY, algorithm="RS256")


def appel(methode, url, role="analyste", tenant="banque-demo", **kw):
    return client.request(methode, url, headers={"Authorization": f"Bearer {jeton(role, tenant)}"}, **kw)


def alerte(i, score, statut="ouverte", card="carte-a", tenant="banque-demo", cree="2026-12-01T10:00:00Z"):
    return {"alert_id": f"a-{i}", "tenant_id": tenant, "transaction_id": f"t{i}", "card_id": card, "score": score,
            "decision": "3ds", "statut": statut, "cree_le": cree, "traitee_par": None, "traitee_le": None,
            "commentaire": None, "amount": 10.0 * i, "merchant": "M1"}


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    clients = ClientsMemoire()
    for cid, prenom, nom, tenant in [(102, "Jennifer", "Banks", "banque-demo"), (103, "Paul", "Martin", "banque-demo"),
                                     (900, "Jean", "Autre", "autre-banque")]:
        clients.ajouter_client(client_id=cid, tenant_id=tenant, prenom=prenom, nom=nom, ville="Lyon",
                               tranche_age="30-39")
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="1234")
    clients.ajouter_carte(card_id="carte-p", client_id=103, tenant_id="banque-demo", derniers_4="5678")
    clients.ajouter_carte(card_id="carte-z", client_id=900, tenant_id="autre-banque", derniers_4="0000")
    alertes = AlertesMemoire()
    alertes.alertes += [alerte(1, 0.7), alerte(2, 0.95, cree="2026-12-02T09:00:00Z"), alerte(3, 0.6, "confirmee"),
                        alerte(4, 0.99, card="carte-z", tenant="autre-banque"), alerte(5, 0.8, card="carte-p")]
    graphe = GrapheMemoire()
    graphe.ajouter("banque-demo", 102, "carte-a", "M1", nb=4, risque="eleve")
    graphe.ajouter("banque-demo", 102, "carte-a", "M2", nb=1, risque="faible")
    graphe.ajouter("banque-demo", 103, "carte-p", "M1", nb=2, risque="eleve")
    graphe.ajouter("banque-demo", 103, "carte-p", "M3", nb=7)
    graphe.ajouter("autre-banque", 900, "carte-z", "M1", nb=9)
    app.state.clients, app.state.alertes, app.state.graphe = clients, alertes, graphe
    app.state.audit, app.state.decisions = AuditMemoire(), DecisionsMemoire()
    app.state.cartes, app.state.seuils, app.state.modele = EtatCartesMemoire(), seuils_par_defaut(), ModeleRegles()


def audit_actions():
    return [(ligne["action"], ligne["objet_id"], ligne["motif"]) for ligne in app.state.audit.lignes]


# --- 7. Bloquer une carte ------------------------------------------------------------------

def test_blocage_effet_immediat_sur_score():
    r = appel("POST", "/cards/carte-a/block", json={"motif": "ALERTE-1", "commentaire": "client joint : Jennifer"})
    assert r.status_code == 200
    assert r.json()["statut"] == "bloquee" and r.json()["par"] == "analyste" and r.json()["bloquee_le"]
    assert app.state.clients.carte("banque-demo", "carte-a")["statut"] == "bloquee"  # base clients
    tx = {"transaction_id": "x", "card_id": "carte-a", "event_time": MAINTENANT, "amount": 5.0, "category": "c",
          "merchant": "m", "merch_lat": 0.0, "merch_long": 0.0, "distance_km": 0.0, "city_pop": 1}
    score = appel("POST", "/score", "testeur", json=tx).json()  # sans attendre Debezium
    assert score["decision"] == "refuser" and score["raisons"][0]["feature"] == "carte_bloquee"
    assert audit_actions() == [("blocage_carte", "carte-a", "ALERTE-1")]
    assert "Jennifer" not in str(app.state.audit.lignes)  # le commentaire n'est pas conservé


@pytest.mark.parametrize("role,corps,code", [("testeur", {"motif": "A"}, 403), ("admin", {"motif": "A"}, 403),
                                             ("analyste", {}, 400), ("analyste", {"motif": "  "}, 400)])
def test_blocage_refuse(role, corps, code):
    assert appel("POST", "/cards/carte-a/block", role, json=corps).status_code == code
    assert app.state.clients.carte("banque-demo", "carte-a")["statut"] == "active" and audit_actions() == []


def test_blocage_autre_banque_404_et_deja_bloquee_409():
    assert appel("POST", "/cards/carte-z/block", json={"motif": "A"}).status_code == 404
    assert appel("POST", "/cards/carte-a/block", json={"motif": "A"}).status_code == 200
    r = appel("POST", "/cards/carte-a/block", json={"motif": "A"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflit"
    assert len(audit_actions()) == 1


# --- 8 à 10. Alertes -----------------------------------------------------------------------

def test_file_d_alertes():
    r = appel("GET", "/alerts", "testeur")
    assert r.status_code == 200
    assert [a["alert_id"] for a in r.json()["items"]] == ["a-2", "a-5", "a-1"]  # ouvertes, score décroissant
    assert all("tenant_id" not in a and "_id" not in a for a in r.json()["items"])
    assert [a["alert_id"] for a in appel("GET", "/alerts", params={"statut": "toutes"}).json()["items"]] == [
        "a-2", "a-5", "a-1", "a-3"]
    assert [a["alert_id"] for a in appel("GET", "/alerts", params={"card_id": "carte-p"}).json()["items"]] == ["a-5"]
    assert [a["alert_id"] for a in appel("GET", "/alerts", params={"depuis": "2026-12-02"}).json()["items"]] == ["a-2"]
    p1 = appel("GET", "/alerts", params={"limit": 2}).json()
    p2 = appel("GET", "/alerts", params={"limit": 2, "cursor": p1["next_cursor"]}).json()
    assert [a["alert_id"] for a in p1["items"] + p2["items"]] == ["a-2", "a-5", "a-1"] and p2["next_cursor"] is None
    assert appel("GET", "/alerts", params={"statut": "inconnu"}).status_code == 422


def test_detail_alerte_et_isolation():
    assert appel("GET", "/alerts/a-1", "testeur").json()["score"] == 0.7
    assert appel("GET", "/alerts/a-4").status_code == 404  # autre banque
    assert appel("GET", "/alerts/a-404").status_code == 404


def test_traiter_alerte():
    r = appel("PATCH", "/alerts/a-1", json={"statut": "confirmee", "commentaire": "fraude avérée"})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "confirmee" and corps["traitee_par"] == "analyste" and corps["traitee_le"]
    assert corps["commentaire"] == "fraude avérée"
    assert audit_actions() == [("traitement_alerte", "a-1", "confirmee")]
    assert app.state.audit.lignes[0]["client_id"] == 102
    r2 = appel("PATCH", "/alerts/a-1", json={"statut": "fausse_alerte"})
    assert r2.status_code == 409 and appel("GET", "/alerts/a-1").json()["statut"] == "confirmee"


@pytest.mark.parametrize("role,url,corps,code", [
    ("testeur", "/alerts/a-1", {"statut": "confirmee"}, 403),
    ("analyste", "/alerts/a-1", {"statut": "ouverte"}, 422),
    ("analyste", "/alerts/a-4", {"statut": "confirmee"}, 404),
])
def test_traiter_alerte_refuse(role, url, corps, code):
    assert appel("PATCH", url, role, json=corps).status_code == code
    assert all(a["statut"] != "confirmee" or a["alert_id"] == "a-3" for a in app.state.alertes.alertes)


def test_audit_en_panne_l_alerte_ne_change_pas():
    class Panne:
        def tracer(self, *a, **k):
            raise ConnectionError("audit")

    app.state.audit = Panne()
    assert appel("PATCH", "/alerts/a-1", json={"statut": "confirmee"}).status_code == 503
    assert app.state.alertes.alerte("banque-demo", "a-1")["statut"] == "ouverte"


# --- 12. Réseau ----------------------------------------------------------------------------

def test_reseau_client_profondeur_1():
    r = appel("GET", "/graph/102", "testeur")
    assert r.status_code == 200
    corps = r.json()
    assert corps["noeuds"] == [
        {"id": "client:102", "type": "client", "label": "J. B***", "risque": "moyen"},
        {"id": "marchand:M1", "type": "marchand", "label": "M1", "risque": "eleve"},
        {"id": "marchand:M2", "type": "marchand", "label": "M2", "risque": "faible"},
    ]
    assert corps["liens"] == [{"source": "client:102", "cible": "marchand:M1", "type": "a_paye", "nb": 4},
                              {"source": "client:102", "cible": "marchand:M2", "type": "a_paye", "nb": 1}]
    assert audit_actions() == [("lecture_reseau", "client:102", None)]


def test_reseau_client_profondeur_2_et_libelles_par_role():
    corps = appel("GET", "/graph/client:102", "superviseur", params={"profondeur": 2}).json()
    labels = {n["id"]: n["label"] for n in corps["noeuds"]}
    assert labels["client:102"] == "Jennifer Banks" and labels["client:103"] == "Paul Martin"
    assert {"source": "client:103", "cible": "marchand:M1", "type": "a_paye", "nb": 2} in corps["liens"]
    assert "marchand:M3" not in labels  # profondeur 2 depuis un client : autres clients des mêmes marchands


def test_reseau_marchand():
    corps = appel("GET", "/graph/M1", params={"type": "marchand"}).json()
    assert corps["noeuds"][0] == {"id": "marchand:M1", "type": "marchand", "label": "M1", "risque": "eleve"}
    assert {n["id"] for n in corps["noeuds"]} == {"marchand:M1", "client:102", "client:103"}  # pas client:900
    corps2 = appel("GET", "/graph/marchand:M1", params={"profondeur": 2}).json()
    assert {n["id"] for n in corps2["noeuds"]} == {"marchand:M1", "client:102", "client:103", "marchand:M2",
                                                    "marchand:M3"}


@pytest.mark.parametrize("url,params,code", [("/graph/900", {}, 404), ("/graph/abc", {}, 400),
                                             ("/graph/M9", {"type": "marchand"}, 404),
                                             ("/graph/102", {"profondeur": 3}, 422)])
def test_reseau_erreurs(url, params, code):
    assert appel("GET", url, params=params).status_code == code


def test_reseau_neo4j_indisponible_503():
    class Panne(GrapheMemoire):
        def existe(self, *a):
            raise GrapheIndisponible("ServiceUnavailable")

    app.state.graphe = Panne()
    assert appel("GET", "/graph/102").status_code == 503


def test_reseau_limite():
    corps = appel("GET", "/graph/102", params={"limit": 1}).json()
    assert len(corps["liens"]) == 1 and corps["liens"][0]["cible"] == "marchand:M1"


# --- GrapheNeo4j : requêtes envoyées (sans serveur) ---------------------------------------------

class FauxDriver:
    def __init__(self, reponses):
        self.reponses, self.appels = list(reponses), []

    def session(self, **kw):
        driver = self

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def run(self, requete, **params):
                driver.appels.append((requete, params, kw))

                class R:
                    def __init__(self, d):
                        self.d = d

                    def data(self):
                        return self.d

                return [R(d) for d in driver.reponses.pop(0)]

        return Session()


def test_neo4j_requetes_parametrees_et_filtrees_par_banque():
    driver = FauxDriver([[{"id": 102}], [{"client_id": 102, "marchand_id": "M1", "risque": None, "nb": 3}], []])
    g = GrapheNeo4j(driver)
    assert g.existe("banque-demo", "client", 102) == {"id": 102}
    lignes = g.voisinage("banque-demo", "client", 102, 2, 50)
    assert lignes == [{"client_id": 102, "marchand_id": "M1", "risque": None, "nb": 3}]
    for requete, params, kw in driver.appels:
        assert params["cle"] == "banque-demo|102" and kw["default_access_mode"] == "READ"
    assert driver.appels[1][1] == {"cle": "banque-demo|102", "tenant": "banque-demo", "limit": 50}
    for requete in REQUETES.values():
        assert "$tenant" in requete and "$cle" in requete and "$limit" in requete


def test_neo4j_panne_devient_graphe_indisponible():
    from neo4j.exceptions import ServiceUnavailable

    class Panne:
        def session(self, **kw):
            raise ServiceUnavailable("arrêté")

    g = GrapheNeo4j(Panne())
    with pytest.raises(GrapheIndisponible):
        g.existe("b", "client", 1)
    assert g.ping() is False


@pytest.mark.skipif(not os.getenv("FG_TEST_NEO4J_URI"), reason="FG_TEST_NEO4J_URI non défini")
def test_neo4j_reel_avec_l_export_de_m3():  # pragma: no cover - nécessite Neo4j
    import pandas as pd
    from neo4j import GraphDatabase

    from batch.graphe import construire, ecrire

    utilisateur, _, mdp = os.environ["FG_TEST_NEO4J_AUTH"].partition("/")
    tx = pd.DataFrame([
        {"tenant_id": "t-api", "transaction_id": f"x{i}", "card_id": c, "merchant": m, "category": "home",
         "amount": 10.0, "event_time": "2019-01-01 10:00:00"}
        for i, (c, m) in enumerate([("ca", "M1"), ("ca", "M1"), ("ca", "M2"), ("cb", "M1"), ("cb", "M3")])])
    cartes = pd.DataFrame([{"tenant_id": "t-api", "card_id": "ca", "client_id": 1},
                           {"tenant_id": "t-api", "card_id": "cb", "client_id": 2}])
    with GraphDatabase.driver(os.environ["FG_TEST_NEO4J_URI"], auth=(utilisateur, mdp)) as driver:
        ecrire(driver, construire(tx, cartes), "2026-12-03T00:00:00Z")
        g = GrapheNeo4j(driver)
        assert g.existe("t-api", "client", 1) and g.existe("autre", "client", 1) is None
        assert {(x["client_id"], x["marchand_id"], x["nb"]) for x in g.voisinage("t-api", "client", 1, 1, 10)} == {
            (1, "M1", 2), (1, "M2", 1)}
        assert (2, "M1", 1) in {(x["client_id"], x["marchand_id"], x["nb"])
                                for x in g.voisinage("t-api", "client", 1, 2, 10)}
        assert {x["marchand_id"] for x in g.voisinage("t-api", "marchand", "M1", 2, 10)} >= {"M2", "M3"}


# --- 13. Audit -------------------------------------------------------------------------------

def test_lire_l_audit():
    appel("GET", "/clients/102", params={"motif": "ALERTE-1"})
    appel("GET", "/clients/102", "superviseur", "autre-banque")  # 404, rien
    appel("POST", "/cards/carte-a/block", json={"motif": "ALERTE-1"})
    r = appel("GET", "/audit", "superviseur")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["action"] for i in items] == ["blocage_carte", "lecture_fiche"]  # du plus récent au plus ancien
    assert set(items[0]) >= {"audit_id", "utilisateur", "role", "action", "objet", "objet_id", "client_id", "motif",
                             "ip", "fait_le"}
    assert [i["action"] for i in appel("GET", "/audit", "superviseur",
                                       params={"action": "lecture_fiche"}).json()["items"]] == ["lecture_fiche"]
    assert app.state.audit.lignes[-1]["action"] == "lecture_audit"  # lire l'audit est tracé


def test_audit_reserve_au_superviseur_et_a_sa_banque():
    appel("GET", "/clients/102", params={"motif": "A"})
    assert appel("GET", "/audit", "analyste").status_code == 403
    assert appel("GET", "/audit", "admin").status_code == 403
    assert appel("GET", "/audit", "superviseur", "autre-banque").json()["items"] == []


# --- 16 et 17. Seuils ------------------------------------------------------------------------

def test_seuils_par_defaut():
    r = appel("GET", "/config/thresholds", "superviseur")
    assert r.json() == {"seuil_3ds": 0.5, "seuil_refus": 0.85, "maj_le": None, "maj_par": None,
                        "model_version": "regles-v0"}
    assert appel("GET", "/config/thresholds", "analyste").status_code == 403


@pytest.mark.parametrize("s3,sr", [(0.5, 0.5), (0.9, 0.5), (0, 0.5), (0.5, 1.2), (-0.1, 0.5)])
def test_seuils_incoherents_400(s3, sr):
    r = appel("PUT", "/config/thresholds", "superviseur", json={"seuil_3ds": s3, "seuil_refus": sr})
    assert r.status_code == 400 and audit_actions() == []


def test_regler_les_seuils_change_les_decisions_de_la_banque_seulement():
    r = appel("PUT", "/config/thresholds", "superviseur", json={"seuil_3ds": 0.05, "seuil_refus": 0.1})
    assert r.status_code == 200 and r.json()["maj_par"] == "superviseur" and r.json()["maj_le"]
    assert appel("GET", "/config/thresholds", "superviseur").json()["seuil_refus"] == 0.1
    assert audit_actions() == [("modification_seuils", "0.05/0.1", "avant 0.5/0.85")]
    tx = {"transaction_id": "y", "card_id": "nouvelle", "event_time": MAINTENANT, "amount": 5.0,
          "category": "grocery_pos", "merchant": "m", "merch_lat": 0.0, "merch_long": 0.0, "distance_km": 0.0,
          "city_pop": 1}
    ici = appel("POST", "/score", "testeur", json=tx).json()
    assert ici["seuils"] == {"seuil_3ds": 0.05, "seuil_refus": 0.1}
    assert ici["decision"] == appliquer_seuils(ici["score"], ici["seuils"]) == "refuser"  # 0,12 ≥ 0,1
    ailleurs = appel("POST", "/score", "testeur", "autre-banque", json={**tx, "transaction_id": "z"}).json()
    assert ailleurs["seuils"] == {"seuil_3ds": 0.5, "seuil_refus": 0.85}


def test_simuler_ne_change_rien():
    for i, (score, montant) in enumerate([(0.95, 10.0), (0.7, 20.0), (0.55, 300.0), (0.2, 5.0)]):
        app.state.decisions.enregistrer({"tenant_id": "banque-demo", "transaction_id": f"s{i}", "card_id": "carte-a",
                                         "event_time": 1, "decision": "x", "score": score, "amount": montant,
                                         "decide_le": MAINTENANT})
    app.state.alertes.alertes += [alerte(10, 0.55, "confirmee") | {"transaction_id": "s2"},
                                  alerte(11, 0.7, "fausse_alerte") | {"transaction_id": "s1"}]
    r = appel("PUT", "/config/thresholds", "superviseur", params={"simuler": "true"},
              json={"seuil_3ds": 0.6, "seuil_refus": 0.9})
    assert r.status_code == 200
    # M5-09 (ml/simulation.py) : vérité des alertes traitées (s2 fraude, s1 légitime), score ailleurs (s0, s3) ;
    # coût attendu à trois zones : refus 0,05 × 28 + 0,95 × 3 ; 3DS légitime 8 ; 3DS fraude 3 + 10 % × 300 ; …
    assert r.json() == {"simulation": True, "transactions": 4,
                        "avant": {"refus": 1, "3ds": 2, "fraudes_manquees": 0.2},
                        "apres": {"refus": 1, "3ds": 1, "fraudes_manquees": 1.2},
                        "cout_estime": {"avant": 4.25 + 8 + 33 + 1.0, "apres": 4.25 + 8 + 300 + 1.0},
                        "verite_connue": 2, "methode": "score brut"}
    assert appel("GET", "/config/thresholds", "superviseur").json()["seuil_3ds"] == 0.5 and audit_actions() == []


def test_seuils_dans_redis(monkeypatch):
    import fakeredis

    from api.redis_etat import EtatCartesRedis, cle_seuils

    app.state.cartes = EtatCartesRedis(fakeredis.FakeRedis())
    appel("PUT", "/config/thresholds", "superviseur", json={"seuil_3ds": 0.3, "seuil_refus": 0.6})
    assert cle_seuils("banque-demo") == "banque-demo:config:seuils"
    assert app.state.cartes.r.hget("banque-demo:config:seuils", "seuil_3ds") == b"0.3"
    tx = {"transaction_id": "r", "card_id": "c", "event_time": MAINTENANT, "amount": 5.0, "category": "c",
          "merchant": "m", "merch_lat": 0.0, "merch_long": 0.0, "distance_km": 0.0, "city_pop": 1}
    assert appel("POST", "/score", "testeur", json=tx).json()["seuils"] == {"seuil_3ds": 0.3, "seuil_refus": 0.6}


# --- MongoDB (mongomock) ------------------------------------------------------------------------

def test_mongo_alertes():
    base = mongomock.MongoClient()["fg"]
    m = Mongo(base)
    base["alerts"].insert_many([alerte(1, 0.7), alerte(2, 0.95), alerte(3, 0.6, "confirmee"),
                                alerte(4, 0.99, card="carte-z", tenant="autre-banque")])
    assert [a["alert_id"] for a in m.lister("banque-demo")] == ["a-2", "a-1"]
    assert "_id" not in m.lister("banque-demo")[0] and m.alerte("banque-demo", "a-4") is None
    assert m.ouvertes_par_cartes("banque-demo", ["carte-a", "carte-z"]) == {"carte-a": 2}
    assert m.statuts_par_transactions("banque-demo", ["t1", "t3", "t4"]) == {"t1": "ouverte", "t3": "confirmee"}
    etat, doc = m.traiter("banque-demo", "a-1", "confirmee", "ok", "ana")
    assert etat == FAIT and doc["statut"] == "confirmee" and doc["traitee_par"] == "ana" and "_id" not in doc
    assert m.traiter("banque-demo", "a-1", "fausse_alerte", None, "bob")[0] == DEJA_FAIT
    assert m.traiter("autre-banque", "a-1", "confirmee", None, "x") is None
