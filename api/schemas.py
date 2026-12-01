"""Formats d'entrée et de sortie de l'API (docs/api.md § 3.1).

`Transaction` reprend les champs du contrat Avro contracts/transaction.avsc.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Decision = Literal["accepter", "3ds", "refuser"]


class Transaction(BaseModel):
    """Un paiement, tel que décrit par contracts/transaction.avsc."""

    model_config = ConfigDict(extra="ignore")

    transaction_id: str = Field(min_length=1)
    card_id: str = Field(min_length=1)
    tenant_id: str | None = None  # ignoré en HTTP : c'est celui du jeton qui compte
    event_time: int = Field(ge=0, description="millisecondes depuis 1970 (UTC)")
    amount: float = Field(ge=0)
    category: str
    merchant: str
    merch_lat: float
    merch_long: float
    distance_km: float = Field(ge=0)
    city_pop: int = Field(ge=0)
    schema_version: int = 1


class Raison(BaseModel):
    feature: str
    impact: float
    libelle: str


class Seuils(BaseModel):
    seuil_3ds: float
    seuil_refus: float


class ScoreResponse(BaseModel):
    transaction_id: str
    decision: Decision
    score: float
    seuils: Seuils
    raisons: list[Raison]
    model_version: str
    latence_ms: float
