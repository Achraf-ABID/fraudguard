"""Service des alertes (M4-04) : topic Kafka « decisions » -> MongoDB.

Chaque décision 3ds ou refuser publiée par l'API (api/consumer.py, M2-04) devient
une alerte « ouverte » dans la collection `alerts`, que lit ensuite GET /alerts.

Lancer (services de deploy/compose démarrés, consommateur de l'API lancé) :
    pip install -r alerts/requirements.txt
    python -m alerts.consumer
Variables : KAFKA_BOOTSTRAP (localhost:9092), MONGO_URL (mongodb://localhost:27017), MONGO_DB (fraudguard).
"""

from __future__ import annotations

import json
import os
import sys

from alerts.construction import MessageIncomplet
from alerts.stockage import StockageAlertes


def traiter(stockage: StockageAlertes, valeur: bytes | str) -> str:
    """Traite un message brut et renvoie une ligne de journal (sans donnée client)."""
    try:
        message = json.loads(valeur)
    except (TypeError, ValueError):
        return "Message ignoré : JSON illisible."
    try:
        alerte = stockage.enregistrer(message)
    except MessageIncomplet as exc:
        return f"Message ignoré ({message.get('transaction_id', '?')}) : {exc}"
    if alerte is None:
        return ""
    return f"Alerte {alerte['alert_id']} créée ({alerte['decision']}, score {alerte['score']:.2f})"


def main() -> int:  # pragma: no cover - nécessite Kafka et MongoDB
    from confluent_kafka import Consumer
    from pymongo import MongoClient

    bootstrap = os.getenv("KAFKA_BOOTSTRAP", "localhost:9092")
    base = MongoClient(os.getenv("MONGO_URL", "mongodb://localhost:27017"))[os.getenv("MONGO_DB", "fraudguard")]
    stockage = StockageAlertes(base["alerts"], base["compteurs"])
    stockage.creer_index()

    consommateur = Consumer({
        "bootstrap.servers": bootstrap,
        "group.id": "fraudguard-alertes",
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,  # on valide seulement après l'écriture dans MongoDB
    })
    consommateur.subscribe(["decisions"])
    print(f"En écoute sur « decisions » ({bootstrap}), alertes dans MongoDB « {base.name}.alerts »")
    try:
        while True:
            msg = consommateur.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                print(f"Erreur Kafka : {msg.error()}", file=sys.stderr)
                continue
            if ligne := traiter(stockage, msg.value()):
                print(ligne)
            consommateur.commit(message=msg, asynchronous=False)
    except KeyboardInterrupt:
        pass
    finally:
        consommateur.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
