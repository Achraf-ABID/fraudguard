"""Journal d'audit de l'API (M2-10, docs/api.md § 1.6).

Règle : **toute consultation de données client crée une ligne**, avant que la réponse parte.
Si la ligne ne peut pas être écrite, la consultation est refusée (503) : pas de lecture sans trace.

Une ligne : banque, utilisateur, rôle, action, objet, identifiant de l'objet, client, motif, IP, date.
Elle ne contient jamais de donnée personnelle (ni nom, ni texte de recherche) : seulement des identifiants.
"""

from __future__ import annotations

import ipaddress
import logging
import os

from fastapi import HTTPException, Request

from api import masquage
from api.auth import User

log = logging.getLogger("fraudguard.api")

# action -> objet concerné par défaut (docs/api.md § 1.6)
ACTIONS = {
    "recherche_client": "recherche",
    "lecture_fiche": "client",  # ou "transactions" pour l'historique (comme le mode démo du site)
    "lecture_carte": "carte",
    "lecture_reseau": "reseau",
    "lecture_audit": "audit",
    "import_fichier": "fichier",
    # endpoints à venir (M2-11, M2-12) : même fonction
    "blocage_carte": "carte",
    "traitement_alerte": "alerte",
    "modification_seuils": "seuils",
    "export_rgpd": "client",
    "effacement_rgpd": "client",
}


def adresse_ip(request: Request) -> str | None:
    """IP de l'appelant. `X-Forwarded-For` n'est lu que derrière un proxy de confiance (M2-13, Kubernetes)."""
    brute = None
    if os.getenv("FRAUDGUARD_PROXY_CONFIANCE") == "1":
        brute = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or None
    if brute is None and request.client:
        brute = request.client.host
    try:
        return str(ipaddress.ip_address(brute)) if brute else None
    except ValueError:  # ex. « testclient » : on n'écrit pas une IP inventée
        return None


def tracer(request: Request, user: User, action: str, *, objet: str | None = None,
           objet_id: str | int | None = None, client_id: int | None = None, motif: str | None = None) -> None:
    """Écrit la ligne d'audit ; lève 503 si c'est impossible (la donnée ne doit pas sortir sans trace)."""
    if action not in ACTIONS:
        raise ValueError(f"action d'audit inconnue : {action}")
    try:
        request.app.state.audit.tracer(
            user.tenant_id, user.username, masquage.role_principal(user), action,
            client_id=client_id, motif=motif, objet=objet or ACTIONS[action],
            objet_id=None if objet_id is None else str(objet_id)[:120], ip=adresse_ip(request),
        )
    except Exception as exc:
        log.exception("Journal d'audit indisponible (%s) : consultation refusée", type(exc).__name__)
        raise HTTPException(503, "Journal d'audit indisponible : consultation refusée, réessayez") from exc
