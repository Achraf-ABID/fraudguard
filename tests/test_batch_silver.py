"""Tests de la couche Silver (M3-04). Les tests Spark sont ignorés sans PySpark (cas de la CI)."""

from datetime import UTC, date, datetime

import pytest

from batch.silver import REGLES, TABLES


def test_regles():
    assert set(REGLES) == set(TABLES)
    for regles in REGLES.values():
        noms = [nom for nom, _ in regles]
        assert len(noms) == len(set(noms))


# ---------- Tests Spark ----------

SCHEMA_TX = (
    "transaction_id string, card_id string, tenant_id string, event_time timestamp, amount double, "
    "category string, merchant string, merch_lat double, merch_long double, distance_km double, "
    "city_pop int, schema_version int, kafka_partition int, kafka_offset long, kafka_timestamp timestamp, "
    "ingere_le timestamp, valeur_brute binary, event_date date"
)
SCHEMA_DEC = (
    "transaction_id string, card_id string, tenant_id string, event_time long, decision string, score double, "
    "model_version string, valeur_json string, kafka_partition int, kafka_offset long, kafka_timestamp timestamp, "
    "ingere_le timestamp, event_date date"
)


def _tx(tid, jour=1, offset=0, minute=0, **changes):
    quand = datetime(2019, 1, jour, 12, tzinfo=UTC)
    ligne = {
        "transaction_id": tid, "card_id": "carte1", "tenant_id": "banque-demo", "event_time": quand,
        "amount": 42.0, "category": "misc_net", "merchant": "fraud_X", "merch_lat": 36.0, "merch_long": -82.0,
        "distance_km": 12.5, "city_pop": 3495, "schema_version": 1, "kafka_partition": 0, "kafka_offset": offset,
        "kafka_timestamp": datetime(2026, 12, 2, 10, minute, tzinfo=UTC), "ingere_le": datetime(2026, 12, 2, tzinfo=UTC),
        "valeur_brute": None, "event_date": quand.date(),
    }
    ligne.update(changes)
    return ligne


def _dec(tid, decision="3ds", score=0.6, offset=0, **changes):
    ligne = {
        "transaction_id": tid, "card_id": "carte1", "tenant_id": "banque-demo",
        "event_time": int(datetime(2019, 1, 1, 12, tzinfo=UTC).timestamp() * 1000), "decision": decision,
        "score": score, "model_version": "regles-v0", "valeur_json": "{}", "kafka_partition": 0,
        "kafka_offset": offset, "kafka_timestamp": datetime(2026, 12, 2, 10, offset, tzinfo=UTC),
        "ingere_le": datetime(2026, 12, 2, tzinfo=UTC), "event_date": date(2019, 1, 1),
    }
    ligne.update(changes)
    return ligne


@pytest.fixture(scope="module")
def spark():
    pytest.importorskip("pyspark")
    from pyspark.sql import SparkSession

    session = (
        SparkSession.builder.master("local[1]").appName("tests-silver")
        .config("spark.ui.enabled", "false").config("spark.sql.shuffle.partitions", "1")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.sources.partitionOverwriteMode", "dynamic").getOrCreate()
    )
    yield session
    session.stop()


def _bronze(spark, dossier, table, lignes, schema):
    colonnes = [c.split()[0] for c in schema.split(", ")]
    df = spark.createDataFrame([tuple(ligne[c] for c in colonnes) for ligne in lignes], schema)
    df.write.mode("append").partitionBy("event_date").parquet(str(dossier / table))


def test_doublons_retires_premier_garde(spark, tmp_path):
    from batch.silver import traiter

    lignes = [_tx("t1", offset=5, minute=9, amount=99.0), _tx("t1", offset=2, minute=1), _tx("t2", offset=3)]
    _bronze(spark, tmp_path / "bronze", "transactions", lignes, SCHEMA_TX)
    r = traiter(spark, "transactions", str(tmp_path / "bronze"), str(tmp_path / "silver"))
    assert r == {"lues": 3, "gardees": 2, "doublons": 1, "rejets": {}}
    silver = spark.read.parquet(str(tmp_path / "silver" / "transactions"))
    t1 = silver.filter("transaction_id = 't1'").collect()
    assert len(t1) == 1 and t1[0].kafka_offset == 2 and t1[0].amount == 42.0
    assert "valeur_brute" not in silver.columns
    assert "nettoye_le" in silver.columns


def test_valeurs_invalides_rejetees(spark, tmp_path):
    from batch.silver import traiter

    lignes = [
        _tx("ok"),
        _tx(None, valeur_brute=bytearray(b"\x00abc")),
        _tx("sans-carte", card_id=None),
        _tx("banque", tenant_id="banque_a"),
        _tx("montant", amount=-5.0),
        _tx("nan", amount=float("nan")),
        _tx("lat", merch_lat=120.0),
        _tx("distance", distance_km=-1.0),
        _tx("pop", city_pop=-3),
    ]
    _bronze(spark, tmp_path / "bronze", "transactions", lignes, SCHEMA_TX)
    r = traiter(spark, "transactions", str(tmp_path / "bronze"), str(tmp_path / "silver"))
    assert r["gardees"] == 1
    assert r["rejets"] == {
        "banque_invalide": 1, "champ_manquant": 1, "city_pop_invalide": 1, "coordonnees_invalides": 1,
        "distance_invalide": 1, "message_illisible": 1, "montant_invalide": 2,
    }
    assert [x.transaction_id for x in spark.read.parquet(str(tmp_path / "silver" / "transactions")).collect()] == ["ok"]
    rejets = spark.read.parquet(str(tmp_path / "silver" / "_rejets" / "transactions"))
    assert rejets.filter("transaction_id = 'banque'").first().motif_rejet == "banque_invalide"


def test_relance_sans_doublon(spark, tmp_path):
    from batch.silver import traiter

    _bronze(spark, tmp_path / "bronze", "transactions", [_tx("t1"), _tx("t2")], SCHEMA_TX)
    for _ in range(2):
        traiter(spark, "transactions", str(tmp_path / "bronze"), str(tmp_path / "silver"))
    assert spark.read.parquet(str(tmp_path / "silver" / "transactions")).count() == 2


def test_un_seul_jour(spark, tmp_path):
    from batch.silver import traiter

    bronze, silver = str(tmp_path / "bronze"), str(tmp_path / "silver")
    _bronze(spark, tmp_path / "bronze", "transactions", [_tx("a", jour=1), _tx("b", jour=2)], SCHEMA_TX)
    traiter(spark, "transactions", bronze, silver)
    _bronze(spark, tmp_path / "bronze", "transactions", [_tx("c", jour=2, offset=9)], SCHEMA_TX)
    r = traiter(spark, "transactions", bronze, silver, jour="2019-01-02")
    assert r["lues"] == 2
    ids = sorted(x.transaction_id for x in spark.read.parquet(f"{silver}/transactions").collect())
    assert ids == ["a", "b", "c"]  # le 1er janvier n'a pas été effacé


def test_decisions(spark, tmp_path):
    from batch.silver import traiter

    lignes = [_dec("t1"), _dec("t1", offset=3), _dec("t2", decision="peut-etre"), _dec("t3", score=1.7), _dec("t4")]
    _bronze(spark, tmp_path / "bronze", "decisions", lignes, SCHEMA_DEC)
    r = traiter(spark, "decisions", str(tmp_path / "bronze"), str(tmp_path / "silver"))
    assert r == {"lues": 5, "gardees": 2, "doublons": 1, "rejets": {"decision_invalide": 1, "score_invalide": 1}}


def test_table_inconnue(spark):
    from batch.silver import nettoyer

    with pytest.raises(ValueError, match="Table inconnue"):
        nettoyer(spark.createDataFrame([], "a int"), "autre")
