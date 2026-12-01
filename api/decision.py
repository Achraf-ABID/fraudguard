"""Cœur de /score : un seul calcul, utilisé par l'endpoint HTTP et par le consommateur Kafka.

Règles (docs/api.md § 3.1) :
- carte bloquée -> refuser, score 1.0, raison unique « carte_bloquee », sans appel au modèle ;
- sinon score du modèle, puis accepter (< seuil_3ds), 3ds (< seuil_refus) ou refuser ;
- exactement 3 raisons, la 3e étant « carte_sans_historique » si la carte est inconnue.
"""

from __future__ import annotations

import os
import time

from api.cartes import EtatCartes
from api.schemas import Transaction


def seuils_par_defaut() -> dict:
    return {
        "seuil_3ds": float(os.getenv("SEUIL_3DS", "0.50")),
        "seuil_refus": float(os.getenv("SEUIL_REFUS", "0.85")),
    }


def appliquer_seuils(score: float, seuils: dict) -> str:
    if score < seuils["seuil_3ds"]:
        return "accepter"
    if score < seuils["seuil_refus"]:
        return "3ds"
    return "refuser"


def decider(tx: Transaction, tenant_id: str, cartes: EtatCartes, modele, seuils: dict) -> dict:
    debut = time.perf_counter()
    profil = cartes.profil(tenant_id, tx.card_id)

    if profil and profil.get("statut") == "bloquee":
        score = 1.0
        raisons = [{"feature": "carte_bloquee", "impact": 1.0, "libelle": "Carte bloquée : paiement refusé"}]
    else:
        score, raisons = modele.evaluer(tx, profil)
        raisons = raisons[:3]
        if profil is None:
            raisons = raisons[:2] + [
                {"feature": "carte_sans_historique", "impact": 0.0, "libelle": "Carte inconnue : pas d'historique"}
            ]

    return {
        "transaction_id": tx.transaction_id,
        "decision": appliquer_seuils(score, seuils),
        "score": score,
        "seuils": dict(seuils),
        "raisons": raisons,
        "model_version": modele.version,
        "latence_ms": round((time.perf_counter() - debut) * 1000, 2),
    }
