"""Couche Silver : nettoyage de Bronze (M3-04).

Lit s3://<bucket>/bronze/<table>/ et écrit :
- s3://<bucket>/silver/<table>/ : les lignes valides, sans doublon ;
- s3://<bucket>/silver/_rejets/<table>/ : les lignes écartées, avec le motif du rejet.

Pourquoi des doublons ? Kafka garantit « au moins une fois » : un message peut être
archivé deux fois (relance du simulateur, reprise après panne). Silver n'en garde qu'un,
le premier arrivé. Les tables restent découpées par jour (event_date) ; relancer le
traitement sur un jour remplace ce jour, sans toucher aux autres. Mode d'emploi : batch/SILVER.md.
"""

import argparse
import sys

TABLES = ("transactions", "decisions")
FORMAT_BANQUE = r"^[a-z0-9]+(-[a-z0-9]+)*$"

# Règles de rejet, dans l'ordre : la première qui s'applique donne le motif.
REGLES = {
    "transactions": [
        ("message_illisible", "valeur_brute IS NOT NULL OR transaction_id IS NULL"),
        ("champ_manquant", " OR ".join(f"{c} IS NULL" for c in (
            "card_id", "tenant_id", "event_time", "amount", "category",
            "merchant", "merch_lat", "merch_long", "distance_km", "city_pop",
        ))),
        ("banque_invalide", f"NOT tenant_id RLIKE '{FORMAT_BANQUE}'"),
        ("montant_invalide", "isnan(amount) OR amount < 0"),
        ("coordonnees_invalides", "NOT (merch_lat BETWEEN -90 AND 90) OR NOT (merch_long BETWEEN -180 AND 180)"),
        ("distance_invalide", "isnan(distance_km) OR distance_km < 0"),
        ("city_pop_invalide", "city_pop < 0"),
    ],
    "decisions": [
        ("message_illisible", "transaction_id IS NULL"),
        ("champ_manquant", "card_id IS NULL OR tenant_id IS NULL OR event_time IS NULL OR decision IS NULL"),
        ("banque_invalide", f"NOT tenant_id RLIKE '{FORMAT_BANQUE}'"),
        ("decision_invalide", "decision NOT IN ('accepter', '3ds', 'refuser')"),
        ("score_invalide", "score IS NULL OR isnan(score) OR score < 0 OR score > 1"),
    ],
}

# Colonnes de Bronze qui ne passent pas dans Silver
COLONNES_RETIREES = {"transactions": ["valeur_brute"], "decisions": []}


def motif_rejet(table: str):
    """Colonne qui vaut le motif de la première règle violée, ou null si la ligne est valide."""
    from pyspark.sql import functions as F

    regles = REGLES[table]
    expression = F.when(F.expr(regles[0][1]), F.lit(regles[0][0]))
    for nom, condition in regles[1:]:
        expression = expression.when(F.expr(condition), F.lit(nom))
    return expression


def nettoyer(df, table: str):
    """Renvoie (silver, rejets) : lignes valides sans doublon, et lignes écartées avec leur motif."""
    from pyspark.sql import Window
    from pyspark.sql import functions as F

    if table not in REGLES:
        raise ValueError(f"Table inconnue : {table} (attendu : {', '.join(TABLES)})")
    marque = df.withColumn("motif_rejet", motif_rejet(table))
    rejets = marque.filter(F.col("motif_rejet").isNotNull())

    valides = marque.filter(F.col("motif_rejet").isNull()).drop("motif_rejet", *COLONNES_RETIREES[table])
    premier = Window.partitionBy("tenant_id", "transaction_id").orderBy(
        F.col("kafka_timestamp").asc_nulls_last(),
        F.col("kafka_partition").asc_nulls_last(),
        F.col("kafka_offset").asc_nulls_last(),
    )
    silver = (
        valides.withColumn("_rang", F.row_number().over(premier))
        .filter(F.col("_rang") == 1)
        .drop("_rang")
        .withColumn("nettoye_le", F.current_timestamp())
    )
    return silver, rejets.withColumn("rejete_le", F.current_timestamp())


def bilan(df, silver, rejets) -> dict:
    """Comptes pour le compte rendu : lues, gardées, doublons retirés, rejets par motif."""
    lues, gardees = df.count(), silver.count()
    motifs = {r["motif_rejet"]: r["count"] for r in rejets.groupBy("motif_rejet").count().collect()}
    return {
        "lues": lues,
        "gardees": gardees,
        "doublons": lues - gardees - sum(motifs.values()),
        "rejets": dict(sorted(motifs.items())),
    }


def ecrire(df, chemin: str):
    """Écrit par jour ; seuls les jours présents dans df sont remplacés."""
    df.write.mode("overwrite").partitionBy("event_date").parquet(chemin)


def traiter(spark, table: str, entree: str, sortie: str, jour: str | None = None) -> dict:
    from pyspark.sql import functions as F

    bronze = spark.read.parquet(f"{entree}/{table}")
    if jour:
        bronze = bronze.filter(F.col("event_date") == F.lit(jour).cast("date"))
    bronze = bronze.cache()
    silver, rejets = nettoyer(bronze, table)
    resume = bilan(bronze, silver, rejets)
    ecrire(silver, f"{sortie}/{table}")
    if resume["rejets"]:
        ecrire(rejets, f"{sortie}/_rejets/{table}")
    bronze.unpersist()
    return resume


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Nettoie Bronze vers Silver (doublons et valeurs invalides)")
    p.add_argument("--tables", default=",".join(TABLES), help="tables séparées par des virgules")
    p.add_argument("--jour", help="ne traiter qu'un jour, AAAA-MM-JJ (défaut : tout)")
    p.add_argument("--entree", help="dossier Bronze (défaut : s3a://<bucket>/bronze)")
    p.add_argument("--sortie", help="dossier Silver (défaut : s3a://<bucket>/silver)")
    args = p.parse_args(argv)
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    if not tables or any(t not in TABLES for t in tables):
        print(f"Erreur : tables possibles : {', '.join(TABLES)}", file=sys.stderr)
        return 2

    from pyspark.sql import SparkSession

    from batch.s3 import config
    from streaming.bronze import config_s3a

    builder = SparkSession.builder.appName("fraudguard-silver").config("spark.sql.session.timeZone", "UTC")
    builder = builder.config("spark.sql.sources.partitionOverwriteMode", "dynamic")
    entree, sortie = args.entree, args.sortie
    if not (entree and sortie):
        try:
            cfg = config()
        except ValueError as e:
            print(f"Erreur : {e}", file=sys.stderr)
            return 1
        for cle, valeur in config_s3a(cfg).items():
            builder = builder.config(cle, valeur)
        entree = entree or f"s3a://{cfg['bucket']}/bronze"
        sortie = sortie or f"s3a://{cfg['bucket']}/silver"
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")

    from pyspark.errors import AnalysisException

    for table in tables:
        try:
            r = traiter(spark, table, entree, sortie, args.jour)
        except AnalysisException as e:
            if "PATH_NOT_FOUND" not in str(e) and "Path does not exist" not in str(e):
                raise
            print(f"{table} : pas encore de données dans Bronze, rien à faire")
            continue
        rejets = ", ".join(f"{m} : {n}" for m, n in r["rejets"].items()) or "aucun"
        print(f"{table} : {r['lues']} lues, {r['gardees']} gardées, {r['doublons']} doublons retirés, rejets : {rejets}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
