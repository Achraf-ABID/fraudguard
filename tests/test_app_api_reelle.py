"""M4-03 : le site parle à la vraie API (/score de M2-04), pas seulement au mode démo.

Le client du site (`app.client.ApiClient`) appelle l'application FastAPI réelle avec un
vrai jeton signé ; on vérifie que la réponse a exactement la forme que lisent les pages
Tester et Scénarios, et la même forme que le mode démo.

Ignoré tant que `api/main.py` (PR M2-04) n'est pas fusionné.
"""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

api_main = pytest.importorskip("api.main", reason="API /score (M2-04) pas encore fusionnée")

from fastapi.testclient import TestClient

from api import auth
from app.client import ApiClient, ApiError
from app.demo import DemoApi

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

# Champs lus par app/vues/tester.py et app/vues/scenarios.py
CHAMPS_LUS = {"transaction_id", "decision", "score", "seuils", "raisons", "model_version", "latence_ms"}


def jeton(roles=("testeur",)):
    maintenant = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": "u-1", "preferred_username": "testeur",
                       "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": list(roles)},
                       "tenant_id": "banque-demo"}, KEY, algorithm="RS256")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    return ApiClient("http://testserver", jeton=jeton, http=TestClient(api_main.app))


def paiement(**champs):
    """La transaction exactement comme la construit la page Tester."""
    return {"transaction_id": "t-1", "card_id": "carte-de-test", "event_time": 1764470000000, "amount": 42.5,
            "category": "grocery_pos", "merchant": "Rippin, Kub and Mann", "merch_lat": 48.62, "merch_long": 2.44,
            "distance_km": 12.0, "city_pop": 3495, "schema_version": 1, **champs}


def test_reponse_lue_par_la_page_tester(client):
    r = client.score(paiement())
    assert CHAMPS_LUS <= set(r)
    assert r["decision"] in {"accepter", "3ds", "refuser"}
    assert 0 <= r["score"] <= 1
    assert set(r["seuils"]) == {"seuil_3ds", "seuil_refus"}
    assert all(set(x) == {"feature", "impact", "libelle"} for x in r["raisons"])


def test_meme_forme_que_le_mode_demo(client):
    vraie = client.score(paiement())
    demo = DemoApi("testeur").score(paiement())
    assert set(vraie) == set(demo)
    assert len(vraie["raisons"]) == len(demo["raisons"]) == 3


def test_scenario_de_nuit_declenche_une_alerte(client):
    r = client.score(paiement(amount=949.0, category="shopping_net", distance_km=850.0))
    assert r["decision"] in {"3ds", "refuser"}


def test_corps_invalide_affiche_un_message(client):
    tx = paiement()
    del tx["amount"]
    with pytest.raises(ApiError) as e:
        client.score(tx)
    assert e.value.status == 422
    assert "amount" in e.value.message


def test_sans_role_refuse(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    admin = ApiClient("http://testserver", jeton=lambda: jeton(("admin",)), http=TestClient(api_main.app))
    with pytest.raises(ApiError) as e:
        admin.score(paiement())
    assert e.value.status == 403
