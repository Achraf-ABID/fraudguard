"""Tests M2-09 : masquage selon le rôle, de bout en bout (docs/api.md § 1.5).

« Terminé quand : tableau d'affichage par rôle respecté » : chaque case du tableau est vérifiée
par un appel HTTP réel, et aucune route ne laisse sortir une donnée personnelle non autorisée.
"""

import json
import logging
import re
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth, masquage
from api.cartes import EtatCartesMemoire
from api.decision import seuils_par_defaut
from api.depots import AlertesMemoire, AuditMemoire, ClientsMemoire, DecisionsMemoire
from api.graphe import GrapheMemoire
from api.main import app
from api.schemas import Transaction

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(app)
AGE = masquage.age("1988-03-09")

JENNIFER = {"client_id": 102, "tenant_id": "banque-demo", "prenom": "Jennifer", "nom": "Banks",
            "adresse": "561 Perry Cove, Lyon", "date_naissance": "1988-03-09", "metier": "Psychologue",
            "ville": "Lyon", "tranche_age": "30-39"}
# Données qui ne doivent JAMAIS sortir pour un testeur ou un analyste
SECRETS = ["Jennifer", "Banks", "Perry Cove", "1988-03-09", "Psychologue", "4417"]


def jeton(*roles, tenant="banque-demo"):
    now = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": "u", "preferred_username": "u",
                       "iat": now, "exp": now + 300, "realm_access": {"roles": list(roles)}, "tenant_id": tenant},
                      KEY, algorithm="RS256")


def appel(methode, url, *roles, **kw):
    return client.request(methode, url, headers={"Authorization": f"Bearer {jeton(*roles)}"}, **kw)


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    clients = ClientsMemoire()
    clients.ajouter_client(**JENNIFER)
    # numéro complet en base par erreur : seuls les 4 derniers chiffres doivent sortir
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="4417 1234")
    decisions, alertes = DecisionsMemoire(), AlertesMemoire()
    decisions.enregistrer({"tenant_id": "banque-demo", "transaction_id": "t1", "card_id": "carte-a",
                           "event_time": 1_700_000_000_000, "amount": 42.0, "category": "grocery_pos",
                           "merchant": "M", "decision": "accepter", "score": 0.1, "latence_ms": 2.0,
                           "decide_le": int(time.time() * 1000)})
    cartes = EtatCartesMemoire()
    cartes.definir("banque-demo", "carte-a", tranche_age="30-39")
    cartes.enregistrer("banque-demo", Transaction(transaction_id="t1", card_id="carte-a", event_time=1_700_000_000_000,
                                                  amount=42.0, category="grocery_pos", merchant="M", merch_lat=0,
                                                  merch_long=0, distance_km=1, city_pop=1))
    app.state.clients, app.state.decisions, app.state.alertes = clients, decisions, alertes
    app.state.audit, app.state.cartes, app.state.seuils = AuditMemoire(), cartes, seuils_par_defaut()
    app.state.graphe = GrapheMemoire()


# --- 1. Le tableau, case par case, par HTTP ---------------------------------------------------

ATTENDU = {
    "testeur": {"nom": "J. B***", "prenom": None, "adresse": None, "date_naissance": "30-39", "metier": None},
    "analyste": {"nom": "J. B***", "prenom": None, "adresse": "Lyon", "date_naissance": f"{AGE} ans", "metier": None},
    "superviseur": {"nom": "Banks", "prenom": "Jennifer", "adresse": "561 Perry Cove, Lyon",
                    "date_naissance": "1988-03-09", "metier": "Psychologue"},
}
CASES = [(role, champ) for role in ATTENDU for champ in ATTENDU[role]]


@pytest.mark.parametrize("role,champ", CASES, ids=[f"{r}-{c}" for r, c in CASES])
def test_fiche_case_du_tableau(role, champ):
    r = appel("GET", "/clients/102", role, params={"motif": "ALERTE-1"})
    assert r.status_code == 200
    assert r.json()["identite"][champ] == ATTENDU[role][champ]


@pytest.mark.parametrize("role,attendu", [("testeur", "J. B***"), ("analyste", "J. B***"),
                                          ("superviseur", "Jennifer Banks")])
def test_liste_nom_affiche(role, attendu):
    assert appel("GET", "/clients", role, params={"q": "lyon"}).json()["items"][0]["nom_affiche"] == attendu


@pytest.mark.parametrize("role", ["testeur", "analyste", "superviseur"])
def test_numero_de_carte_identique_pour_tous(role):
    cartes = appel("GET", "/clients/102", role, params={"motif": "ALERTE-1"}).json()["cartes"]
    assert [c["numero"] for c in cartes] == ["**** 1234"]


def routes(*prefixes, methode=None):
    """(méthode, chemin) de toutes les routes publiées dans OpenAPI : une nouvelle route est testée d'office."""
    return [(m.upper(), chemin) for chemin, ops in sorted(app.openapi()["paths"].items()) for m in ops
            if (not prefixes or chemin.startswith(prefixes)) and (methode is None or m.upper() == methode)]


def test_les_routes_sont_bien_listees():
    assert ("GET", "/clients/{client_id}") in routes() and ("POST", "/upload") in routes()


@pytest.mark.parametrize("methode,chemin", routes("/clients", "/cards", "/upload", "/rgpd"))
def test_admin_403_sur_toute_route_de_donnees_client(methode, chemin):
    url = chemin.format(client_id=102, card_id="carte-a")
    r = appel(methode, url, "admin", params={"q": "lyon"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "acces_interdit"


def test_tableau_de_la_doc_et_du_code_concordent():
    """docs/api.md § 1.5 et api/masquage.TABLEAU décrivent les mêmes champs et les mêmes rôles."""
    texte = Path("docs/api.md").read_text(encoding="utf-8")
    section = texte.split("### 1.5")[1].split("### 1.6")[0]
    entete = next(ligne for ligne in section.splitlines() if ligne.startswith("| Champ"))
    assert [c.strip() for c in entete.strip("|").split("|")][1:] == [*masquage.ROLES_AVEC_DONNEES, "admin"]
    for champ in masquage.TABLEAU:
        assert re.search(rf"`{champ}`", section), champ
    for regles in masquage.TABLEAU.values():
        assert set(regles) == set(masquage.ROLES_AVEC_DONNEES)
    assert f"âge (`{AGE} ans`)".replace(str(AGE), "34") in section


# --- 2. Aucune fuite : toutes les routes GET, testeur et analyste -----------------------------

@pytest.mark.parametrize("role", ["testeur", "analyste"])
def test_aucune_route_ne_laisse_sortir_une_donnee_personnelle(role, caplog):
    caplog.set_level(logging.DEBUG)
    vus = []
    app.state.alertes.alertes.append({"tenant_id": "banque-demo", "alert_id": "a-1", "transaction_id": "t1",
                                      "card_id": "carte-a", "statut": "ouverte", "score": 0.9, "merchant": "M"})
    app.state.graphe.ajouter("banque-demo", 102, "carte-a", "M")
    for _, chemin in routes(methode="GET"):
        url = chemin.format(client_id=102, card_id="carte-a", alert_id="a-1", noeud_id="102")
        r = appel("GET", url, role, params={"q": "lyon", "motif": "ALERTE-1"})
        if chemin in ("/audit", "/config/thresholds"):  # superviseur seulement
            assert r.status_code == 403
            continue
        assert r.status_code == 200, (url, r.status_code, r.text)
        corps = json.dumps(r.json(), ensure_ascii=False)
        for secret in SECRETS:
            assert secret not in corps, f"{secret!r} sort de {url} pour {role}"
        vus.append(url)
    assert {"/clients", "/clients/102", "/clients/102/transactions", "/cards/carte-a/profile", "/alerts",
            "/alerts/a-1", "/graph/102"} <= set(vus)
    for secret in SECRETS:
        assert secret not in caplog.text


def test_upload_ne_renvoie_ni_ne_garde_les_identites():
    entete = ("trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
              "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud")
    ligne = ("2019-01-01 14:00:18,2703186189652095,M,misc_net,4.97,Jennifer,Banks,F,561 Perry Cove,Lyon,NC,28654,"
             "36.07,-81.17,3495,Psychologue,1988-03-09,tx1,1325376018,36.01,-82.04,0")
    r = client.post("/upload", files={"fichier": ("f.csv", f"{entete}\n{ligne}\n".encode(), "text/csv")},
                    headers={"Authorization": f"Bearer {jeton('testeur')}"})
    assert r.status_code == 200
    corps = r.text
    for secret in ["Jennifer", "Banks", "Perry Cove", "1988-03-09", "Psychologue", "2703186189652095"]:
        assert secret not in corps


# --- 3. Fermé par défaut et données sales ---------------------------------------------------

@pytest.mark.parametrize("role", ["admin", "aucun", "Superviseur", ""])
def test_role_hors_tableau_refuse(role):
    with pytest.raises(masquage.AccesRefuse):
        masquage.identite(JENNIFER, role)
    with pytest.raises(masquage.AccesRefuse):
        masquage.nom_affiche(JENNIFER, role)


def test_acces_refuse_devient_403():
    from fastapi import FastAPI

    from api import erreurs

    mini = FastAPI()
    erreurs.installer(mini)

    @mini.get("/x")
    def _x():
        return masquage.identite(JENNIFER, "admin")

    r = TestClient(mini).get("/x")
    assert r.status_code == 403 and "admin" not in r.text and "Jennifer" not in r.text


@pytest.mark.parametrize("prenom,nom,attendu", [
    ("Jennifer", "Banks", "J. B***"),
    ("  jennifer ", " banks", "J. B***"),
    ("Jean-Pierre", "de La Tour", "J. D***"),
    ("Élodie", "Ørsted", "É. Ø***"),
    (None, "Banks", "B***"),
    ("Jennifer", "", "J."),
    ("", None, None),
])
def test_initiales_donnees_sales(prenom, nom, attendu):
    c = {"prenom": prenom, "nom": nom}
    assert masquage.initiales(c) == attendu
    assert masquage.identite(c, "testeur")["nom"] == attendu


@pytest.mark.parametrize("valeur", [None, "", "pas-une-date", "1988-13-45", 19880309])
def test_date_illisible_donne_null_pour_l_analyste(valeur):
    assert masquage.identite({**JENNIFER, "date_naissance": valeur}, "analyste")["date_naissance"] is None


@pytest.mark.parametrize("brut,attendu", [("1234", "**** 1234"), ("4417 1234", "**** 1234"),
                                          ("2703186189651234", "**** 1234"), ("12", "****"), (None, "****"),
                                          (1234, "**** 1234")])
def test_numero_carte_jamais_plus_de_4_chiffres(brut, attendu):
    assert masquage.numero_carte(brut) == attendu


def test_superviseur_champ_vide_vaut_null():
    assert masquage.identite({**JENNIFER, "metier": "", "adresse": None}, "superviseur")["metier"] is None


# --- 4. Erreurs, journal et cache -----------------------------------------------------------

def test_erreur_inattendue_sans_trace_ni_donnee(monkeypatch, caplog):
    class Casse(ClientsMemoire):
        def client(self, tenant_id, client_id):
            raise RuntimeError("échec en lisant Jennifer Banks, 561 Perry Cove")

    app.state.clients = Casse()
    caplog.set_level(logging.DEBUG)
    r = TestClient(app, raise_server_exceptions=False).get(
        "/clients/102", params={"motif": "A"}, headers={"Authorization": f"Bearer {jeton('superviseur')}"})
    assert r.status_code == 500 and r.json()["error"]["code"] == "erreur_interne"
    assert "Jennifer" not in r.text and "Traceback" not in r.text
    assert "RuntimeError" in caplog.text and "Jennifer" not in caplog.text


def test_validation_ne_recopie_pas_les_valeurs():
    r = appel("POST", "/score", "testeur", json={"transaction_id": "Jennifer Banks", "amount": "Perry Cove"})
    assert r.status_code == 422 and "Jennifer" not in r.text and "Perry" not in r.text


def test_reponses_sensibles_jamais_en_cache():
    r = appel("GET", "/clients/102", "superviseur")
    assert r.headers["cache-control"] == "no-store" and r.headers["pragma"] == "no-cache"
    assert appel("GET", "/clients/999", "superviseur").headers["cache-control"] == "no-store"  # erreurs aussi
    assert "cache-control" not in client.get("/health").headers
