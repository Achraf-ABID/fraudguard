"""Contrôles qualité de la couche Silver avec Great Expectations (M3-08).

Vérifie silver/transactions et silver/decisions. Si un contrôle échoue, le programme
s'arrête avec le code 1 : le DAG Airflow quotidien (M3-07) s'arrête alors avant Gold,
et un modèle n'est jamais réentraîné sur des données douteuses.
Mode d'emploi : quality/README.md.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from ingestion.validation import CATEGORIES_SPARKOV

TABLES = ("transactions", "decisions")
FORMAT_BANQUE = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
FORMAT_CARTE = r"^[0-9a-f]{64}$"  # HMAC-SHA256 en hexadécimal

COLONNES_SILVER = {
    "transactions": [
        "transaction_id", "card_id", "tenant_id", "event_time", "amount", "category", "merchant",
        "merch_lat", "merch_long", "distance_km", "city_pop", "schema_version",
        "kafka_partition", "kafka_offset", "kafka_timestamp", "ingere_le", "nettoye_le", "event_date",
    ],
    "decisions": [
        "transaction_id", "card_id", "tenant_id", "event_time", "decision", "score", "model_version",
        "valeur_json", "kafka_partition", "kafka_offset", "kafka_timestamp", "ingere_le", "nettoye_le", "event_date",
    ],
}


def _non_vide(colonnes):
    return [(f"{c} toujours rempli", "ExpectColumnValuesToNotBeNull", {"column": c}) for c in colonnes]


# (libellé lisible, expectation Great Expectations, paramètres)
CONTROLES = {
    "transactions": [
        ("au moins une transaction", "ExpectTableRowCountToBeBetween", {"min_value": 1}),
        ("colonnes exactes, aucune identité", "ExpectTableColumnsToMatchSet",
         {"column_set": COLONNES_SILVER["transactions"], "exact_match": True}),
        *_non_vide(["transaction_id", "card_id", "tenant_id", "event_time", "amount", "category", "merchant"]),
        ("pas de doublon", "ExpectCompoundColumnsToBeUnique", {"column_list": ["tenant_id", "transaction_id"]}),
        ("carte cachée (HMAC 64 caractères)", "ExpectColumnValuesToMatchRegex",
         {"column": "card_id", "regex": FORMAT_CARTE}),
        ("banque au format banque-demo", "ExpectColumnValuesToMatchRegex",
         {"column": "tenant_id", "regex": FORMAT_BANQUE}),
        ("montant positif", "ExpectColumnValuesToBeBetween", {"column": "amount", "min_value": 0}),
        ("latitude plausible", "ExpectColumnValuesToBeBetween",
         {"column": "merch_lat", "min_value": -90, "max_value": 90}),
        ("longitude plausible", "ExpectColumnValuesToBeBetween",
         {"column": "merch_long", "min_value": -180, "max_value": 180}),
        ("distance positive", "ExpectColumnValuesToBeBetween", {"column": "distance_km", "min_value": 0}),
        ("population positive", "ExpectColumnValuesToBeBetween", {"column": "city_pop", "min_value": 0}),
        ("catégories Sparkov (99 % au moins)", "ExpectColumnValuesToBeInSet",
         {"column": "category", "value_set": sorted(CATEGORIES_SPARKOV), "mostly": 0.99}),
    ],
    "decisions": [
        ("au moins une décision", "ExpectTableRowCountToBeBetween", {"min_value": 1}),
        ("colonnes exactes", "ExpectTableColumnsToMatchSet",
         {"column_set": COLONNES_SILVER["decisions"], "exact_match": True}),
        *_non_vide(["transaction_id", "card_id", "tenant_id", "event_time", "decision", "score"]),
        ("pas de doublon", "ExpectCompoundColumnsToBeUnique", {"column_list": ["tenant_id", "transaction_id"]}),
        ("banque au format banque-demo", "ExpectColumnValuesToMatchRegex",
         {"column": "tenant_id", "regex": FORMAT_BANQUE}),
        ("décision connue", "ExpectColumnValuesToBeInSet",
         {"column": "decision", "value_set": ["accepter", "3ds", "refuser"]}),
        ("score entre 0 et 1", "ExpectColumnValuesToBeBetween", {"column": "score", "min_value": 0, "max_value": 1}),
    ],
}


def systeme_fichiers(cfg: dict):
    """Accès S3 pour pyarrow (SeaweedFS en local)."""
    from pyarrow import fs

    schema, _, hote = cfg["endpoint"].partition("://")
    return fs.S3FileSystem(
        access_key=cfg["access_key"], secret_key=cfg["secret_key"], endpoint_override=hote,
        scheme=schema or "http", region="us-east-1",
    )


def charger(chemin: str, filesystem=None, jour: str | None = None):
    """Lit une table Silver (dossiers event_date=…) en DataFrame pandas, ou None si elle n'existe pas."""
    import pyarrow.dataset as ds

    try:
        donnees = ds.dataset(chemin, filesystem=filesystem, format="parquet", partitioning="hive")
    except (FileNotFoundError, OSError):
        return None
    filtre = ds.field("event_date") == jour if jour else None
    df = donnees.to_table(filter=filtre).to_pandas()
    if "event_date" in df.columns:
        df["event_date"] = df["event_date"].astype(str)
    return df


def valider(df, table: str) -> list[dict]:
    """Lance les contrôles de la table. Renvoie une ligne par contrôle : libellé, ok, détail."""
    os.environ.setdefault("GX_ANALYTICS_ENABLED", "False")
    import great_expectations as gx
    from great_expectations.data_context.types.base import ProgressBarsConfig

    contexte = gx.get_context(mode="ephemeral")
    contexte.variables.progress_bars = ProgressBarsConfig(globally=False, metric_calculations=False)
    lot = (
        contexte.data_sources.add_pandas("fraudguard")
        .add_dataframe_asset(name=f"silver_{table}")
        .add_batch_definition_whole_dataframe("tout")
        .get_batch(batch_parameters={"dataframe": df})
    )
    suite = contexte.suites.add(gx.ExpectationSuite(name=f"silver_{table}"))
    for libelle, nom, parametres in CONTROLES[table]:
        suite.add_expectation(getattr(gx.expectations, nom)(**parametres, meta={"controle": libelle}))
    # Great Expectations ne rend pas les résultats dans l'ordre : on les relie par l'étiquette
    par_libelle = {r.expectation_config.meta["controle"]: r for r in lot.validate(suite).results}
    lignes = []
    for libelle, _, _ in CONTROLES[table]:
        r = par_libelle[libelle]
        detail = r.result or {}
        if "unexpected_count" in detail:
            info = f"{detail['unexpected_count']} ligne(s) en défaut"
        elif "observed_value" in detail:
            info = f"observé : {detail['observed_value']}"
        else:
            info = ""
        lignes.append({"controle": libelle, "ok": bool(r.success), "detail": info})
    return lignes


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Contrôles qualité de Silver (Great Expectations)")
    p.add_argument("--tables", default=",".join(TABLES), help="tables séparées par des virgules")
    p.add_argument("--jour", help="ne contrôler qu'un jour, AAAA-MM-JJ (défaut : tout)")
    p.add_argument("--racine", help="dossier Silver local (défaut : s3://<bucket>/silver)")
    p.add_argument("--rapport", help="fichier JSON où écrire le rapport")
    args = p.parse_args(argv)
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    if not tables or any(t not in TABLES for t in tables):
        print(f"Erreur : tables possibles : {', '.join(TABLES)}", file=sys.stderr)
        return 2

    filesystem, racine = None, args.racine
    if not racine:
        from batch.s3 import config

        try:
            cfg = config()
        except ValueError as e:
            print(f"Erreur : {e}", file=sys.stderr)
            return 1
        filesystem, racine = systeme_fichiers(cfg), f"{cfg['bucket']}/silver"

    rapport, echec = {}, False
    for table in tables:
        df = charger(f"{racine}/{table}", filesystem, args.jour)
        if df is None:
            print(f"{table} : pas encore de données dans Silver, rien à contrôler")
            continue
        lignes = valider(df, table)
        rapport[table] = {"lignes": len(df), "controles": lignes}
        rates = [x for x in lignes if not x["ok"]]
        echec = echec or bool(rates)
        print(f"{table} : {len(df)} lignes, {len(lignes) - len(rates)}/{len(lignes)} contrôles réussis")
        for x in rates:
            print(f"  ÉCHEC {x['controle']} ({x['detail']})")
    if args.rapport:
        Path(args.rapport).write_text(json.dumps(rapport, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Qualité : ÉCHEC, la suite du traitement doit s'arrêter" if echec else "Qualité : OK")
    return 1 if echec else 0


if __name__ == "__main__":
    sys.exit(main())
