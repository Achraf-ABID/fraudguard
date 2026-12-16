"""Réglages du site, lus dans les variables d'environnement (fichier .env).

Rien de secret ici : le client Keycloak du site est public (PKCE).
"""

from __future__ import annotations

import os
from collections.abc import Callable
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
    superset_url: str = ""  # tableau de bord Superset (M4-11), vide = pas de lien
    grafana_url: str = ""  # supervision Grafana (M2-14, page M4-15), vide = pas de tableau intégré
    secours: bool = False  # version de secours en ligne (M4-16) : démo, pages 1 à 4
    inactivite_max_s: int = 15 * 60  # règle du site : déconnexion après 15 min sans action

    @property
    def issuer(self) -> str:
        return f"{self.keycloak_url}/realms/{self.realm}"

    def tableau_grafana(self, integre: bool = False) -> str:
        """Adresse du tableau « FraudGuard — supervision » (uid fixe `fraudguard`, deploy/grafana/).
        `integre` : mode kiosque (sans menus Grafana) pour l'afficher dans la page Supervision."""
        if not self.grafana_url:
            return ""
        return f"{self.grafana_url}/d/fraudguard/?orgId=1&refresh=10s" + ("&kiosk" if integre else "")


def charger(lire: Callable[[str], str | None] = os.getenv) -> Config:
    """`lire(nom)` donne la valeur d'un réglage : variable d'environnement par défaut,
    ou aussi les secrets Streamlit Cloud (voir app/session.py)."""

    def getenv(nom: str, defaut: str | None = None) -> str | None:
        valeur = lire(nom)
        return defaut if valeur is None else valeur

    return Config(
        keycloak_url=getenv("KEYCLOAK_URL", "http://localhost:8080").rstrip("/"),
        realm=getenv("KEYCLOAK_REALM", "fraudguard"),
        client_id=getenv("KEYCLOAK_APP_CLIENT", "fraudguard-app"),
        app_url=getenv("APP_URL", "http://localhost:8501").rstrip("/"),
        api_url=getenv("API_URL", "http://localhost:8000").rstrip("/"),
        # La version de secours tourne toujours en mode démo : pas d'API ni de Keycloak en ligne.
        demo=_oui(getenv("FRAUDGUARD_DEMO")) or _oui(getenv("FRAUDGUARD_SECOURS")),
        secours=_oui(getenv("FRAUDGUARD_SECOURS")),
        superset_url=(getenv("SUPERSET_URL") or "").rstrip("/"),
        grafana_url=(getenv("GRAFANA_URL") or "").rstrip("/"),
    )
