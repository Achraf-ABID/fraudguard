"""M4-06 : la page Scénarios rejoue les 5 scénarios de M5-06 (ml/scenarios.py) sur POST /score."""

import importlib
import time
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import ui
from app.demo import DemoApi
from ml.scenarios import SCENARIOS, construire


def test_cinq_scenarios_affichables():
    """Chaque scénario a ce que la page affiche : titre, texte, icône Flaticon du menu et teinte du site."""
    pytest.importorskip("streamlit", reason="app/design.py dessine le site ; la CI n'installe pas Streamlit")
    from app.design import TEINTES

    assert len(SCENARIOS) == 5
    for nom, s in SCENARIOS.items():
        assert s["titre"] and s["texte"] and s["teinte"] in TEINTES, nom
        assert s["icone"].replace("-", "").isalpha(), nom


def test_construire_historique_puis_etapes():
    for nom, s in SCENARIOS.items():
        p = construire(nom)
        roles = [x["role"] for x in p]
        assert roles.index("etape") == len(roles) - len(s["etapes"])  # tout l'historique avant les étapes
        assert [x["attendu"] for x in p if x["role"] == "etape"] == [e[-1] for e in s["etapes"]]
        assert all(x["tx"]["event_time"] <= time.time() * 1000 for x in p)  # rien dans le futur


@pytest.mark.parametrize(("decision", "attendu", "conforme"), [
    ("accepter", "accepter", True), ("3ds", "alerte", True), ("refuser", "alerte", True),
    ("accepter", "alerte", False), ("3ds", "accepter", False)])
def test_est_conforme(decision, attendu, conforme):
    assert ui.est_conforme(decision, attendu) is conforme


def test_heure_affichee_sans_conversion():
    """L'étape de nuit à 2 h 14 s'affiche 02:14 : l'heure locale du porteur n'est pas convertie."""
    etape = [x for x in construire("nuit_en_ligne") if x["role"] == "etape"][-1]
    assert ui.date_ms(etape["tx"]["event_time"]).endswith("02:14")


def test_demo_rejoue_un_scenario():
    demo = DemoApi("testeur")
    reponses = [demo.score(p["tx"]) for p in construire("normal")]
    assert all(set(r) >= {"decision", "score", "raisons"} for r in reponses)


# --- Avec la vraie API (modèle à règles en secours, comme en CI) -------------------------------

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def test_scenarios_sur_la_vraie_api(monkeypatch):
    pytest.importorskip("api.main")
    from api import auth
    from api.main import app

    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    # app.state (Starlette) ne se prête pas à monkeypatch : on sauvegarde et on remet à la main
    avant = getattr(app.state, "cartes", None)
    app.state.cartes = importlib.import_module("api.cartes").EtatCartesMemoire()
    try:
        _rejouer_deux_scenarios(app, jeton_testeur(auth))
    finally:
        app.state.cartes = avant


def jeton_testeur(auth):
    maintenant = int(datetime.now(UTC).timestamp())
    return jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": "t", "preferred_username": "testeur",
                       "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": ["testeur"]},
                       "tenant_id": "banque-demo"}, KEY, algorithm="RS256")


def _rejouer_deux_scenarios(app, jeton):
    from fastapi.testclient import TestClient

    from app.client import ApiClient

    client = ApiClient("http://testserver", jeton=lambda: jeton, http=TestClient(app))
    for nom in ("normal", "nuit_en_ligne"):
        etapes = [(p, client.score(p["tx"])) for p in construire(nom)]
        etapes = [(p, r) for p, r in etapes if p["role"] == "etape"]
        assert len(etapes) == len(SCENARIOS[nom]["etapes"])
        assert all(r["decision"] in {"accepter", "3ds", "refuser"} for _, r in etapes)
    assert etapes[-1][1]["decision"] != "accepter"  # 949 $ en ligne à 2 h : alerte
