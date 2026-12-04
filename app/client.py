"""Appels du site vers l'API FraudGuard (contrat : docs/api.md).

Une méthode par endpoint, avec les mêmes noms de champs que le contrat.
Le site n'applique **aucun** masquage ni contrôle de droits : l'API s'en charge
et le site affiche ce qu'elle renvoie.

Ce module n'importe pas Streamlit : il est testé en CI.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

# Messages affichés quand l'API ne donne pas de message précis
MESSAGES_PAR_CODE = {
    400: "Requête incomplète.",
    401: "Votre session a expiré. Reconnectez-vous.",
    403: "Votre rôle ne permet pas cette action.",
    404: "Introuvable.",
    409: "Action déjà faite par quelqu'un d'autre.",
    413: "Fichier trop gros (20 Mo maximum).",
    422: "Données envoyées non conformes.",
    429: "Trop de demandes. Patientez un instant.",
    503: "Service momentanément indisponible (modèle, base ou cache).",
}


class ApiError(Exception):
    """Erreur renvoyée par l'API, au format commun `{"error": {code, message, request_id}}`."""

    def __init__(self, status: int, code: str, message: str, request_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id

    @classmethod
    def depuis_reponse(cls, r: httpx.Response) -> ApiError:
        code, message, request_id = f"http_{r.status_code}", None, None
        try:
            erreur = r.json().get("error") or {}
            code = erreur.get("code", code)
            message = erreur.get("message")
            request_id = erreur.get("request_id")
        except (ValueError, AttributeError):
            pass
        if r.status_code == 429 and r.headers.get("Retry-After"):
            message = f"Trop de demandes. Réessayez dans {r.headers['Retry-After']} s."
        return cls(r.status_code, code, message or MESSAGES_PAR_CODE.get(r.status_code, "Erreur inattendue."), request_id)


def _sans_vides(params: dict) -> dict:
    return {k: v for k, v in params.items() if v not in (None, "")}


class ApiClient:
    """Client de l'API. `jeton` est une fonction pour toujours envoyer un jeton à jour."""

    def __init__(self, base_url: str, jeton: Callable[[], str], http: httpx.Client | None = None):
        self._jeton = jeton
        self._http = http or httpx.Client(base_url=base_url, timeout=30)

    def _appel(self, methode: str, chemin: str, **kwargs) -> Any:
        try:
            r = self._http.request(
                methode, chemin, headers={"Authorization": f"Bearer {self._jeton()}"}, **kwargs
            )
        except httpx.HTTPError as exc:
            raise ApiError(503, "api_injoignable", "L'API ne répond pas. Est-elle lancée ?") from exc
        if r.status_code >= 400:
            raise ApiError.depuis_reponse(r)
        if r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return r.content

    # 1
    def score(self, transaction: dict) -> dict:
        return self._appel("POST", "/score", json=transaction)

    # 2
    def stats_today(self) -> dict:
        return self._appel("GET", "/stats/today")

    # 3, 4, 5
    def chercher_clients(self, q: str, cursor: str | None = None) -> dict:
        return self._appel("GET", "/clients", params=_sans_vides({"q": q, "cursor": cursor}))

    def fiche_client(self, client_id: int, motif: str | None = None) -> dict:
        return self._appel("GET", f"/clients/{client_id}", params=_sans_vides({"motif": motif}))

    def transactions_client(self, client_id: int, motif: str | None = None, cursor: str | None = None) -> dict:
        return self._appel(
            "GET", f"/clients/{client_id}/transactions", params=_sans_vides({"motif": motif, "cursor": cursor})
        )

    # 6, 7
    def profil_carte(self, card_id: str) -> dict:
        return self._appel("GET", f"/cards/{card_id}/profile")

    def bloquer_carte(self, card_id: str, motif: str, commentaire: str = "") -> dict:
        return self._appel("POST", f"/cards/{card_id}/block", json={"motif": motif, "commentaire": commentaire})

    # 8, 9, 10
    def alertes(self, statut: str = "ouverte", card_id: str | None = None, cursor: str | None = None) -> dict:
        return self._appel("GET", "/alerts", params=_sans_vides({"statut": statut, "card_id": card_id, "cursor": cursor}))

    def alerte(self, alert_id: str) -> dict:
        return self._appel("GET", f"/alerts/{alert_id}")

    def traiter_alerte(self, alert_id: str, statut: str, commentaire: str = "") -> dict:
        return self._appel("PATCH", f"/alerts/{alert_id}", json={"statut": statut, "commentaire": commentaire})

    # 11
    def importer(self, nom_fichier: str, contenu: bytes) -> dict:
        return self._appel("POST", "/upload", files={"fichier": (nom_fichier, contenu, "text/csv")})

    # 12
    def reseau(self, noeud_id: str, type_noeud: str = "client", profondeur: int = 1) -> dict:
        # Un nom de commerçant peut contenir espaces, virgules ou « / » : encodé dans le chemin
        return self._appel("GET", f"/graph/{quote(str(noeud_id), safe='')}",
                           params={"type": type_noeud, "profondeur": profondeur})

    # 13
    def audit(self, **filtres) -> dict:
        return self._appel("GET", "/audit", params=_sans_vides(filtres))

    # 14, 15
    def rgpd_export(self, client_id: int) -> bytes:
        contenu = self._appel("POST", f"/rgpd/{client_id}/export")
        return contenu if isinstance(contenu, bytes) else _json_bytes(contenu)

    def rgpd_effacer(self, client_id: int, motif: str) -> dict:
        return self._appel("POST", f"/rgpd/{client_id}/erase", json={"motif": motif})

    # 16, 17
    def seuils(self) -> dict:
        return self._appel("GET", "/config/thresholds")

    def regler_seuils(self, seuil_3ds: float, seuil_refus: float, simuler: bool = False) -> dict:
        params = {"simuler": "true"} if simuler else None
        return self._appel(
            "PUT", "/config/thresholds", params=params, json={"seuil_3ds": seuil_3ds, "seuil_refus": seuil_refus}
        )


def _json_bytes(doc: Any) -> bytes:
    return json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")
