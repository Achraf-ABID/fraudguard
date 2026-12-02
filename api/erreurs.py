"""Format d'erreur unique (docs/api.md § 1.7) :

    {"error": {"code": "...", "message": "...", "request_id": "..."}}
"""

from __future__ import annotations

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
    503: "service_indisponible",
}


def _reponse(status: int, message: str, headers: dict | None = None) -> JSONResponse:
    corps = {"error": {"code": CODES.get(status, "erreur"), "message": message, "request_id": uuid.uuid4().hex}}
    return JSONResponse(status_code=status, content=corps, headers=headers)


def installer(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        return _reponse(exc.status_code, str(exc.detail), getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        champs = ", ".join(".".join(str(x) for x in e["loc"][1:]) for e in exc.errors())
        return _reponse(422, f"Champs invalides ou manquants : {champs}")
