"""Consommateur Kafka (M2-04) : topic « transactions » -> décision -> topic « decisions ».

Pour chaque transaction Avro (contracts/transaction.avsc), il appelle le même
`decider()` que POST /score et publie le résultat en JSON dans « decisions »,
avec card_id comme clé (même partitionnement que « transactions »).
Les alertes (decision != accepter) sont lues ensuite par M4-04.

Lancer (services de deploy/compose démarrés) :
    python -m api.consumer
Variables : KAFKA_BOOTSTRAP (localhost:9092), SCHEMA_REGISTRY_URL (http://localhost:8081),
            SEUIL_3DS, SEUIL_REFUS, METRIQUES_PORT (9102, métriques Prometheus : débit, latence, retard Kafka).
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time

from api import metriques
from api.cartes import EtatCartesMemoire
from api.decision import decider, seuils_par_defaut
from api.schemas import Transaction


def traiter(message: dict, cartes, modele, seuils: dict) -> dict:
    """Une transaction (dict Avro) -> le message à publier dans « decisions ».

    Contient la réponse de /score + de quoi fabriquer une alerte (M4-04,
    contracts/alert.schema.json) : tenant_id, card_id, event_time, amount,
    category, merchant et, si la carte est connue, contexte_carte.
    """
    tx = Transaction(**message)
    tenant_id = message["tenant_id"]
    resultat = decider(tx, tenant_id, cartes, modele, seuils)
    sortie = {
        **resultat,
        "tenant_id": tenant_id,
        "card_id": tx.card_id,
        "event_time": tx.event_time,
        "amount": tx.amount,
        "category": tx.category,
        "merchant": tx.merchant,
    }
    return sortie


class Latences:
    """Mesure la latence de décision et affiche le p95 toutes les `tous` transactions."""

    def __init__(self, tous: int = 1000) -> None:
        self.tous, self.valeurs, self.total = tous, [], 0

    def ajouter(self, ms: float) -> str | None:
        self.valeurs.append(ms)
        self.total += 1
        if len(self.valeurs) < self.tous:
            return None
        p95 = statistics.quantiles(self.valeurs, n=20)[-1]
        self.valeurs = []
        return f"{self.total} transactions traitées — latence p95 {p95:.1f} ms"


def lire_message(consommateur, deja_signale: set[int], attente: float = 5.0):
    """poll() sans jamais arrêter le consommateur sur une erreur de lecture.

    DeserializingConsumer.poll lève ConsumeError au lieu de renvoyer le message en erreur. Cas
    typique d'un cluster neuf : le topic « transactions » n'existe pas tant qu'aucun paiement n'a
    été produit (UNKNOWN_TOPIC_OR_PART) ; on attend au lieu de redémarrer en boucle. Chaque type
    d'erreur n'est affiché qu'une fois, pour ne pas noyer le journal.
    """
    from confluent_kafka import KafkaError
    from confluent_kafka.error import ConsumeError

    try:
        return consommateur.poll(1.0)
    except ConsumeError as exc:
        if exc.code not in deja_signale:
            deja_signale.add(exc.code)
            if exc.code == KafkaError.UNKNOWN_TOPIC_OR_PART:
                print("Topic « transactions » pas encore créé : en attente du premier paiement", file=sys.stderr)
            else:
                print(f"Message illisible ignoré : {exc}", file=sys.stderr)
        if exc.code == KafkaError.UNKNOWN_TOPIC_OR_PART:
            time.sleep(attente)
        return None


def main() -> int:  # pragma: no cover - nécessite Kafka
    from confluent_kafka import (
        DeserializingConsumer,
        KafkaException,
        Producer,
        TopicPartition,
    )
    from confluent_kafka.schema_registry import SchemaRegistryClient
    from confluent_kafka.schema_registry.avro import AvroDeserializer
    from confluent_kafka.serialization import StringDeserializer

    bootstrap = os.getenv("KAFKA_BOOTSTRAP", "localhost:9092")
    registry = os.getenv("SCHEMA_REGISTRY_URL", "http://localhost:8081")
    consommateur = DeserializingConsumer({
        "bootstrap.servers": bootstrap,
        "group.id": "fraudguard-score",
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,  # offset validé après publication : une panne Redis ne perd aucun paiement
        "key.deserializer": StringDeserializer("utf_8"),
        "value.deserializer": AvroDeserializer(SchemaRegistryClient({"url": registry})),
    })
    producteur = Producer({"bootstrap.servers": bootstrap, "linger.ms": 5})
    consommateur.subscribe(["transactions"])

    if os.getenv("REDIS_URL"):
        from api.redis_etat import EtatCartesRedis

        cartes = EtatCartesRedis.depuis_url()
    else:
        cartes = EtatCartesMemoire()
    from api.modele_service import charger_modele

    modele, etat = charger_modele()
    seuils = seuils_par_defaut(modele)
    if etat["secours"]:
        print(f"Modèle indisponible ({etat['erreur']}) : règles en secours", file=sys.stderr)
    latences = Latences()
    from prometheus_client import start_http_server

    start_http_server(int(os.getenv("METRIQUES_PORT", "9102")))  # lu par Prometheus (M2-14)
    metriques.modele_servi(modele.version, etat)

    def fin(topic: str, partition: int) -> int:
        return consommateur.get_watermark_offsets(TopicPartition(topic, partition), timeout=2, cached=False)[1]

    def position(topic: str, partition: int) -> int:
        tp = TopicPartition(topic, partition)
        if (pos := consommateur.position([tp])[0].offset) >= 0:  # dernier message lu + 1
            return pos
        if (valide := consommateur.committed([tp], timeout=2)[0].offset) >= 0:  # rien lu depuis le démarrage
            return valide
        return consommateur.get_watermark_offsets(tp, timeout=2, cached=False)[0]  # groupe neuf : début du topic

    retard = metriques.RetardKafka("fraudguard-score", fin, position)
    journal = None
    if os.getenv("MONGO_URL"):  # historique client et chiffres du jour (M2-08)
        from api.depots_mongo import Mongo

        journal = Mongo()
        journal.creer_index()
    print(f"En écoute sur « transactions » ({bootstrap}), modèle {modele.version}, seuils {seuils}")
    deja_signale: set[int] = set()
    try:
        while True:
            try:
                retard.mettre_a_jour([(tp.topic, tp.partition) for tp in consommateur.assignment()])
            except KafkaException as exc:  # la supervision ne doit jamais arrêter les décisions
                print(f"Retard Kafka non mesuré : {exc}", file=sys.stderr)
            msg = lire_message(consommateur, deja_signale)
            if msg is None:
                continue
            if msg.error():
                print(f"Erreur Kafka : {msg.error()}", file=sys.stderr)
                continue
            sortie = traiter(msg.value(), cartes, modele, seuils)
            producteur.produce("decisions", key=sortie["card_id"], value=json.dumps(sortie, ensure_ascii=False))
            producteur.poll(0)
            metriques.decision_rendue("kafka", sortie)
            if journal is not None:
                journal.enregistrer({**sortie, "decide_le": int(time.time() * 1000)})
            consommateur.commit(message=msg, asynchronous=True)
            if (ligne := latences.ajouter(sortie["latence_ms"])):
                print(ligne)
    except KeyboardInterrupt:
        pass
    finally:
        producteur.flush(10)
        consommateur.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
