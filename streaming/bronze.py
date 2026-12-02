"""Spark Structured Streaming : Kafka -> S3 Bronze en Parquet (M3-03).

Lit en continu un topic Kafka et l'archive dans s3://<bucket>/bronze/<topic>/,
découpé par jour (event_date=AAAA-MM-JJ). Deux topics sont prévus :
- transactions : messages Avro (contracts/transaction.avsc), une colonne par champ ;
- decisions : messages JSON de l'API (M2-04), champs principaux + message complet.

Spark relit Kafka comme un deuxième lecteur indépendant : il ne ralentit jamais l'API.
Le point de reprise (checkpoint) est dans S3 : un redémarrage reprend où il s'était arrêté,
sans doublon ni perte. Mode d'emploi : streaming/README.md.
"""

import argparse
import os
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
CONTRAT = RACINE / "contracts" / "transaction.avsc"
TOPICS = ("transactions", "decisions")

# Paquets Maven pour spark-submit (Spark 3.5.5, Scala 2.12, Hadoop 3.3.4)
PAQUETS = (
    "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.5,"
    "org.apache.spark:spark-avro_2.12:3.5.5,"
    "org.apache.hadoop:hadoop-aws:3.3.4"
)

# Champs gardés en colonnes pour le topic decisions (le message complet est aussi gardé)
CHAMPS_DECISION = "transaction_id STRING, card_id STRING, tenant_id STRING, event_time LONG, " \
    "decision STRING, score DOUBLE, model_version STRING"


def config_s3a(cfg: dict) -> dict:
    """Réglages Spark pour lire et écrire dans le S3 (SeaweedFS en local)."""
    return {
        "spark.hadoop.fs.s3a.impl": "org.apache.hadoop.fs.s3a.S3AFileSystem",
        "spark.hadoop.fs.s3a.endpoint": cfg["endpoint"],
        "spark.hadoop.fs.s3a.access.key": cfg["access_key"],
        "spark.hadoop.fs.s3a.secret.key": cfg["secret_key"],
        "spark.hadoop.fs.s3a.path.style.access": "true",
        "spark.hadoop.fs.s3a.connection.ssl.enabled": str(cfg["endpoint"].startswith("https")).lower(),
        "spark.hadoop.fs.s3a.aws.credentials.provider": "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider",
    }


def chemins(bucket: str, topic: str) -> tuple[str, str]:
    """(dossier Bronze, dossier du point de reprise) pour un topic."""
    return f"s3a://{bucket}/bronze/{topic}", f"s3a://{bucket}/_checkpoints/bronze/{topic}"


def charge_utile_avro(colonne):
    """Retire l'en-tête Confluent (1 octet magique + 4 octets d'identifiant de schéma)."""
    from pyspark.sql import functions as F

    return F.expr(f"substring({colonne}, 6, length({colonne}) - 5)")


def decodeur_avro(schema_json: str):
    """Décodeur Avro de Spark (paquet spark-avro). Un message illisible donne une ligne vide."""
    from pyspark.sql.avro.functions import from_avro

    return lambda colonne: from_avro(charge_utile_avro(colonne), schema_json, {"mode": "PERMISSIVE"})


def mettre_en_forme(df, topic: str, decodeur=None):
    """Colonnes Bronze à partir des colonnes Kafka (key, value, partition, offset, timestamp)."""
    from pyspark.sql import functions as F

    meta = [
        F.col("partition").alias("kafka_partition"),
        F.col("offset").alias("kafka_offset"),
        F.col("timestamp").alias("kafka_timestamp"),
        F.current_timestamp().alias("ingere_le"),
    ]
    if topic == "transactions":
        tx = df.select(decodeur("value").alias("tx"), "value", *[c for c in ("partition", "offset", "timestamp")])
        return tx.select(
            "tx.*",
            *meta,
            # Gardé seulement si le message n'a pas pu être décodé, pour ne rien perdre
            F.when(F.col("tx").isNull(), F.col("value")).alias("valeur_brute"),
            F.coalesce(F.to_date("tx.event_time"), F.to_date("timestamp")).alias("event_date"),
        )
    if topic == "decisions":
        texte = F.col("value").cast("string")
        champs = F.from_json(texte, CHAMPS_DECISION)
        return df.select(champs.alias("d"), texte.alias("valeur_json"), "partition", "offset", "timestamp").select(
            "d.*",
            "valeur_json",
            *meta,
            F.coalesce(F.to_date(F.timestamp_millis("d.event_time")), F.to_date("timestamp")).alias("event_date"),
        )
    raise ValueError(f"Topic inconnu : {topic} (attendu : {', '.join(TOPICS)})")


def lire_kafka(spark, bootstrap: str, topic: str, max_par_lot: int):
    return (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", topic)
        .option("startingOffsets", "earliest")
        .option("failOnDataLoss", "false")
        .option("maxOffsetsPerTrigger", max_par_lot)
        .load()
    )


def ecrire_bronze(df, sortie: str, checkpoint: str, une_fois: bool, intervalle: str):
    ecriture = (
        df.writeStream.format("parquet")
        .option("path", sortie)
        .option("checkpointLocation", checkpoint)
        .partitionBy("event_date")
        .outputMode("append")
    )
    ecriture = ecriture.trigger(availableNow=True) if une_fois else ecriture.trigger(processingTime=intervalle)
    return ecriture.start()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Archive des topics Kafka dans S3 Bronze (Parquet)")
    p.add_argument("--topics", default=",".join(TOPICS), help="topics séparés par des virgules")
    p.add_argument("--bootstrap", default=os.getenv("KAFKA_BOOTSTRAP", "localhost:9092"))
    p.add_argument("--intervalle", default="30 seconds", help="fréquence d'écriture dans S3")
    p.add_argument("--max-par-lot", type=int, default=50_000, help="messages Kafka maximum par écriture")
    p.add_argument("--une-fois", action="store_true", help="archive ce qui est déjà dans Kafka puis s'arrête")
    args = p.parse_args(argv)
    topics = [t.strip() for t in args.topics.split(",") if t.strip()]
    inconnus = [t for t in topics if t not in TOPICS]
    if not topics or inconnus:
        print(f"Erreur : topics possibles : {', '.join(TOPICS)}", file=sys.stderr)
        return 2

    from pyspark.sql import SparkSession

    from batch.s3 import config

    try:
        cfg = config()
    except ValueError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1

    builder = SparkSession.builder.appName("fraudguard-bronze")
    for cle, valeur in {**config_s3a(cfg), "spark.sql.session.timeZone": "UTC"}.items():
        builder = builder.config(cle, valeur)
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")

    for topic in topics:
        sortie, checkpoint = chemins(cfg["bucket"], topic)
        decodeur = decodeur_avro(CONTRAT.read_text(encoding="utf-8")) if topic == "transactions" else None
        df = mettre_en_forme(lire_kafka(spark, args.bootstrap, topic, args.max_par_lot), topic, decodeur)
        ecrire_bronze(df, sortie, checkpoint, args.une_fois, args.intervalle)
        print(f"Archivage de « {topic} » vers {sortie}")
    if args.une_fois:
        for requete in spark.streams.active:
            requete.awaitTermination()
    else:
        spark.streams.awaitAnyTermination()
    return 0


if __name__ == "__main__":
    sys.exit(main())
