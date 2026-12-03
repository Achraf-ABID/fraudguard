"""Tests M2-08 : /clients, /clients/{id}, /clients/{id}/transactions, /cards/{id}/profile, /stats/today, /upload."""

import time
from datetime import UTC, date, datetime

import jwt
import mongomock
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth, masquage
from api.cartes import EtatCartesMemoire
from api.decision import seuils_par_defaut
from api.depots import (
    AlertesMemoire,
    AuditMemoire,
    ClientsMemoire,
    DecisionsMemoire,
    decoder_curseur,
    encoder_curseur,
    stats_decisions,
)
from api.depots_mongo import Mongo
from api.main import app

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(app)
MAINTENANT = int(time.time() * 1000)


def jeton(*roles, tenant="banque-demo", nom="u1"):
    now = int(time.time())
    return jwt.encode(
        {"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": nom, "preferred_username": nom,
         "iat": now, "exp": now + 300, "realm_access": {"roles": list(roles) or ["testeur"]}, "tenant_id": tenant},
        KEY, algorithm="RS256",
    )


def get(url, *roles, **params):
    return client.get(url, params=params, headers={"Authorization": f"Bearer {jeton(*roles)}"})


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    clients, decisions, alertes = ClientsMemoire(), DecisionsMemoire(), AlertesMemoire()
    clients.ajouter_client(client_id=102, tenant_id="banque-demo", prenom="Jennifer", nom="Banks",
                           adresse="561 Perry Cove, Lyon", date_naissance="1988-03-09", metier="Psychologue",
                           ville="Lyon", tranche_age="30-39")
    clients.ajouter_client(client_id=103, tenant_id="banque-demo", prenom="Paul", nom="Martin", adresse="1 rue X",
                           date_naissance="1970-01-01", metier="Pilote", ville="Paris", tranche_age="50-59")
    clients.ajouter_client(client_id=900, tenant_id="autre-banque", prenom="Jean", nom="Lyonnais", adresse="Y",
                           date_naissance="1990-01-01", metier="Chef", ville="Lyon", tranche_age="30-39")
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="1234")
    clients.ajouter_carte(card_id="carte-b", client_id=102, tenant_id="banque-demo", derniers_4="5678",
                          statut="bloquee")
    clients.ajouter_carte(card_id="carte-z", client_id=900, tenant_id="autre-banque", derniers_4="0000")
    for i in range(5):
        decisions.enregistrer({"tenant_id": "banque-demo", "transaction_id": f"t{i}", "card_id": "carte-a",
                               "event_time": 1_700_000_000_000 + i * 86_400_000, "amount": 10.0 * i,
                               "category": "grocery_pos", "merchant": "M", "decision": "refuser" if i == 4 else "accepter",
                               "score": 0.9 if i == 4 else 0.1, "latence_ms": 2.0 + i, "decide_le": MAINTENANT})
    decisions.enregistrer({"tenant_id": "autre-banque", "transaction_id": "tz", "card_id": "carte-z",
                           "event_time": 1, "amount": 1, "category": "c", "merchant": "m", "decision": "refuser",
                           "score": 1, "latence_ms": 1, "decide_le": MAINTENANT})
    alertes.alertes += [
        {"tenant_id": "banque-demo", "alert_id": "ALERTE-1", "transaction_id": "t4", "card_id": "carte-a",
         "statut": "ouverte"},
        {"tenant_id": "banque-demo", "alert_id": "ALERTE-0", "transaction_id": "t0", "card_id": "carte-a",
         "statut": "cloturee"},
        {"tenant_id": "autre-banque", "alert_id": "ALERTE-9", "transaction_id": "tz", "card_id": "carte-z",
         "statut": "ouverte"},
    ]
    app.state.clients, app.state.decisions, app.state.alertes = clients, decisions, alertes
    app.state.audit = AuditMemoire()
    app.state.cartes = EtatCartesMemoire()
    app.state.seuils = seuils_par_defaut()


# --- Masquage --------------------------------------------------------------------

C = {"prenom": "Jennifer", "nom": "Banks", "adresse": "561 Perry Cove", "date_naissance": "1988-03-09",
     "metier": "Psychologue", "ville": "Lyon", "tranche_age": "30-39"}


def test_masquage_superviseur_complet():
    assert masquage.identite(C, "superviseur") == {"nom": "Banks", "prenom": "Jennifer", "adresse": "561 Perry Cove",
                                                   "date_naissance": "1988-03-09", "metier": "Psychologue"}


def test_masquage_analyste():
    ident = masquage.identite(C, "analyste")
    assert ident["nom"] == "J. B***" and ident["prenom"] is None and ident["metier"] is None
    assert ident["adresse"] == "Lyon"
    assert ident["date_naissance"] == f"{masquage.age('1988-03-09')} ans"


def test_masquage_testeur():
    assert masquage.identite(C, "testeur") == {"nom": "J. B***", "prenom": None, "adresse": None,
                                               "date_naissance": "30-39", "metier": None}


def test_age_avant_et_apres_anniversaire():
    assert masquage.age("1988-03-09", date(2026, 3, 8)) == 37
    assert masquage.age("1988-03-09", date(2026, 3, 9)) == 38


@pytest.mark.parametrize("n,niveau", [(0, "faible"), (1, "moyen"), (2, "moyen"), (3, "eleve")])
def test_niveau_risque(n, niveau):
    assert masquage.niveau_risque(n) == niveau


def test_role_principal():
    u = auth.User(username="x", roles=frozenset({"testeur", "superviseur"}), tenant_id="t")
    assert masquage.role_principal(u) == "superviseur"
    assert masquage.role_principal(auth.User(username="x", roles=frozenset({"admin"}), tenant_id="t")) == "admin"


# --- Pagination et calculs -----------------------------------------------------

def test_curseur_aller_retour():
    assert decoder_curseur(encoder_curseur(150)) == 150
    assert decoder_curseur(None) == 0
    with pytest.raises(ValueError):
        decoder_curseur("pas-un-curseur!!")


def test_stats_decisions():
    s = stats_decisions([{"decision": "refuser", "latence_ms": 10}, {"decision": "accepter", "latence_ms": 30}])
    assert s["transactions"] == 2 and s["taux_fraude"] == 0.5 and s["latence_p95_ms"] >= 10
    assert stats_decisions([]) == {"transactions": 0, "taux_fraude": 0.0, "latence_p95_ms": 0.0}


# --- GET /clients ------------------------------------------------------------------

def test_recherche_par_nom_masquee_pour_testeur():
    r = get("/clients", "testeur", q="bank")
    assert r.status_code == 200
    assert r.json() == {"items": [{"client_id": 102, "nom_affiche": "J. B***", "ville": "Lyon", "nb_cartes": 2,
                                   "niveau_risque": "moyen"}], "next_cursor": None}


def test_recherche_par_ville_ne_sort_pas_de_la_banque():
    ids = [c["client_id"] for c in get("/clients", "analyste", q="lyon").json()["items"]]
    assert ids == [102]  # le client 900 (autre banque, à Lyon aussi) n'apparaît pas


def test_recherche_superviseur_nom_complet():
    assert get("/clients", "superviseur", q="102").json()["items"][0]["nom_affiche"] == "Jennifer Banks"


def test_recherche_trop_courte_400():
    r = get("/clients", "testeur", q="a")
    assert r.status_code == 400 and r.json()["error"]["code"] == "requete_invalide"


def test_recherche_pagination():
    p1 = get("/clients", "superviseur", q="ar", limit=1).json()  # Martin seul
    assert len(p1["items"]) == 1 and p1["next_cursor"] is None
    app.state.clients.ajouter_client(client_id=104, tenant_id="banque-demo", prenom="Marc", nom="Arnaud",
                                     ville="Nice", tranche_age="40-49")
    p1 = get("/clients", "superviseur", q="ar", limit=1).json()
    p2 = get("/clients", "superviseur", q="ar", limit=1, cursor=p1["next_cursor"]).json()
    assert [p1["items"][0]["client_id"], p2["items"][0]["client_id"]] == [103, 104]
    assert p2["next_cursor"] is None


def test_curseur_invalide_400():
    assert get("/clients", "testeur", q="bank", cursor="%%%").status_code == 400


def test_admin_n_a_aucune_donnee_client():
    assert get("/clients", "admin", q="bank").status_code == 403
    assert get("/clients/102", "admin").status_code == 403


def test_sans_jeton_401():
    assert client.get("/clients", params={"q": "bank"}).status_code == 401


# --- GET /clients/{id} -------------------------------------------------------------

def test_fiche_analyste_avec_motif_et_audit():
    r = get("/clients/102", "analyste", motif="ALERTE-1")
    assert r.status_code == 200
    corps = r.json()
    assert corps["identite"]["nom"] == "J. B***" and corps["identite"]["adresse"] == "Lyon"
    assert corps["cartes"] == [{"card_id": "carte-a", "numero": "**** 1234", "statut": "active"},
                               {"card_id": "carte-b", "numero": "**** 5678", "statut": "bloquee"}]
    assert corps["alertes_ouvertes"] == 1 and corps["niveau_risque"] == "moyen"
    assert corps["tranche_age"] == "30-39"
    assert app.state.audit.lignes == [{"tenant_id": "banque-demo", "utilisateur": "u1", "role": "analyste",
                                       "action": "lecture_fiche", "objet": "client", "objet_id": "102",
                                       "client_id": 102, "motif": "ALERTE-1", "ip": None}]


def test_fiche_analyste_sans_motif_400_et_pas_d_audit():
    r = get("/clients/102", "analyste")
    assert r.status_code == 400 and "motif" in r.json()["error"]["message"]
    assert get("/clients/102", "analyste", motif="   ").status_code == 400
    assert app.state.audit.lignes == []


def test_fiche_testeur_et_superviseur_sans_motif():
    t = get("/clients/102", "testeur").json()["identite"]
    assert t["adresse"] is None and t["date_naissance"] == "30-39"
    s = get("/clients/102", "superviseur").json()["identite"]
    assert s["prenom"] == "Jennifer" and s["metier"] == "Psychologue"
    assert [ligne["role"] for ligne in app.state.audit.lignes] == ["testeur", "superviseur"]


def test_fiche_autre_banque_404():
    r = get("/clients/900", "superviseur")
    assert r.status_code == 404 and r.json()["error"]["code"] == "introuvable"
    assert get("/clients/999", "superviseur").status_code == 404


# --- GET /clients/{id}/transactions ----------------------------------------------------

def test_historique_du_plus_recent_au_plus_ancien_avec_alert_id():
    r = get("/clients/102/transactions", "analyste", motif="ALERTE-1")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["transaction_id"] for i in items] == ["t4", "t3", "t2", "t1", "t0"]
    assert items[0]["alert_id"] == "ALERTE-1" and items[0]["decision"] == "refuser"
    assert items[-1]["alert_id"] == "ALERTE-0" and items[1]["alert_id"] is None
    assert set(items[0]) == {"transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                             "decision", "score", "alert_id"}
    assert app.state.audit.lignes[-1]["action"] == "lecture_fiche"


def test_historique_pagine():
    p1 = get("/clients/102/transactions", "testeur", limit=2).json()
    p2 = get("/clients/102/transactions", "testeur", limit=2, cursor=p1["next_cursor"]).json()
    p3 = get("/clients/102/transactions", "testeur", limit=2, cursor=p2["next_cursor"]).json()
    assert [len(p["items"]) for p in (p1, p2, p3)] == [2, 2, 1] and p3["next_cursor"] is None


def test_historique_filtre_par_dates():
    jour = datetime.fromtimestamp((1_700_000_000_000 + 86_400_000) / 1000, UTC).date()
    items = get("/clients/102/transactions", "testeur", depuis=jour.isoformat(), jusqua=jour.isoformat()).json()["items"]
    assert [i["transaction_id"] for i in items] == ["t1"]


def test_historique_motif_et_isolation():
    assert get("/clients/102/transactions", "analyste").status_code == 400
    assert get("/clients/900/transactions", "superviseur").status_code == 404


# --- GET /cards/{id}/profile ---------------------------------------------------------

def test_profil_carte():
    from api.schemas import Transaction

    fin = 1_764_511_092_000  # 2025-11-30T13:58:12Z
    instants = [fin - 30 * 86_400_000, fin - 20 * 3_600_000, fin - 5 * 3_600_000, fin - 600_000, fin]
    for i, t in enumerate(instants):  # le 1er a 30 jours pile : hors fenêtre
        app.state.cartes.enregistrer("banque-demo", Transaction(
            transaction_id=f"p{i}", card_id="carte-a", event_time=t, amount=10.0 * (i + 1), category="c",
            merchant="m", merch_lat=0, merch_long=0, distance_km=0, city_pop=1))
    r = get("/cards/carte-a/profile", "testeur")
    assert r.status_code == 200
    assert r.json() == {"card_id": "carte-a", "statut": "active", "nb_tx_1h": 2, "nb_tx_24h": 4,
                        "montant_moyen_30j": 35.0, "derniere_tx": "2025-11-30T13:58:12Z", "tranche_age": "30-39"}
    assert get("/cards/carte-b/profile", "testeur").json()["statut"] == "bloquee"


def test_profil_carte_autre_banque_404():
    assert get("/cards/carte-z/profile", "superviseur").status_code == 404
    assert get("/cards/inconnue/profile", "superviseur").status_code == 404


# --- GET /stats/today -----------------------------------------------------------------

def test_stats_du_jour_par_banque():
    r = get("/stats/today", "testeur")
    assert r.status_code == 200
    corps = r.json()
    assert corps["date"] == datetime.now(UTC).date().isoformat()
    assert corps["transactions"] == 5 and corps["taux_fraude"] == 0.2 and corps["alertes_ouvertes"] == 1
    assert corps["latence_p95_ms"] > 0


def test_stats_ouvert_a_l_admin():
    assert get("/stats/today", "admin").status_code == 200


def test_score_alimente_le_journal():
    app.state.decisions = DecisionsMemoire()
    tx = {"transaction_id": "nouvelle", "card_id": "carte-a", "event_time": MAINTENANT, "amount": 12.0,
          "category": "gas_transport", "merchant": "R", "merch_lat": 1.0, "merch_long": 1.0, "distance_km": 1.0,
          "city_pop": 10}
    r = client.post("/score", json=tx, headers={"Authorization": f"Bearer {jeton('testeur')}"})
    assert r.status_code == 200
    assert get("/stats/today", "testeur").json()["transactions"] == 1
    items = get("/clients/102/transactions", "superviseur").json()["items"]
    assert items[0]["transaction_id"] == "nouvelle" and items[0]["decision"] == r.json()["decision"]


def test_score_repond_meme_si_le_journal_tombe():
    class Panne:
        def enregistrer(self, decision):
            raise ConnectionError("mongo indisponible")

    app.state.decisions = Panne()
    tx = {"transaction_id": "x", "card_id": "c", "event_time": 0, "amount": 1.0, "category": "c", "merchant": "m",
          "merch_lat": 0.0, "merch_long": 0.0, "distance_km": 0.0, "city_pop": 0}
    assert client.post("/score", json=tx, headers={"Authorization": f"Bearer {jeton()}"}).status_code == 200


# --- POST /upload -----------------------------------------------------------------------

ENTETE = (
    ",trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
    "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud"
)


def ligne(n, amt, heure="14", fraude=0):
    return (f'{n},2019-01-01 {heure}:00:18,2703186189652095,"fraud_Rippin, Kub",misc_net,{amt},Jennifer,Banks,F,'
            f'561 Perry Cove,Moravian Falls,NC,28654,36.0788,-81.1781,3495,"Psychologist",1988-03-09,'
            f"tx{n},1325376018,36.011293,-82.048315,{fraude}")


def envoyer(texte: str, *roles):
    return client.post("/upload", files={"fichier": ("test.csv", texte.encode(), "text/csv")},
                       headers={"Authorization": f"Bearer {jeton(*roles)}"})


def test_upload_avec_etiquette_calcule_les_metriques():
    texte = "\n".join([ENTETE, ligne(0, 4.97), ligne(1, 1500, "23", fraude=1), ligne(2, 30)]) + "\n"
    r = envoyer(texte, "testeur")
    assert r.status_code == 200
    corps = r.json()
    assert corps["lignes"] == 3 and corps["rejetees"] == 0
    assert sum(corps["decisions"].values()) == 3 and corps["decisions"]["accepter"] == 2
    m = corps["metriques"]
    assert m["matrice_confusion"] == {"vp": 1, "fp": 0, "fn": 0, "vn": 2}
    assert m["rappel"] == 1.0 and m["montant_intercepte"] == 1500.0
    assert app.state.audit.lignes[-1]["action"] == "import_fichier"


def test_upload_sans_etiquette_metriques_null():
    entete, l0 = ENTETE.rsplit(",", 1)[0], ligne(0, 4.97).rsplit(",", 1)[0]
    r = envoyer(f"{entete}\n{l0}\n", "testeur")
    assert r.status_code == 200 and r.json()["metriques"] is None


def test_upload_invalide_422_et_pas_d_audit():
    r = envoyer("a,b\n1,2\n", "testeur")
    assert r.status_code == 422 and r.json()["error"]["code"] == "donnees_invalides"
    assert "refusé" in r.json()["error"]["message"]
    assert app.state.audit.lignes == []


def test_upload_trop_gros_413(monkeypatch):
    from api import routes_clients

    monkeypatch.setattr(routes_clients, "TAILLE_MAX", 10)
    r = envoyer("\n".join([ENTETE, ligne(0, 1)]), "testeur")
    assert r.status_code == 413 and r.json()["error"]["code"] == "fichier_trop_gros"


def test_upload_admin_403():
    assert envoyer(f"{ENTETE}\n{ligne(0, 1)}\n", "admin").status_code == 403


# --- MongoDB (mongomock) -----------------------------------------------------------------

def test_mongo_journal_et_alertes():
    base = mongomock.MongoClient()["fraudguard"]
    m = Mongo(base)
    m.creer_index()
    d = {"tenant_id": "banque-demo", "transaction_id": "t1", "card_id": "c1", "event_time": 10, "amount": 5.0,
         "category": "c", "merchant": "m", "decision": "refuser", "score": 0.9, "latence_ms": 3.0, "decide_le": 100,
         "raisons": ["non stockées"]}
    m.enregistrer(d)
    m.enregistrer({**d, "decision": "accepter"})  # rejeu Kafka : la première version reste
    m.enregistrer({**d, "transaction_id": "t2", "event_time": 20, "decide_le": 200})
    m.enregistrer({**d, "tenant_id": "autre", "transaction_id": "t3"})
    assert [x["transaction_id"] for x in m.par_cartes("banque-demo", ["c1"])] == ["t2", "t1"]
    assert m.par_cartes("banque-demo", ["c1"])[1]["decision"] == "refuser"
    assert "raisons" not in m.par_cartes("banque-demo", ["c1"])[0]
    assert [x["transaction_id"] for x in m.par_cartes("banque-demo", ["c1"], depuis_ms=15)] == ["t2"]
    assert len(m.du_jour("banque-demo", 0, 150)) == 1
    base["alerts"].insert_many([
        {"tenant_id": "banque-demo", "alert_id": "A1", "transaction_id": "t1", "card_id": "c1", "statut": "ouverte"},
        {"tenant_id": "banque-demo", "alert_id": "A2", "transaction_id": "t2", "card_id": "c2", "statut": "cloturee"},
        {"tenant_id": "autre", "alert_id": "A3", "transaction_id": "t1", "card_id": "c1", "statut": "ouverte"},
    ])
    assert m.ouvertes("banque-demo") == 1 and m.ouvertes("banque-demo", ["c2"]) == 0
    assert m.par_transactions("banque-demo", ["t1", "t2"]) == {"t1": "A1", "t2": "A2"}
