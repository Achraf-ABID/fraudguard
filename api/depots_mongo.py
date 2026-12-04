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
                                        {"_id": 0, "transaction_id": 1, "decision": 1, "score": 1, "amount": 1, "latence_ms": 1}))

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

    def statuts_par_transactions(self, tenant_id, transaction_ids) -> dict[str, str]:
        curseur = self.alerts.find({"tenant_id": tenant_id, "transaction_id": {"$in": list(transaction_ids)}},
                                   {"_id": 0, "transaction_id": 1, "statut": 1})
        return {a["transaction_id"]: a["statut"] for a in curseur}

    def ouvertes_par_cartes(self, tenant_id, card_ids) -> dict[str, int]:
        groupes = self.alerts.aggregate([
            {"$match": {"tenant_id": tenant_id, "statut": "ouverte", "card_id": {"$in": list(card_ids)}}},
            {"$group": {"_id": "$card_id", "n": {"$sum": 1}}},
        ])
        return {g["_id"]: g["n"] for g in groupes}

    def lister(self, tenant_id, statut="ouverte", card_id=None, depuis=None) -> list[dict]:
        filtre: dict = {"tenant_id": tenant_id}
        if statut != "toutes":
            filtre["statut"] = statut
        if card_id:
            filtre["card_id"] = card_id
        if depuis:
            filtre["cree_le"] = {"$gte": depuis}
        return list(self.alerts.find(filtre, {"_id": 0}).sort([("score", -1), ("cree_le", 1)]).limit(5000))

    def alerte(self, tenant_id, alert_id) -> dict | None:
        return self.alerts.find_one({"tenant_id": tenant_id, "alert_id": alert_id}, {"_id": 0})

    def traiter(self, tenant_id, alert_id, statut, commentaire, par):
        """Atomique : seule une alerte encore « ouverte » change ; deux analystes ne la traitent pas deux fois."""
        from pymongo import ReturnDocument

        from api.depots import DEJA_FAIT, FAIT, maintenant_iso

        doc = self.alerts.find_one_and_update(
            {"tenant_id": tenant_id, "alert_id": alert_id, "statut": "ouverte"},
            {"$set": {"statut": statut, "commentaire": commentaire, "traitee_par": par, "traitee_le": maintenant_iso()}},
            return_document=ReturnDocument.AFTER)
        if doc is not None:
            doc.pop("_id", None)
            return FAIT, doc
        actuelle = self.alerte(tenant_id, alert_id)
        return (DEJA_FAIT, actuelle) if actuelle else None

    def alertes_par_cartes(self, tenant_id, card_ids) -> list[dict]:
        return list(self.alerts.find({"tenant_id": tenant_id, "card_id": {"$in": list(card_ids)}},
                                     {"_id": 0}).sort("cree_le", 1))

    def effacer_commentaires(self, tenant_id, card_ids) -> int:
        resultat = self.alerts.update_many(
            {"tenant_id": tenant_id, "card_id": {"$in": list(card_ids)}, "commentaire": {"$nin": [None, ""]}},
            {"$set": {"commentaire": None}})
        return resultat.modified_count
