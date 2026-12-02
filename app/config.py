"""Réglages du site, lus dans les variables d'environnement (fichier .env).

Rien de secret ici : le client Keycloak du site est public (PKCE).
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _oui(valeur: str | None) -> bool:
    return (valeur or "").strip().lower() in {"1", "true", "oui", "yes"}


@dataclass(frozen=True)
class Config:
    keycloak_url: str
    realm: str
    client_id: str
    app_url: str
    api_url: str
    demo: bool
    secours: bool = False  # version de secours en ligne (M4-16) : démo, pages 1 à 4
    inactivite_max_s: int = 15 * 60  # règle du site : déconnexion après 15 min sans action

    @property
    def issuer(self) -> str:
        return f"{self.keycloak_url}/realms/{self.realm}"


def charger() -> Config:
    return Config(
        keycloak_url=os.getenv("KEYCLOAK_URL", "http://localhost:8080").rstrip("/"),
        realm=os.getenv("KEYCLOAK_REALM", "fraudguard"),
        client_id=os.getenv("KEYCLOAK_APP_CLIENT", "fraudguard-app"),
        app_url=os.getenv("APP_URL", "http://localhost:8501").rstrip("/"),
        api_url=os.getenv("API_URL", "http://localhost:8000").rstrip("/"),
        # La version de secours tourne toujours en mode démo : pas d'API ni de Keycloak en ligne.
        demo=_oui(os.getenv("FRAUDGUARD_DEMO")) or _oui(os.getenv("FRAUDGUARD_SECOURS")),
        secours=_oui(os.getenv("FRAUDGUARD_SECOURS")),
    )
