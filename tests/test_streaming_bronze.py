"""Tests de l'archivage Kafka -> Bronze (M3-03).

Les tests Spark imitent Kafka avec un flux de fichiers : mêmes colonnes (key, value,
partition, offset, timestamp), et de vrais messages Avro avec l'en-tête du Schema Registry.
Ils sont ignorés si PySpark n'est pas installé (cas de la CI).
"""

import io
import json
import struct
from datetime import UTC, datetime

import pytest

from streaming.bronze import CONTRAT, chemins, config_s3a

CFG = {"endpoint": "http://seaweedfs:8333", "access_key": "fraudguard", "secret_key": "s3cret", "bucket": "fraudguard"}


def test_chemins():
    assert chemins("fraudguard", "transactions") == (
        "s3a://fraudguard/bronze/transactions",
        "s3a://fraudguard/_checkpoints/bronze/transactions",
    )


def test_config_s3a():
    conf = config_s3a(CFG)
    assert conf["spark.hadoop.fs.s3a.endpoint"] == "http://seaweedfs:8333"
    assert conf["spark.hadoop.fs.s3a.path.style.access"] == "true"
    assert conf["spark.hadoop.fs.s3a.connection.ssl.enabled"] == "false"
    assert config_s3a({**CFG, "endpoint": "https://s3.example"})["spark.hadoop.fs.s3a.connection.ssl.enabled"] == "true"


# ---------- Tests Spark ----------

def _message(i: int, jour: int) -> dict:
    return {
        "transaction_id": f"t{i}", "card_id": f"carte{i % 3}", "tenant_id": "banque-demo",
        "event_time": int(datetime(2019, 1, jour, 12, tzinfo=UTC).timestamp() * 1000),
        "amount": 10.0 + i, "category": "misc_net", "merchant": "fraud_X", "merch_lat": 36.0,
        "merch_long": -82.0, "distance_km": 12.5, "city_pop": 3495, "schema_version": 1,
    }


def _avro_confluent(message: dict) -> bytes:
    fastavro = pytest.importorskip("fastavro")
    schema = fastavro.parse_schema(json.loads(CONTRAT.read_text(encoding="utf-8")))
    tampon = io.BytesIO()
    fastavro.schemaless_writer(tampon, schema, message)
    return b"\x00" + struct.pack(">I", 1) + tampon.getvalue()


@pytest.fixture(scope="module")
def spark():
    pytest.importorskip("pyspark")
    from pyspark.sql import SparkSession

    session = (
        SparkSession.builder.master("local[1]").appName("tests-bronze")
        .config("spark.ui.enabled", "false").config("spark.sql.shuffle.partitions", "1")
        .config("spark.sql.session.timeZone", "UTC").getOrCreate()
    )
    yield session
    session.stop()


def _decodeur_test():
    """Même résultat que from_avro (spark-avro), écrit en Python pour se passer du paquet Maven."""
    fastavro = pytest.importorskip("fastavro")
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    from streaming.bronze import charge_utile_avro

    schema = fastavro.parse_schema(json.loads(CONTRAT.read_text(encoding="utf-8")))
    type_tx = T.StructType([
        T.StructField("transaction_id", T.StringType()), T.StructField("card_id", T.StringType()),
        T.StructField("tenant_id", T.StringType()), T.StructField("event_time", T.TimestampType()),
        T.StructField("amount", T.DoubleType()), T.StructField("category", T.StringType()),
        T.StructField("merchant", T.StringType()), T.StructField("merch_lat", T.DoubleType()),
        T.StructField("merch_long", T.DoubleType()), T.StructField("distance_km", T.DoubleType()),
        T.StructField("city_pop", T.IntegerType()), T.StructField("schema_version", T.IntegerType()),
    ])

    @F.udf(type_tx)
    def lire(octets):
        try:
            return fastavro.schemaless_reader(io.BytesIO(bytes(octets)), schema)
        except Exception:  # noqa: BLE001 - un message illisible donne une ligne vide, comme from_avro
            return None

    return lambda colonne: lire(charge_utile_avro(colonne))


def _flux_kafka(spark, dossier, lignes):
    """Écrit des lignes au format Kafka dans un dossier, et renvoie un flux qui les lit."""
    from pyspark.sql import types as T

    schema = T.StructType([
        T.StructField("key", T.BinaryType()), T.StructField("value", T.BinaryType()),
        T.StructField("topic", T.StringType()), T.StructField("partition", T.IntegerType()),
        T.StructField("offset", T.LongType()), T.StructField("timestamp", T.TimestampType()),
    ])
    spark.createDataFrame(lignes, schema).write.mode("append").parquet(str(dossier))
    return spark.readStream.schema(schema).parquet(str(dossier))


def _ligne(valeur: bytes, offset: int, topic="transactions"):
    return (b"cle", valeur, topic, 0, offset, datetime(2026, 12, 2, 10, tzinfo=UTC))


def test_en_tete_confluent_retire(spark):
    from streaming.bronze import charge_utile_avro

    brut = _avro_confluent(_message(1, 1))
    df = spark.createDataFrame([(bytearray(brut),)], "value binary")
    assert bytes(df.select(charge_utile_avro("value")).first()[0]) == brut[5:]


def test_transactions_vers_bronze(spark, tmp_path):
    from streaming.bronze import ecrire_bronze, mettre_en_forme

    entree, sortie, reprise = tmp_path / "kafka", tmp_path / "bronze", tmp_path / "checkpoint"
    lignes = [_ligne(_avro_confluent(_message(i, 1 + i % 2)), i) for i in range(6)]
    lignes.append(_ligne(b"\x00\x00\x00\x00\x01pas-de-l-avro", 6))
    flux = mettre_en_forme(_flux_kafka(spark, entree, lignes), "transactions", _decodeur_test())
    ecrire_bronze(flux, str(sortie), str(reprise), une_fois=True, intervalle="1 second").awaitTermination()

    bronze = spark.read.parquet(str(sortie))
    assert bronze.count() == 7
    jours = {r.event_date.isoformat(): r["count"] for r in bronze.groupBy("event_date").count().collect()}
    assert jours == {"2019-01-01": 3, "2019-01-02": 3, "2026-12-02": 1}
    assert sorted(p.name for p in sortie.iterdir() if p.name.startswith("event_date=")) == [
        "event_date=2019-01-01", "event_date=2019-01-02", "event_date=2026-12-02"]
    t0 = bronze.filter("transaction_id = 't0'").first()
    assert (t0.card_id, t0.amount, t0.distance_km, t0.kafka_offset) == ("carte0", 10.0, 12.5, 0)
    assert t0.valeur_brute is None
    illisible = bronze.filter("transaction_id IS NULL").first()
    assert bytes(illisible.valeur_brute).endswith(b"pas-de-l-avro")
    for interdit in ("cc_num", "first", "last", "is_fraud"):
        assert interdit not in bronze.columns


def test_reprise_sans_doublon(spark, tmp_path):
    from streaming.bronze import ecrire_bronze, mettre_en_forme

    entree, sortie, reprise = tmp_path / "kafka", tmp_path / "bronze", tmp_path / "checkpoint"

    def lancer():
        flux = mettre_en_forme(spark.readStream.schema(schema).parquet(str(entree)), "transactions", _decodeur_test())
        ecrire_bronze(flux, str(sortie), str(reprise), une_fois=True, intervalle="1 second").awaitTermination()

    _flux_kafka(spark, entree, [_ligne(_avro_confluent(_message(i, 1)), i) for i in range(3)])
    schema = spark.read.parquet(str(entree)).schema
    lancer()
    lancer()  # rien de nouveau : aucun doublon
    assert spark.read.parquet(str(sortie)).count() == 3
    _flux_kafka(spark, entree, [_ligne(_avro_confluent(_message(i, 1)), i) for i in range(3, 5)])
    lancer()  # seulement les 2 nouveaux
    assert spark.read.parquet(str(sortie)).count() == 5


def test_decisions_vers_bronze(spark, tmp_path):
    from streaming.bronze import ecrire_bronze, mettre_en_forme

    decision = {"transaction_id": "t1", "card_id": "carte1", "tenant_id": "banque-demo",
                "event_time": int(datetime(2019, 1, 3, tzinfo=UTC).timestamp() * 1000),
                "decision": "3ds", "score": 0.62, "model_version": "regles-v0", "raisons": []}
    lignes = [_ligne(json.dumps(decision).encode(), 0, "decisions")]
    flux = mettre_en_forme(_flux_kafka(spark, tmp_path / "kafka", lignes), "decisions")
    ecrire_bronze(flux, str(tmp_path / "bronze"), str(tmp_path / "cp"), une_fois=True, intervalle="1 second") \
        .awaitTermination()
    ligne = spark.read.parquet(str(tmp_path / "bronze")).first()
    assert (ligne.decision, ligne.score, ligne.event_date.isoformat()) == ("3ds", 0.62, "2019-01-03")
    assert json.loads(ligne.valeur_json)["model_version"] == "regles-v0"


def test_topic_inconnu(spark):
    from streaming.bronze import mettre_en_forme

    with pytest.raises(ValueError, match="Topic inconnu"):
        mettre_en_forme(spark.createDataFrame([], "value binary"), "autre")
