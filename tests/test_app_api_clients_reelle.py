"""M4-05, M4-07, M4-08 : les pages Accueil, Clients et Importer face aux vrais endpoints (M2-08).

Le client du site appelle l'API FastAPI réelle, avec un vrai jeton signé et le stockage
en mémoire de l'API. On vérifie que chaque réponse a les mêmes champs que le mode démo :
les pages fonctionnent donc pareil en démo et avec l'API.

Ignoré tant que api/routes_clients.py (PR M2-08) n'est pas fusionné.
"""

import importlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

pytest.importorskip("api.routes_clients", reason="endpoints M2-08 pas encore fusionnés")
pytest.importorskip("numpy", reason="métriques de /upload calculées par ml/metrics.py")

from fastapi.testclient import TestClient

from api import auth
from api.main import app
from app.client import ApiClient, ApiError
from app.demo import DemoApi
from tests.test_ingestion_validation import LIGNE, fichier

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ROLES = ("testeur", "analyste", "superviseur")


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    depots = importlib.import_module("api.depots")  # fichier ajouté par M2-08
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    clients = depots.ClientsMemoire()
    clients.ajouter_client(tenant_id="banque-demo", client_id=102, prenom="Camille", nom="Garcia",
                           adresse="27 rue des Lilas", ville="Metz", date_naissance="1990-05-14",
                           metier="Architecte", tranche_age="30-39")
    clients.ajouter_carte(tenant_id="banque-demo", card_id="c-1", client_id=102, derniers_4="5146", statut="active")
    # app.state (Starlette) ne se prête pas à monkeypatch : on sauvegarde et on remet à la main
    nouveaux = {"clients": clients, "decisions": depots.DecisionsMemoire(), "alertes": depots.AlertesMemoire()}
    anciens = {nom: getattr(app.state, nom, None) for nom in nouveaux}
    for nom, valeur in nouveaux.items():
        setattr(app.state, nom, valeur)
    yield
    for nom, valeur in anciens.items():
        setattr(app.state, nom, valeur)


def api(role):
    maintenant = int(time.time())
    jeton = jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": role, "preferred_username": role,
                        "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": [role]},
                        "tenant_id": "banque-demo"}, KEY, algorithm="RS256")
    return ApiClient("http://testserver", jeton=lambda: jeton, http=TestClient(app))


def memes_champs(vraie: dict, demo: dict):
    assert set(vraie) == set(demo), f"API seule : {set(vraie) - set(demo)}, démo seule : {set(demo) - set(vraie)}"


@pytest.mark.parametrize("role", ["analyste", "admin"])
def test_accueil(role):
    memes_champs(api(role).stats_today(), DemoApi(role).stats_today())


@pytest.mark.parametrize("role", ROLES)
def test_recherche_et_fiche(role):
    demo = DemoApi(role)
    r = api(role).chercher_clients("me")
    memes_champs(r, demo.chercher_clients("me"))
    memes_champs(r["items"][0], demo.chercher_clients("me")["items"][0])
    fiche = api(role).fiche_client(102, motif="a-1")
    memes_champs(fiche, demo.fiche_client(101, motif="a-1"))
    memes_champs(fiche["identite"], demo.fiche_client(101, motif="a-1")["identite"])


def test_masquage_identique_a_la_demo():
    assert api("testeur").fiche_client(102)["identite"]["adresse"] is None
    assert api("analyste").fiche_client(102, motif="a-1")["identite"]["date_naissance"].endswith(" ans")
    assert api("superviseur").fiche_client(102)["identite"]["metier"] == "Architecte"


def test_historique_et_profil_de_carte():
    demo = DemoApi("analyste")
    memes_champs(api("analyste").transactions_client(102, motif="a-1"), demo.transactions_client(101, motif="a-1"))
    memes_champs(api("analyste").profil_carte("c-1"), demo.profil_carte(next(iter(demo._cartes))))


@pytest.mark.parametrize(("appel", "code"), [
    (lambda: api("analyste").fiche_client(102), 400),      # motif obligatoire
    (lambda: api("admin").fiche_client(102, motif="x"), 403),
    (lambda: api("superviseur").fiche_client(999), 404),
    (lambda: api("testeur").chercher_clients("m"), 400),
])
def test_erreurs_affichees_par_le_site(appel, code):
    with pytest.raises(ApiError) as e:
        appel()
    assert e.value.status == code and e.value.message


def test_importer_meme_reponse_que_la_demo():
    contenu = fichier(LIGNE, LIGNE).encode()
    vraie, demo = api("testeur").importer("t.csv", contenu), DemoApi("testeur").importer("t.csv", contenu)
    memes_champs(vraie, demo)
    memes_champs(vraie["metriques"], demo["metriques"])
