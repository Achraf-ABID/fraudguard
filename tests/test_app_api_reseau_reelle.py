"""M4-10 : la page Réseau face au vrai endpoint GET /graph/{id} de M2-12 (graphe en mémoire, comme Neo4j).

Départ d'un client ou d'un commerçant (nom avec espaces et virgule), profondeur 1 ou 2, mêmes champs
que le mode démo, libellés masqués selon le rôle, lecture tracée dans l'audit.
"""

import importlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

pytest.importorskip("api.routes_operations", reason="endpoints M2-12 pas encore fusionnés")

from fastapi.testclient import TestClient

from api import auth
from api.main import app
from app.client import ApiClient, ApiError
from app.demo import DemoApi

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
MARCHAND = "Rippin, Kub and Mann"


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    depots = importlib.import_module("api.depots")
    graphe = importlib.import_module("api.graphe").GrapheMemoire()
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    clients = depots.ClientsMemoire()
    for cid, prenom, nom, carte in [(102, "Camille", "Garcia", "carte-a"), (103, "Paul", "Martin", "carte-p")]:
        clients.ajouter_client(client_id=cid, tenant_id="banque-demo", prenom=prenom, nom=nom, ville="Metz",
                               tranche_age="30-39")
        clients.ajouter_carte(card_id=carte, client_id=cid, tenant_id="banque-demo", derniers_4="1234")
    graphe.ajouter("banque-demo", 102, "carte-a", MARCHAND, nb=4, risque="eleve")
    graphe.ajouter("banque-demo", 102, "carte-a", "Kirlin and Sons", nb=1)
    graphe.ajouter("banque-demo", 103, "carte-p", MARCHAND, nb=2)
    nouveaux = {"clients": clients, "graphe": graphe, "alertes": depots.AlertesMemoire(),
                "audit": depots.AuditMemoire()}
    anciens = {nom: getattr(app.state, nom, None) for nom in nouveaux}
    for nom, valeur in nouveaux.items():
        setattr(app.state, nom, valeur)
    yield
    for nom, valeur in anciens.items():
        setattr(app.state, nom, valeur)


def api(role="analyste"):
    maintenant = int(time.time())
    jeton = jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": role, "preferred_username": role,
                        "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": [role]},
                        "tenant_id": "banque-demo"}, KEY, algorithm="RS256")
    return ApiClient("http://testserver", jeton=lambda: jeton, http=TestClient(app))


def memes_champs(vraie: dict, demo: dict):
    assert set(vraie) == set(demo)
    assert set(vraie["noeuds"][0]) == set(demo["noeuds"][0])
    assert set(vraie["liens"][0]) == set(demo["liens"][0])


def test_depuis_un_client():
    g = api().reseau("102", "client", 1)
    memes_champs(g, DemoApi("analyste").reseau("101", "client", 1))
    assert {n["id"] for n in g["noeuds"]} == {"client:102", f"marchand:{MARCHAND}", "marchand:Kirlin and Sons"}


def test_depuis_un_commercant_au_nom_complique():
    demo = DemoApi("analyste")
    marchand_demo = next(t["merchant"] for t in demo._transactions)
    g = api().reseau(MARCHAND, "marchand", 1)
    memes_champs(g, demo.reseau(marchand_demo, "marchand", 1))
    assert {n["id"] for n in g["noeuds"]} == {f"marchand:{MARCHAND}", "client:102", "client:103"}


def test_profondeur_2_et_libelles_masques():
    g = api("testeur").reseau("102", "client", 2)
    assert "client:103" in {n["id"] for n in g["noeuds"]}  # autre client du même commerçant
    assert all(n["label"].endswith("***") for n in g["noeuds"] if n["type"] == "client")
    sup = api("superviseur").reseau("102", "client", 1)
    assert any(n["label"] == "Camille Garcia" for n in sup["noeuds"])


def test_lecture_tracee_dans_l_audit_comme_la_demo():
    api().reseau("102", "client", 1)
    assert [ligne["action"] for ligne in app.state.audit.lignes][-1] == "lecture_reseau"
    demo = DemoApi("superviseur")
    demo.reseau("101", "client", 1)
    ligne = demo.audit()["items"][0]
    assert (ligne["action"], ligne["objet_id"], ligne["client_id"]) == ("lecture_reseau", "client:101", 101)


@pytest.mark.parametrize(("noeud", "type_noeud", "code"), [
    ("999", "client", 404), ("Inconnu", "marchand", 404), ("abc", "client", 400)])
def test_erreurs_affichees_par_la_page(noeud, type_noeud, code):
    with pytest.raises(ApiError) as e:
        api().reseau(noeud, type_noeud, 1)
    assert e.value.status == code
    with pytest.raises(ApiError) as e:
        DemoApi("analyste").reseau(noeud, type_noeud, 1)
    assert e.value.status == code
