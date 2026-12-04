"""M4-12 : les pages Audit et RGPD face aux vrais endpoints (GET /audit de M2-12, /rgpd/… de M2-11).

Mêmes champs que le mode démo, filtres par date, export complet et effets de l'effacement,
dont l'avertissement « copies à reprendre » quand un nettoyage échoue.
"""

import importlib
import json
import time
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

pytest.importorskip("api.routes_rgpd", reason="endpoints M2-11 pas encore fusionnés")

from fastapi.testclient import TestClient

from api import auth
from api.main import app
from app import ui
from app.client import ApiClient, ApiError
from app.demo import DemoApi

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    depots = importlib.import_module("api.depots")
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    clients = depots.ClientsMemoire()
    clients.ajouter_client(client_id=102, tenant_id="banque-demo", prenom="Camille", nom="Garcia",
                           adresse="27 rue des Lilas, Metz", ville="Metz", date_naissance="1990-05-14",
                           metier="Architecte", tranche_age="30-39")
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="1234")
    nouveaux = {"clients": clients, "audit": depots.AuditMemoire(), "alertes": depots.AlertesMemoire(),
                "decisions": depots.DecisionsMemoire(), "graphe": importlib.import_module("api.graphe").GrapheMemoire(),
                "cartes": importlib.import_module("api.cartes").EtatCartesMemoire()}
    anciens = {nom: getattr(app.state, nom, None) for nom in nouveaux}
    for nom, valeur in nouveaux.items():
        setattr(app.state, nom, valeur)
    yield
    for nom, valeur in anciens.items():
        setattr(app.state, nom, valeur)


def api(role="superviseur"):
    maintenant = int(time.time())
    jeton = jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": role, "preferred_username": role,
                        "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": [role]},
                        "tenant_id": "banque-demo"}, KEY, algorithm="RS256")
    return ApiClient("http://testserver", jeton=lambda: jeton, http=TestClient(app))


# --- Audit ------------------------------------------------------------------------------------


def test_journal_memes_champs_que_la_demo():
    api().fiche_client(102)
    vraie = api().audit()
    demo = DemoApi("superviseur")
    demo.fiche_client(101)
    attendu = demo.audit()
    assert set(vraie) == set(attendu)
    assert set(vraie["items"][0]) == set(attendu["items"][0])


def test_filtre_par_date_et_par_action():
    api().fiche_client(102)
    aujourd_hui = datetime.now(UTC).date().isoformat()
    assert api().audit(depuis=aujourd_hui, jusqua=aujourd_hui)["items"]
    assert not api().audit(depuis="2020-01-01", jusqua="2020-01-02")["items"]
    assert {x["action"] for x in api().audit(action="lecture_fiche")["items"]} == {"lecture_fiche"}
    demo = DemoApi("superviseur")
    demo.fiche_client(101)
    assert demo.audit(depuis=aujourd_hui, jusqua=aujourd_hui)["items"]
    assert not demo.audit(depuis="2020-01-01", jusqua="2020-01-02")["items"]


def test_lire_l_audit_est_trace_comme_dans_la_demo():
    api().audit()
    assert app.state.audit.lignes[-1]["action"] == "lecture_audit"
    demo = DemoApi("superviseur")
    demo.audit()
    assert demo.audit()["items"][0]["action"] == "lecture_audit"


def test_audit_reserve_au_superviseur():
    with pytest.raises(ApiError) as e:
        api("analyste").audit()
    assert e.value.status == 403


# --- RGPD -------------------------------------------------------------------------------------


def test_export_meme_document_que_la_demo():
    vrai = json.loads(api().rgpd_export(102))
    demo = json.loads(DemoApi("superviseur").rgpd_export(101))
    assert set(vrai) == set(demo)
    assert set(vrai["client"]) == set(demo["client"])
    assert vrai["client"]["nom"] == "Garcia"  # c'est la demande du client : en clair
    assert [libelle for _, libelle, _ in ui.resume_export_rgpd(vrai)] == \
        ["Demande", "Cartes", "Paiements", "Alertes", "Généré le"]


def test_effacement_memes_effets_que_la_demo():
    vrai = api().rgpd_effacer(102, "Demande écrite du 30/11/2026")
    demo = DemoApi("superviseur").rgpd_effacer(101, "Demande écrite du 30/11/2026")
    assert set(vrai) == set(demo) and set(vrai["effets"]) == set(demo["effets"])
    assert any("Redis" in ligne for ligne in ui.effets_effacement(vrai))
    with pytest.raises(ApiError) as e:
        api().fiche_client(102)
    assert e.value.status == 404


def test_effacement_motif_obligatoire():
    for appel in (lambda: api().rgpd_effacer(102, " "), lambda: DemoApi("superviseur").rgpd_effacer(101, " ")):
        with pytest.raises(ApiError) as e:
            appel()
        assert e.value.status == 400


def test_copies_a_reprendre_signalees(monkeypatch):
    """Si Neo4j est en panne, l'identité est quand même effacée et l'API le signale : la page doit l'afficher."""
    def panne(*_):
        raise RuntimeError("Neo4j injoignable")

    monkeypatch.setattr(app.state.graphe, "effacer_client", panne)
    r = api().rgpd_effacer(102, "Demande écrite")
    assert r["a_reprendre"] == ["neo4j"]
    assert not any("Neo4j" in ligne for ligne in ui.effets_effacement(r))  # pas annoncé comme fait
