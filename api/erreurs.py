"""Format d'erreur unique (docs/api.md § 1.7) :

    {"error": {"code": "...", "message": "...", "request_id": "..."}}
"""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

CODES = {
    400: "requete_invalide",
    401: "non_authentifie",
    403: "acces_interdit",
    404: "introuvable",
    409: "conflit",
    413: "fichier_trop_gros",
    422: "donnees_invalides",
    429: "trop_de_requetes",
    500: "erreur_interne",
    503: "service_indisponible",
}


log = logging.getLogger("fraudguard.api")

# Réponses qui peuvent contenir des données client : jamais gardées en cache (navigateur, proxy).
CHEMINS_SENSIBLES = ("/clients", "/cards", "/upload", "/rgpd", "/graph", "/audit")


def _reponse(status: int, message: str, headers: dict | None = None) -> JSONResponse:
    corps = {"error": {"code": CODES.get(status, "erreur"), "message": message, "request_id": uuid.uuid4().hex}}
    return JSONResponse(status_code=status, content=corps, headers=headers)


def installer(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        return _reponse(exc.status_code, str(exc.detail), getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        champs = ", ".join(".".join(str(x) for x in e["loc"][1:]) or str(e["loc"][0]) for e in exc.errors())
        return _reponse(422, f"Champs invalides ou manquants : {champs}")  # jamais les valeurs reçues

    @app.exception_handler(PermissionError)  # masquage.AccesRefuse : fermé par défaut
    async def _interdit(_: Request, exc: PermissionError):
        return _reponse(403, "Accès refusé")

    @app.exception_handler(Exception)
    async def _inattendue(request: Request, exc: Exception):
        # Ni trace ni valeur dans la réponse ; dans le journal, le type d'erreur et le chemin seulement.
        log.error("Erreur inattendue %s sur %s %s", type(exc).__name__, request.method, request.url.path)
        return _reponse(500, "Erreur interne : réessayez ou contactez l'équipe")

    @app.middleware("http")
    async def _sans_cache(request: Request, call_next):
        reponse = await call_next(request)
        if request.url.path.startswith(CHEMINS_SENSIBLES):
            reponse.headers["Cache-Control"] = "no-store"
            reponse.headers["Pragma"] = "no-cache"
        return reponse
