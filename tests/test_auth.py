"""Tests M2-06 : l'API refuse tout jeton invalide et applique les rôles."""

import time
from typing import Annotated

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from api import auth

Testeur = Annotated[auth.User, Depends(auth.require_role("testeur"))]
Analyste = Annotated[auth.User, Depends(auth.require_role("analyste"))]
Superviseur = Annotated[auth.User, Depends(auth.require_role("superviseur"))]

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def fake_jwks(monkeypatch):
    """Remplace l'appel réseau au JWKS de Keycloak par la clé de test."""
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())


def make_token(key=KEY, roles=("analyste",), tenant="banque-demo", **overrides):
    now = int(time.time())
    claims = {
        "iss": auth.ISSUER,
        "aud": [auth.API_AUDIENCE, "account"],
        "sub": "user-123",
        "preferred_username": "analyste",
        "iat": now,
        "exp": now + 300,
        "realm_access": {"roles": list(roles) + ["offline_access"]},
        "tenant_id": tenant,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


app = FastAPI()


@app.get("/stats/today")
def stats(user: Testeur):
    return {"user": user.username, "tenant": user.tenant_id}


@app.post("/cards/{card_id}/block")
def block(card_id: str, user: Analyste):
    return {"blocked": card_id}


@app.get("/audit")
def audit(user: Superviseur):
    return []


client = TestClient(app)


def get(path, token=None, method="get"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return getattr(client, method)(path, headers=headers)


def test_jeton_valide_accepte():
    r = get("/stats/today", make_token())
    assert r.status_code == 200
    assert r.json() == {"user": "analyste", "tenant": "banque-demo"}


@pytest.mark.parametrize(
    "token",
    [
        None,
        "pas-un-jwt",
        make_token(key=OTHER_KEY),
        make_token(exp=int(time.time()) - 60),
        make_token(iss="http://pirate/realms/fraudguard"),
        make_token(aud="autre-service"),
        make_token(tenant=None),
    ],
    ids=["absent", "mal-forme", "mauvaise-signature", "expire", "mauvais-emetteur", "mauvaise-audience", "sans-tenant"],
)
def test_jeton_invalide_refuse(token):
    assert get("/stats/today", token).status_code == 401


def test_role_insuffisant_refuse():
    assert get("/audit", make_token(roles=("analyste",))).status_code == 403


def test_hierarchie_des_roles():
    assert get("/cards/c1/block", make_token(roles=("superviseur",)), "post").status_code == 200
    assert get("/cards/c1/block", make_token(roles=("testeur",)), "post").status_code == 403


def test_admin_sans_acces_donnees_metier():
    assert get("/stats/today", make_token(roles=("admin",))).status_code == 403
