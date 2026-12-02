"""API FraudGuard (M2-04) — squelette : /health et /score.

Lancer en local (depuis la racine du dépôt) :
    uvicorn api.main:app --reload --port 8000
Documentation interactive : http://localhost:8000/docs
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI

from api import erreurs
from api.auth import User, require_role
from api.cartes import EtatCartesMemoire
from api.decision import decider, seuils_par_defaut
from api.regles import ModeleRegles
from api.schemas import ScoreResponse, Transaction

app = FastAPI(
    title="API FraudGuard",
    version="0.1.0",
    description="Contrat complet : docs/api.md. Version M2-04 : /health et /score (modèle provisoire à base de règles).",
)
erreurs.installer(app)

# Dépendances remplaçables (M2-05 : Redis, M5-03 : modèle MLflow)
app.state.cartes = EtatCartesMemoire()
app.state.modele = ModeleRegles()
app.state.seuils = seuils_par_defaut()

Testeur = Annotated[User, Depends(require_role("testeur"))]


@app.get("/health", tags=["supervision"])
def health() -> dict:
    return {"statut": "ok", "dependances": {"modele": app.state.modele.version, "etat_cartes": "memoire"}}


@app.post("/score", response_model=ScoreResponse, tags=["décision"])
def score(tx: Transaction, user: Testeur) -> dict:
    """Décide pour une transaction. Le tenant_id du jeton remplace celui du corps."""
    return decider(tx, user.tenant_id, app.state.cartes, app.state.modele, app.state.seuils)
