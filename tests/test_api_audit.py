"""Tests M2-10 : « toute consultation crée une ligne d'audit » (api/audit.py, docs/api.md § 1.6)."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import audit, auth
from api.cartes import EtatCartesMemoire
from api.decision import seuils_par_defaut
from api.depots import AlertesMemoire, AuditMemoire, ClientsMemoire, DecisionsMemoire
from api.graphe import GrapheMemoire
from api.main import app

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(app)
CSV = ("trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,lat,long,"
       "city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long\n"
       "2019-01-01 14:00:18,2703186189652095,M,misc_net,4.97,Jennifer,Banks,F,1 rue,Lyon,NC,28654,36.07,-81.17,"
       "3495,Psychologue,1988-03-09,tx1,1325376018,36.01,-82.04\n")


def jeton(*roles, nom="alice"):
    now = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": nom, "preferred_username": nom,
                       "iat": now, "exp": now + 300, "realm_access": {"roles": list(roles)},
                       "tenant_id": "banque-demo"}, KEY, algorithm="RS256")


def appel(methode, url, role="analyste", **kw):
    entetes = {"Authorization": f"Bearer {jeton(role)}", **kw.pop("headers", {})}
    return client.request(methode, url, headers=entetes, **kw)


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    monkeypatch.delenv("FRAUDGUARD_PROXY_CONFIANCE", raising=False)
    clients = ClientsMemoire()
    clients.ajouter_client(client_id=102, tenant_id="banque-demo", prenom="Jennifer", nom="Banks", ville="Lyon",
                           tranche_age="30-39", date_naissance="1988-03-09")
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="1234")
    app.state.clients, app.state.audit = clients, AuditMemoire()
    app.state.decisions, app.state.alertes = DecisionsMemoire(), AlertesMemoire()
    app.state.cartes, app.state.seuils = EtatCartesMemoire(), seuils_par_defaut()
    app.state.graphe = GrapheMemoire()


def lignes():
    return app.state.audit.lignes


# --- 1. Chaque consultation : une ligne, complète -------------------------------------------

@pytest.mark.parametrize("methode,url,params,attendu", [
    ("GET", "/clients", {"q": "Jennifer Banks"},
     {"action": "recherche_client", "objet": "recherche", "objet_id": None, "client_id": None, "motif": None}),
    ("GET", "/clients/102", {"motif": "ALERTE-42"},
     {"action": "lecture_fiche", "objet": "client", "objet_id": "102", "client_id": 102, "motif": "ALERTE-42"}),
    ("GET", "/clients/102/transactions", {"motif": "ALERTE-42"},
     {"action": "lecture_fiche", "objet": "transactions", "objet_id": "102", "client_id": 102, "motif": "ALERTE-42"}),
    ("GET", "/cards/carte-a/profile", {},
     {"action": "lecture_carte", "objet": "carte", "objet_id": "carte-a", "client_id": 102, "motif": None}),
])
def test_une_ligne_par_consultation(methode, url, params, attendu):
    r = appel(methode, url, params=params)
    assert r.status_code == 200, r.text
    assert lignes() == [{"tenant_id": "banque-demo", "utilisateur": "alice", "role": "analyste", "ip": None,
                         **attendu}]


def test_import_de_fichier_trace():
    r = client.post("/upload", files={"fichier": ("mars.csv", CSV.encode(), "text/csv")},
                    headers={"Authorization": f"Bearer {jeton('testeur')}"})
    assert r.status_code == 200
    assert [(ligne["action"], ligne["objet"], ligne["objet_id"], ligne["role"]) for ligne in lignes()] == [
        ("import_fichier", "fichier", "mars.csv", "testeur")]


# Chaque route qui touche aux données client ou agit sur elles, et comment l'appeler
APPELS = {
    ("GET", "/clients"): {"params": {"q": "lyon"}},
    ("GET", "/clients/{client_id}"): {"params": {"motif": "ALERTE-1"}},
    ("GET", "/clients/{client_id}/transactions"): {"params": {"motif": "ALERTE-1"}},
    ("GET", "/cards/{card_id}/profile"): {},
    ("POST", "/cards/{card_id}/block"): {"json": {"motif": "ALERTE-1"}},
    ("POST", "/upload"): {"files": {"fichier": ("f.csv", CSV.encode(), "text/csv")}},
    ("PATCH", "/alerts/{alert_id}"): {"json": {"statut": "confirmee"}},
    ("GET", "/graph/{noeud_id}"): {},
    ("GET", "/audit"): {},
    ("PUT", "/config/thresholds"): {"json": {"seuil_3ds": 0.4, "seuil_refus": 0.9}},
    ("POST", "/rgpd/{client_id}/export"): {},
    ("POST", "/rgpd/{client_id}/erase"): {"json": {"motif": "Demande écrite"}},
}
# Routes sans donnée client : volontairement non tracées (docs/api.md § 1.6)
NON_TRACEES = {("POST", "/score"), ("GET", "/stats/today"), ("GET", "/health"), ("GET", "/alerts"),
               ("GET", "/alerts/{alert_id}"), ("GET", "/config/thresholds")}


def test_chaque_route_a_une_regle_d_audit():
    """Une route ajoutée plus tard doit être classée ici : tracée ou volontairement non tracée."""
    routes = {(m.upper(), c) for c, ops in app.openapi()["paths"].items() for m in ops}
    assert routes == set(APPELS) | NON_TRACEES


@pytest.mark.parametrize("methode,chemin", sorted(APPELS))
def test_toute_route_de_donnees_client_est_tracee(methode, chemin):
    app.state.alertes.alertes.append({"tenant_id": "banque-demo", "alert_id": "a-1", "transaction_id": "t1",
                                      "card_id": "carte-a", "statut": "ouverte", "score": 0.9})
    app.state.graphe.ajouter("banque-demo", 102, "carte-a", "M1")
    url = chemin.format(client_id=102, card_id="carte-a", alert_id="a-1", noeud_id="102")
    r = client.request(methode, url, headers={"Authorization": f"Bearer {jeton('superviseur')}"},
                       **APPELS[(methode, chemin)])
    assert r.status_code in (200, 202), (chemin, r.text)
    assert len(lignes()) == 1, f"{methode} {chemin} ne crée pas exactement une ligne d'audit"


def test_indicateurs_du_jour_non_traces():
    """Agrégats sans donnée client : pas une consultation de fiche."""
    assert appel("GET", "/stats/today").status_code == 200 and lignes() == []


# --- 2. Ce que l'audit ne contient jamais ----------------------------------------------------

def test_le_texte_cherche_n_est_pas_garde():
    appel("GET", "/clients", params={"q": "Jennifer Banks"})
    assert "Jennifer" not in str(lignes()) and "Banks" not in str(lignes())


def test_refus_et_erreurs_sans_ligne():
    assert appel("GET", "/clients/102").status_code == 400  # analyste sans motif
    assert appel("GET", "/clients/999", params={"motif": "A"}).status_code == 404
    assert appel("GET", "/clients/102", role="admin").status_code == 403
    assert lignes() == []


# --- 3. Pas de lecture sans trace ---------------------------------------------------------------

@pytest.mark.parametrize("url,params", [("/clients/102", {"motif": "A"}), ("/clients/102/transactions", {"motif": "A"}),
                                         ("/clients", {"q": "lyon"}), ("/cards/carte-a/profile", {})])
def test_audit_en_panne_aucune_donnee_ne_sort(url, params):
    class Panne:
        def tracer(self, *a, **k):
            raise ConnectionError("PostgreSQL injoignable")

    app.state.audit = Panne()
    r = appel("GET", url, params=params, role="superviseur")
    assert r.status_code == 503 and r.json()["error"]["code"] == "service_indisponible"
    assert "Jennifer" not in r.text and "carte-a" not in r.text.replace(url, "")


# --- 4. Adresse IP ------------------------------------------------------------------------------

def test_ip_du_proxy_seulement_si_de_confiance(monkeypatch):
    appel("GET", "/clients/102", params={"motif": "A"}, headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"})
    assert lignes()[-1]["ip"] is None  # proxy non déclaré : l'en-tête est ignoré (il peut être falsifié)
    monkeypatch.setenv("FRAUDGUARD_PROXY_CONFIANCE", "1")
    appel("GET", "/clients/102", params={"motif": "A"}, headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"})
    assert lignes()[-1]["ip"] == "203.0.113.9"
    appel("GET", "/clients/102", params={"motif": "A"}, headers={"X-Forwarded-For": "<script>"})
    assert lignes()[-1]["ip"] is None  # valeur invalide : rien plutôt qu'une IP inventée


def test_action_inconnue_refusee():
    with pytest.raises(ValueError):
        audit.tracer(None, None, "lecture_secrete")
