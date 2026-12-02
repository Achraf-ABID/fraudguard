"""Enregistrement des alertes dans MongoDB (M4-04).

- Collection `alerts` : un document par alerte (contracts/alert.schema.json).
- Collection `compteurs` : numérotation a-1, a-2… sans doublon, même avec plusieurs consommateurs.
- Kafka peut livrer un message deux fois : l'index unique (tenant_id, transaction_id)
  garantit une seule alerte par paiement.

`collection` et `compteurs` sont des collections pymongo (ou des doublures en test).
"""

from __future__ import annotations

from datetime import datetime

from alerts.construction import construire_alerte, est_une_alerte


class StockageAlertes:
    def __init__(self, collection, compteurs) -> None:
        self.collection = collection
        self.compteurs = compteurs

    def creer_index(self) -> None:
        """Index utiles à l'API (GET /alerts : filtre banque + statut, tri par score)."""
        self.collection.create_index([("tenant_id", 1), ("transaction_id", 1)], unique=True, name="un_par_paiement")
        self.collection.create_index([("tenant_id", 1), ("alert_id", 1)], unique=True, name="par_identifiant")
        self.collection.create_index([("tenant_id", 1), ("statut", 1), ("score", -1)], name="file_a_traiter")
        self.collection.create_index([("tenant_id", 1), ("card_id", 1)], name="par_carte")

    def _prochain_numero(self) -> int:
        compteur = self.compteurs.find_one_and_update(
            {"_id": "alertes"}, {"$inc": {"valeur": 1}}, upsert=True, return_document=True
        )
        return int(compteur["valeur"])

    def enregistrer(self, message: dict, maintenant: datetime | None = None) -> dict | None:
        """Crée l'alerte si la décision est 3ds ou refuser. Renvoie le document, ou None si rien à faire."""
        if not est_une_alerte(message):
            return None
        deja = self.collection.find_one(
            {"tenant_id": message.get("tenant_id"), "transaction_id": message.get("transaction_id")}
        )
        if deja is not None:  # message rejoué par Kafka
            return None
        alerte = construire_alerte(message, self._prochain_numero(), maintenant)
        self.collection.insert_one(dict(alerte))  # copie : pymongo ajoute _id au dict
        return alerte
