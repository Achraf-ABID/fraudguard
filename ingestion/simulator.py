"""Simulateur FraudGuard (M1-04) : rejoue Sparkov dans le topic Kafka "transactions".

Exemples (depuis la racine du dépôt) :
    # Sans Kafka : affiche les 5 premiers messages, pour vérifier
    python -m ingestion.simulator data/fraudTrain.csv --dry-run --limit 5

    # Avec Kafka : 10 paiements par seconde, 1 000 paiements
    python -m ingestion.simulator data/fraudTrain.csv --rate 10 --limit 1000
"""

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

from ingestion.transform import transformer

RACINE = Path(__file__).resolve().parents[1]
CONTRAT = RACINE / "contracts" / "transaction.avsc"


def charger_env(chemin: Path = RACINE / ".env") -> None:
    """Lit le fichier .env (CLE=valeur) sans écraser les variables déjà définies."""
    if not chemin.exists():
        return
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip())


def lire_csv(chemin: str, limite: int):
    """Donne les lignes du CSV une par une (le fichier n'est jamais chargé en entier)."""
    with open(chemin, newline="", encoding="utf-8") as f:
        for i, ligne in enumerate(csv.DictReader(f)):
            if limite and i >= limite:
                return
            yield ligne


def creer_producteur(bootstrap: str, registry: str, topic: str, partitions: int):
    """Producteur Kafka qui sérialise en Avro et vérifie le contrat via le Schema Registry."""
    from confluent_kafka import SerializingProducer
    from confluent_kafka.admin import AdminClient, NewTopic
    from confluent_kafka.schema_registry import SchemaRegistryClient
    from confluent_kafka.schema_registry.avro import AvroSerializer
    from confluent_kafka.serialization import StringSerializer

    admin = AdminClient({"bootstrap.servers": bootstrap})
    if topic not in admin.list_topics(timeout=10).topics:
        futur = admin.create_topics([NewTopic(topic, partitions, 1)])[topic]
        futur.result()
        print(f"Topic {topic} créé ({partitions} partitions)")

    valeur = AvroSerializer(
        SchemaRegistryClient({"url": registry}),
        CONTRAT.read_text(encoding="utf-8"),
        to_dict=lambda message, ctx: message,
    )
    return SerializingProducer(
        {
            "bootstrap.servers": bootstrap,
            "key.serializer": StringSerializer("utf_8"),
            "value.serializer": valeur,
            "linger.ms": 5,
        }
    )


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Rejoue Sparkov dans Kafka")
    p.add_argument("csv", help="chemin du fichier Sparkov (fraudTrain.csv ou fraudTest.csv)")
    p.add_argument("--rate", type=float, default=10, help="paiements par seconde (0 = au plus vite)")
    p.add_argument("--limit", type=int, default=0, help="nombre maximum de paiements (0 = tout)")
    p.add_argument("--tenant", default="banque-demo", help="identifiant de la banque")
    p.add_argument("--topic", default="transactions")
    p.add_argument("--partitions", type=int, default=6)
    p.add_argument("--bootstrap", default=os.getenv("KAFKA_BOOTSTRAP", "localhost:9092"))
    p.add_argument("--registry", default=os.getenv("SCHEMA_REGISTRY_URL", "http://localhost:8081"))
    p.add_argument("--dry-run", action="store_true", help="affiche les messages sans Kafka")
    args = p.parse_args(argv)

    charger_env()
    sel = os.getenv("CARD_SALT", "")
    if not sel:
        print("Erreur : CARD_SALT est vide. Copie .env.example en .env et remplis-le.", file=sys.stderr)
        return 1

    producteur = None
    if not args.dry_run:
        producteur = creer_producteur(args.bootstrap, args.registry, args.topic, args.partitions)

    intervalle = 1 / args.rate if args.rate > 0 else 0
    depart = time.perf_counter()
    envoyes = erreurs = 0

    for ligne in lire_csv(args.csv, args.limit):
        try:
            message = transformer(ligne, sel, args.tenant)
        except (KeyError, ValueError) as e:
            erreurs += 1
            print(f"Ligne ignorée : {e}", file=sys.stderr)
            continue

        if producteur is None:
            print(json.dumps(message, ensure_ascii=False))
        else:
            producteur.produce(args.topic, key=message["card_id"], value=message)
            producteur.poll(0)

        envoyes += 1
        if intervalle:
            attente = depart + envoyes * intervalle - time.perf_counter()
            if attente > 0:
                time.sleep(attente)
        if producteur is not None and envoyes % 1000 == 0:
            print(f"{envoyes} paiements envoyés")

    if producteur is not None:
        producteur.flush()
    duree = time.perf_counter() - depart
    print(f"Terminé : {envoyes} envoyés, {erreurs} ignorés, en {duree:.1f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
