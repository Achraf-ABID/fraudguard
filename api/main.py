"""API FraudGuard : /health, /score (M2-04), endpoints clients, indicateurs, import (M2-08), /metrics (M2-14).

Lancer en local (depuis la racine du dépôt) :
    uvicorn api.main:app --reload --port 8000
Documentation interactive : http://localhost:8000/docs

Stockage : en mémoire par défaut (tests, démo). Au démarrage du serveur,
PostgreSQL est branché si POSTGRES_HOST est défini, MongoDB si MONGO_URL l'est,
Redis (état des cartes, docs/redis_keys.md) si REDIS_URL l'est.
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from api import erreurs, metriques
from api.auth import User, require_role
from api.cartes import EtatCartesMemoire, EtatIndisponible
from api.decision import decider, seuils_par_defaut
from api.depots import AlertesMemoire, AuditMemoire, ClientsMemoire, DecisionsMemoire
from api.graphe import GrapheMemoire
from api.modele_service import charger_modele
from api.regles import ModeleRegles
from api.routes_clients import router as router_clients
from api.routes_operations import router as router_operations
from api.routes_rgpd import router as router_rgpd
from api.schemas import ScoreResponse, Transaction

log = logging.getLogger("fraudguard.api")


def brancher_stockage(app: FastAPI) -> None:
    """Remplace les dépôts en mémoire par PostgreSQL / MongoDB quand ils sont configurés."""
    if os.getenv("POSTGRES_HOST"):
        from api.depots_pg import Postgres

        app.state.clients = app.state.audit = Postgres()
    if os.getenv("REDIS_URL"):
        from api.redis_etat import EtatCartesRedis

        app.state.cartes = EtatCartesRedis.depuis_url()
    if os.getenv("NEO4J_AUTH"):
        from api.graphe import GrapheNeo4j

        app.state.graphe = GrapheNeo4j.depuis_env()
    if os.getenv("MONGO_URL"):
        from api.depots_mongo import Mongo

        mongo = Mongo()
        mongo.creer_index()
        app.state.decisions = app.state.alertes = mongo


def brancher_modele(app: FastAPI) -> None:
    """Modèle de M5 depuis MLflow ou un fichier, règles en secours (api/modele_service.py, M2-07)."""
    app.state.modele, app.state.modele_etat = charger_modele()
    app.state.seuils = seuils_par_defaut(app.state.modele)  # réglage de M5-05 publié avec le modèle
    metriques.modele_servi(app.state.modele.version, app.state.modele_etat)


@asynccontextmanager
async def cycle_de_vie(app: FastAPI):
    brancher_stockage(app)
    brancher_modele(app)
    yield


app = FastAPI(
    title="API FraudGuard",
    version="0.3.0",
    description="Contrat complet : docs/api.md. Modèle : LightGBM de M5 servi depuis MLflow, règles en secours.",
    lifespan=cycle_de_vie,
)
erreurs.installer(app)
metriques.installer(app)  # GET /metrics, latence et débit pour Grafana (M2-14)
app.include_router(router_clients)
app.include_router(router_operations)
app.include_router(router_rgpd)

# Dépendances remplaçables (M2-05 : Redis, M2-07 : modèle MLflow), branchées au démarrage
app.state.cartes = EtatCartesMemoire()
app.state.modele = ModeleRegles()
app.state.modele_etat = {"source": "regles", "secours": False, "erreur": None}
app.state.seuils = seuils_par_defaut()
metriques.modele_servi(app.state.modele.version, app.state.modele_etat)
app.state.clients = ClientsMemoire()
app.state.audit = AuditMemoire()
app.state.decisions = DecisionsMemoire()
app.state.alertes = AlertesMemoire()
app.state.graphe = GrapheMemoire()

Testeur = Annotated[User, Depends(require_role("testeur"))]


def journaliser(decision: dict, tx: Transaction, tenant_id: str) -> None:
    """Ajoute la décision au journal (historique client, chiffres du jour). Ne bloque jamais /score."""
    try:
        app.state.decisions.enregistrer({
            **decision, "tenant_id": tenant_id, "card_id": tx.card_id, "event_time": tx.event_time,
            "amount": tx.amount, "category": tx.category, "merchant": tx.merchant,
            "decide_le": int(time.time() * 1000),
        })
    except Exception:  # le journal ne doit jamais faire échouer la décision
        log.exception("Journal des décisions indisponible")


@app.get("/health", tags=["supervision"])
def health() -> dict:
    cartes = app.state.cartes
    redis = ("ok" if cartes.ping() else "indisponible") if hasattr(cartes, "ping") else "memoire"
    etat = getattr(app.state, "modele_etat", {"source": "regles", "secours": False})
    degrade = redis == "indisponible" or etat["secours"]
    return {"statut": "degrade" if degrade else "ok",
            "dependances": {"modele": app.state.modele.version, "modele_source": etat["source"],
                            "modele_secours": etat["secours"], "redis": redis}}


@app.post("/score", response_model=ScoreResponse, tags=["décision"])
def score(tx: Transaction, user: Testeur) -> dict:
    """Décide pour une transaction. Le tenant_id du jeton remplace celui du corps."""
    try:
        decision = decider(tx, user.tenant_id, app.state.cartes, app.state.modele, app.state.seuils)
    except EtatIndisponible as exc:  # sans Redis, impossible de savoir si la carte est bloquée
        log.error("%s", exc)
        raise HTTPException(503, "État des cartes indisponible : réessayez") from exc
    except ValueError as exc:  # card_id impossible à ranger dans Redis (ex. contient « : »)
        raise HTTPException(422, str(exc)) from exc
    metriques.decision_rendue("api", decision)
    journaliser(decision, tx, user.tenant_id)
    return decision
