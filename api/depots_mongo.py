"""Journal des décisions et lecture des alertes dans MongoDB.

- `decisions` : une ligne par transaction décidée (consommateur Kafka et POST /score),
  pour l'historique d'un client et les chiffres du jour. Écrite par l'API.
- `alerts` : écrite par le service des alertes de M4 (alerts/), lue ici seulement.
"""

from __future__ import annotations

import os

CHAMPS_JOURNAL = ("tenant_id", "transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                  "decision", "score", "model_version", "latence_ms", "decide_le")


class Mongo:
    """Implémente JournalDecisions et DepotAlertes (api/depots.py)."""

    def __init__(self, base=None) -> None:
        if base is None:
            from pymongo import MongoClient

            base = MongoClient(os.getenv("MONGO_URL", "mongodb://localhost:27017"))[os.getenv("MONGO_DB", "fraudguard")]
        self.decisions = base["decisions"]
        self.alerts = base["alerts"]

    def creer_index(self) -> None:
        self.decisions.create_index([("tenant_id", 1), ("transaction_id", 1)], unique=True, name="une_par_tx")
        self.decisions.create_index([("tenant_id", 1), ("card_id", 1), ("event_time", -1)], name="par_carte")
        self.decisions.create_index([("tenant_id", 1), ("decide_le", 1)], name="par_jour")

    # JournalDecisions
    def enregistrer(self, decision: dict) -> None:
        doc = {k: decision.get(k) for k in CHAMPS_JOURNAL}
        cle = {"tenant_id": doc["tenant_id"], "transaction_id": doc["transaction_id"]}
        self.decisions.update_one(cle, {"$setOnInsert": doc}, upsert=True)  # rejeu Kafka : pas de doublon

    def par_cartes(self, tenant_id, card_ids, depuis_ms=None, jusqua_ms=None) -> list[dict]:
        filtre: dict = {"tenant_id": tenant_id, "card_id": {"$in": list(card_ids)}}
        if depuis_ms is not None or jusqua_ms is not None:
            filtre["event_time"] = {k: v for k, v in (("$gte", depuis_ms), ("$lt", jusqua_ms)) if v is not None}
        return list(self.decisions.find(filtre, {"_id": 0}).sort("event_time", -1).limit(5000))

    def du_jour(self, tenant_id, debut_ms, fin_ms) -> list[dict]:
        return list(self.decisions.find({"tenant_id": tenant_id, "decide_le": {"$gte": debut_ms, "$lt": fin_ms}},
                                        {"_id": 0, "decision": 1, "latence_ms": 1}))

    # DepotAlertes
    def ouvertes(self, tenant_id, card_ids=None) -> int:
        filtre: dict = {"tenant_id": tenant_id, "statut": "ouverte"}
        if card_ids is not None:
            filtre["card_id"] = {"$in": list(card_ids)}
        return self.alerts.count_documents(filtre)

    def par_transactions(self, tenant_id, transaction_ids) -> dict[str, str]:
        curseur = self.alerts.find({"tenant_id": tenant_id, "transaction_id": {"$in": list(transaction_ids)}},
                                   {"_id": 0, "transaction_id": 1, "alert_id": 1})
        return {a["transaction_id"]: a["alert_id"] for a in curseur}
