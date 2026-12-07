"""M4-14 : la page Réglages face aux vrais endpoints /config/thresholds (M2-12, simulation M5-09).

Lecture des seuils (y compris les seuils par défaut, jamais réglés : maj_le = null), simulation
puis application, mêmes champs que le mode démo, erreurs affichées par la page.
"""

import importlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

pytest.importorskip("api.routes_operations", reason="endpoints M2-12 pas encore fusionnés")
pytest.importorskip("ml.simulation", reason="simulation M5-09 pas encore fusionnée")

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
    nouveaux = {"cartes": importlib.import_module("api.cartes").EtatCartesMemoire(),
                "audit": depots.AuditMemoire(), "decisions": depots.DecisionsMemoire(),
                "alertes": depots.AlertesMemoire()}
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


def test_seuils_par_defaut_affichables():
    """Jamais réglés : maj_le et maj_par valent null. La page ne doit pas planter (bug corrigé)."""
    s = api().seuils()
    assert set(s) == set(DemoApi("superviseur").seuils())
    assert s["maj_le"] is None
    assert ui.dernier_reglage(s["maj_le"], s["maj_par"]) == ("Par défaut", "seuils publiés avec le modèle")


def test_simuler_puis_appliquer():
    sim = api().regler_seuils(0.40, 0.90, simuler=True)
    assert set(sim) == set(DemoApi("superviseur").regler_seuils(0.40, 0.90, simuler=True))
    for cote in ("avant", "apres"):
        assert set(sim[cote]) == {"refus", "3ds", "fraudes_manquees"}
    assert api().seuils()["seuil_3ds"] != 0.40  # simuler ne change rien
    r = api().regler_seuils(0.40, 0.90)
    assert set(r) == set(DemoApi("superviseur").regler_seuils(0.40, 0.90))
    apres = api().seuils()
    assert (apres["seuil_3ds"], apres["seuil_refus"], apres["maj_par"]) == (0.40, 0.90, "superviseur")
    valeur, aide = ui.dernier_reglage(apres["maj_le"], apres["maj_par"])
    assert valeur != "Par défaut" and "superviseur" in aide


def test_seuils_au_millieme():
    """Les seuils choisis par le coût peuvent être très bas (M5-05) : la page règle au millième."""
    api().regler_seuils(0.004, 0.5)
    assert api().seuils()["seuil_3ds"] == 0.004


@pytest.mark.parametrize(("s3", "sr", "code"), [(0.9, 0.5, 400), (0.5, 0.5, 400)])
def test_seuils_incoherents(s3, sr, code):
    with pytest.raises(ApiError) as e:
        api().regler_seuils(s3, sr)
    assert e.value.status == code
    with pytest.raises(ApiError) as e:
        DemoApi("superviseur").regler_seuils(s3, sr)
    assert e.value.status == code


def test_reserve_au_superviseur():
    with pytest.raises(ApiError) as e:
        api("analyste").seuils()
    assert e.value.status == 403
