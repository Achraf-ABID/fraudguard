"""Vérification des jetons Keycloak pour l'API FraudGuard (M2-06).

Chaque appel protégé passe par `require_role(...)`, qui :
1. exige un en-tête `Authorization: Bearer <jeton>` ;
2. vérifie la signature RS256 avec les clés publiques (JWKS) du realm ;
3. vérifie l'émetteur (`iss`), l'audience (`aud` = fraudguard-api) et l'expiration ;
4. exige un `tenant_id` (isolation par banque) ;
5. vérifie le rôle.

Tout jeton absent, mal formé, expiré, mal signé ou émis pour un autre service
est refusé avec 401 ; un rôle insuffisant est refusé avec 403.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

KEYCLOAK_URL = os.getenv("KEYCLOAK_URL", "http://localhost:8080").rstrip("/")
KEYCLOAK_REALM = os.getenv("KEYCLOAK_REALM", "fraudguard")
API_AUDIENCE = os.getenv("KEYCLOAK_AUDIENCE", "fraudguard-api")
ISSUER = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}"
JWKS_URL = f"{ISSUER}/protocol/openid-connect/certs"

# Rôles métier hiérarchiques : un rôle plus élevé hérite des droits inférieurs.
# `admin` est volontairement hors hiérarchie : il ne voit aucune donnée client.
ROLE_LEVELS = {"testeur": 1, "analyste": 2, "superviseur": 3}
ADMIN_ROLE = "admin"
KNOWN_ROLES = set(ROLE_LEVELS) | {ADMIN_ROLE}

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class User:
    """Utilisateur authentifié, tel que l'API le voit après vérification du jeton."""

    username: str
    roles: frozenset[str]
    tenant_id: str

    def level(self) -> int:
        return max((ROLE_LEVELS.get(r, 0) for r in self.roles), default=0)

    def has_role(self, minimum: str) -> bool:
        if minimum == ADMIN_ROLE:
            return ADMIN_ROLE in self.roles
        return self.level() >= ROLE_LEVELS[minimum]


@lru_cache(maxsize=1)
def _jwks_client() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(JWKS_URL, cache_keys=True, lifespan=300)


def _signing_key(token: str):
    return _jwks_client().get_signing_key_from_jwt(token).key


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def decode_token(token: str) -> User:
    """Vérifie un jeton et renvoie l'utilisateur, ou lève une erreur 401."""
    try:
        claims = jwt.decode(
            token,
            key=_signing_key(token),
            algorithms=["RS256"],
            audience=API_AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=10,
        )
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("Jeton expiré") from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Jeton invalide") from exc

    tenant_id = claims.get("tenant_id")
    if not tenant_id:
        raise _unauthorized("Jeton sans tenant_id")

    roles = frozenset(claims.get("realm_access", {}).get("roles", [])) & KNOWN_ROLES
    username = claims.get("preferred_username") or claims["sub"]
    return User(username=username, roles=roles, tenant_id=tenant_id)


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Jeton manquant")
    return decode_token(credentials.credentials)


def require_role(minimum: str):
    """Dépendance FastAPI : `Annotated[User, Depends(require_role("analyste"))]`."""
    if minimum not in KNOWN_ROLES:
        raise ValueError(f"Rôle inconnu : {minimum}")

    def _check(user: Annotated[User, Depends(current_user)]) -> User:
        if not user.has_role(minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Rôle {minimum} requis",
            )
        return user

    return _check


def require_role_ou_admin(minimum: str):
    """Comme `require_role`, mais accepte aussi `admin` (endpoints d'agrégats sans donnée client)."""
    verifier = require_role(minimum)

    def _check(user: Annotated[User, Depends(current_user)]) -> User:
        if ADMIN_ROLE in user.roles:
            return user
        return verifier(user)

    return _check
