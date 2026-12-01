"""Tests M4-02 : connexion du site avec Keycloak (PKCE, jetons, rôles, inactivité)."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import auth
from app.config import Config

CFG = Config(keycloak_url="http://kc:8080", realm="fraudguard", client_id="fraudguard-app",
             app_url="http://localhost:8501", api_url="http://api:8000", demo=False)


def faux_jwt(**claims) -> str:
    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{b64({'alg': 'RS256'})}.{b64(claims)}.signature"


def reponse_token(roles=("analyste",), tenant="banque-demo", **extra):
    claims = {"preferred_username": "analyste", "sub": "u-1", "realm_access": {"roles": [*roles, "offline_access"]}}
    if tenant:
        claims["tenant_id"] = tenant
    return {"access_token": faux_jwt(**claims), "expires_in": 300, "refresh_token": "r-1", "id_token": "i-1", **extra}


def test_challenge_pkce_s256():
    verifier = auth.nouveau_verifier()
    assert 43 <= len(verifier) <= 128
    attendu = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert auth.challenge(verifier) == attendu


def test_url_connexion():
    url = urlparse(auth.url_connexion(CFG, "etat-1", "v" * 50))
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.path == "/realms/fraudguard/protocol/openid-connect/auth"
    assert params["client_id"] == "fraudguard-app"
    assert params["redirect_uri"] == "http://localhost:8501/"
    assert params["code_challenge_method"] == "S256"
    assert params["state"] == "etat-1"
    assert "code_verifier" not in params  # le secret ne quitte jamais le serveur du site


def test_session_depuis_jetons():
    s = auth.session_depuis_jetons(reponse_token(), maintenant=1000.0)
    assert s.utilisateur == "analyste"
    assert s.roles == {"analyste"}  # offline_access ignoré
    assert s.tenant_id == "banque-demo"
    assert s.expire_le == 1300.0
    assert s.role == "analyste"


def test_refuse_jeton_sans_tenant():
    with pytest.raises(auth.ErreurConnexion, match="banque"):
        auth.session_depuis_jetons(reponse_token(tenant=None))


def test_refuse_jeton_sans_role():
    with pytest.raises(auth.ErreurConnexion, match="rôle"):
        auth.session_depuis_jetons(reponse_token(roles=()))


@pytest.mark.parametrize(("roles", "minimum", "attendu"), [
    ({"testeur"}, "testeur", True),
    ({"testeur"}, "analyste", False),
    ({"superviseur"}, "analyste", True),
    ({"admin"}, "testeur", False),   # admin hors hiérarchie : aucune donnée client
    ({"admin"}, "admin", True),
    ({"superviseur"}, "admin", False),
])
def test_hierarchie_des_roles(roles, minimum, attendu):
    s = auth.session_depuis_jetons(reponse_token(roles=tuple(roles)))
    assert s.a_le_role(minimum) is attendu


def test_role_principal():
    assert auth.session_depuis_jetons(reponse_token(roles=("testeur", "superviseur"))).role == "superviseur"
    assert auth.session_depuis_jetons(reponse_token(roles=("admin",))).role == "admin"


def test_inactivite_15_minutes():
    s = auth.session_depuis_jetons(reponse_token(), maintenant=0.0)
    assert not s.inactive(14 * 60, 15 * 60)
    assert s.inactive(15 * 60 + 1, 15 * 60)


def test_rafraichir_avant_expiration():
    s = auth.session_depuis_jetons(reponse_token(), maintenant=0.0)
    assert not s.doit_rafraichir(200)
    assert s.doit_rafraichir(275)


def _http(gestionnaire):
    return httpx.Client(transport=httpx.MockTransport(gestionnaire))


def test_echanger_code_envoie_le_verifier():
    recu = {}

    def keycloak(request):
        recu.update(parse_qs(request.content.decode()))
        recu["url"] = str(request.url)
        return httpx.Response(200, json=reponse_token())

    s = auth.echanger_code(CFG, "code-1", "mon-verifier", http=_http(keycloak))
    assert s.utilisateur == "analyste"
    assert recu["url"] == "http://kc:8080/realms/fraudguard/protocol/openid-connect/token"
    assert recu["grant_type"] == ["authorization_code"]
    assert recu["code_verifier"] == ["mon-verifier"]


def test_echanger_code_refuse():
    with pytest.raises(auth.ErreurConnexion):
        auth.echanger_code(CFG, "mauvais", "v", http=_http(lambda r: httpx.Response(400, json={"error": "invalid_grant"})))


def test_rafraichir_garde_la_derniere_action():
    s = auth.session_depuis_jetons(reponse_token(), maintenant=0.0)
    s.derniere_action = 123.0
    nouvelle = auth.rafraichir(CFG, s, http=_http(lambda r: httpx.Response(200, json=reponse_token())))
    assert nouvelle.derniere_action == 123.0


def test_keycloak_injoignable():
    def panne(request):
        raise httpx.ConnectError("refusé")

    with pytest.raises(auth.ErreurConnexion, match="Keycloak"):
        auth.echanger_code(CFG, "c", "v", http=_http(panne))
