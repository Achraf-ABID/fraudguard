"""Connexion au site avec Keycloak (M4-02).

Le site utilise le flux « code d'autorisation + PKCE » sur le client public
`fraudguard-app` (voir deploy/keycloak) :

1. on envoie la personne sur la page de connexion Keycloak, avec un `state`
   et un `code_challenge` (empreinte d'un secret aléatoire, le `code_verifier`) ;
2. Keycloak la renvoie sur le site avec `?code=…&state=…` ;
3. le site échange ce code contre les jetons, en prouvant qu'il connaît le
   `code_verifier`. Aucun mot de passe ne passe par le site.

Le site lit le rôle et la banque dans le jeton **pour l'affichage seulement** :
c'est l'API (api/auth.py) qui vérifie la signature et applique les droits.

Ce module n'importe pas Streamlit : il est testé en CI.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from app.config import Config

# Mêmes rôles que l'API (api/auth.py)
ROLE_LEVELS = {"testeur": 1, "analyste": 2, "superviseur": 3}
ADMIN_ROLE = "admin"
ROLES_CONNUS = set(ROLE_LEVELS) | {ADMIN_ROLE}

MARGE_RAFRAICHISSEMENT_S = 30  # on renouvelle le jeton 30 s avant son expiration


class ErreurConnexion(Exception):
    """La connexion a échoué : le message est affichable tel quel."""


# --- PKCE -------------------------------------------------------------------


def nouveau_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]


def challenge(verifier: str) -> str:
    empreinte = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(empreinte).rstrip(b"=").decode("ascii")


def url_connexion(cfg: Config, state: str, verifier: str) -> str:
    params = {
        "client_id": cfg.client_id,
        "response_type": "code",
        "scope": "openid",
        "redirect_uri": cfg.app_url + "/",
        "state": state,
        "code_challenge": challenge(verifier),
        "code_challenge_method": "S256",
    }
    return f"{cfg.issuer}/protocol/openid-connect/auth?{urlencode(params)}"


def fermer_session_keycloak(cfg: Config, session: Session, http: httpx.Client | None = None) -> None:
    """Termine aussi la session côté Keycloak (sinon la reconnexion se ferait sans mot de passe)."""
    if not session.refresh_token:
        return
    client = http or httpx.Client(timeout=5)
    try:
        client.post(f"{cfg.issuer}/protocol/openid-connect/logout",
                    data={"client_id": cfg.client_id, "refresh_token": session.refresh_token})
    except httpx.HTTPError:
        pass  # Keycloak injoignable : la session du site est quand même effacée
    finally:
        if http is None:
            client.close()


# --- Jetons -----------------------------------------------------------------


def lire_claims(jeton: str) -> dict:
    """Lit le contenu d'un JWT **sans** vérifier la signature (affichage uniquement)."""
    try:
        charge = jeton.split(".")[1]
        charge += "=" * (-len(charge) % 4)
        return json.loads(base64.urlsafe_b64decode(charge))
    except (IndexError, ValueError) as exc:
        raise ErreurConnexion("Jeton reçu illisible.") from exc


@dataclass
class Session:
    """Ce que le site garde en mémoire pour une personne connectée."""

    utilisateur: str
    roles: frozenset[str]
    tenant_id: str
    access_token: str
    expire_le: float
    refresh_token: str | None = None
    id_token: str | None = None
    derniere_action: float = 0.0

    @property
    def role(self) -> str:
        """Rôle principal, pour l'affichage et le choix des pages."""
        if ADMIN_ROLE in self.roles and not (self.roles & set(ROLE_LEVELS)):
            return ADMIN_ROLE
        metier = [r for r in self.roles if r in ROLE_LEVELS]
        return max(metier, key=ROLE_LEVELS.get) if metier else "aucun"

    def a_le_role(self, minimum: str) -> bool:
        if minimum == ADMIN_ROLE:
            return ADMIN_ROLE in self.roles
        niveau = max((ROLE_LEVELS.get(r, 0) for r in self.roles), default=0)
        return niveau >= ROLE_LEVELS[minimum]

    def inactive(self, maintenant: float, max_s: int) -> bool:
        return maintenant - self.derniere_action > max_s

    def doit_rafraichir(self, maintenant: float) -> bool:
        return maintenant >= self.expire_le - MARGE_RAFRAICHISSEMENT_S


def session_depuis_jetons(reponse: dict, maintenant: float | None = None) -> Session:
    """Construit la session à partir de la réponse JSON du endpoint token de Keycloak."""
    maintenant = time.time() if maintenant is None else maintenant
    access = reponse.get("access_token")
    if not access:
        raise ErreurConnexion("Keycloak n'a pas renvoyé de jeton.")
    claims = lire_claims(access)
    tenant = claims.get("tenant_id")
    if not tenant:
        raise ErreurConnexion("Votre compte n'est rattaché à aucune banque (tenant_id manquant).")
    roles = frozenset(claims.get("realm_access", {}).get("roles", [])) & ROLES_CONNUS
    if not roles:
        raise ErreurConnexion("Votre compte n'a aucun rôle FraudGuard.")
    return Session(
        utilisateur=claims.get("preferred_username") or claims.get("sub", "?"),
        roles=roles,
        tenant_id=tenant,
        access_token=access,
        expire_le=maintenant + int(reponse.get("expires_in", 300)),
        refresh_token=reponse.get("refresh_token"),
        id_token=reponse.get("id_token"),
        derniere_action=maintenant,
    )


def _appel_token(cfg: Config, donnees: dict, http: httpx.Client | None = None) -> dict:
    url = f"{cfg.issuer}/protocol/openid-connect/token"
    client = http or httpx.Client(timeout=10)
    try:
        r = client.post(url, data=donnees)
    except httpx.HTTPError as exc:
        raise ErreurConnexion("Keycloak ne répond pas. Est-il lancé ?") from exc
    finally:
        if http is None:
            client.close()
    if r.status_code != 200:
        raise ErreurConnexion("Connexion refusée par Keycloak. Recommencez.")
    return r.json()


def echanger_code(cfg: Config, code: str, verifier: str, http: httpx.Client | None = None) -> Session:
    reponse = _appel_token(cfg, {
        "grant_type": "authorization_code",
        "client_id": cfg.client_id,
        "code": code,
        "redirect_uri": cfg.app_url + "/",
        "code_verifier": verifier,
    }, http)
    return session_depuis_jetons(reponse)


def rafraichir(cfg: Config, session: Session, http: httpx.Client | None = None) -> Session:
    """Renouvelle le jeton (valable 5 min) sans redemander le mot de passe."""
    if not session.refresh_token:
        raise ErreurConnexion("Session expirée, reconnectez-vous.")
    reponse = _appel_token(cfg, {
        "grant_type": "refresh_token",
        "client_id": cfg.client_id,
        "refresh_token": session.refresh_token,
    }, http)
    nouvelle = session_depuis_jetons(reponse)
    nouvelle.derniere_action = session.derniere_action
    return nouvelle
