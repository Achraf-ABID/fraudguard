"""Prépare les fichiers lus par Feast à partir de Gold (M3-06).

Écrit dans features/data/ (jamais dans Git) :

- profil_carte.parquet  : features 8 à 20 de gold/features_transactions, une ligne par paiement ;
- taux_marchand.parquet, taux_categorie.parquet : toutes les nuits de gold/taux_fraude_*,
  valables à partir de minuit le jour du calcul (comme dans Redis) ;
- reference.parquet : les 22 features de l'entraînement, avec commerçant et catégorie, pour
  mesurer l'écart entre l'entraînement et ce que Feast sert (features/ecart.py).

Les heures restent celles de Gold : on ajoute seulement l'étiquette UTC demandée par Feast,
sans conversion (docs/donnees.md § 5).

Usage :
    python -m features.preparer                 # Gold sur S3
    python -m features.preparer --racine lac/   # Data Lake local
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd

from ml.features import FEATURES

DONNEES = Path(os.getenv("FRAUDGUARD_FEAST_DONNEES", Path(__file__).resolve().parent / "data"))
FEATURES_CARTE = (
    "tranche_age", "nb_tx_1h", "nb_tx_24h", "montant_24h", "nb_tx_30j", "montant_moyen_30j",
    "montant_ecart_type_30j", "ratio_montant_moyenne_30j", "ecart_montant_30j", "activite_24h_vs_30j",
    "minutes_depuis_derniere_tx", "part_categorie_30j", "commercant_deja_vu_30j",
)
CLES = ["tenant_id", "transaction_id"]


def etiquette_utc(serie: pd.Series) -> pd.Series:
    """Ajoute l'étiquette UTC sans changer l'heure : 23 h reste 23 h."""
    s = pd.to_datetime(serie)
    if s.dt.tz is None:
        return s.dt.tz_localize("UTC")
    return s.dt.tz_convert("UTC")


def profil_carte(features: pd.DataFrame) -> pd.DataFrame:
    p = features[["tenant_id", "card_id", "event_time", *FEATURES_CARTE]].copy()
    p["event_time"] = etiquette_utc(p["event_time"])
    for c in FEATURES_CARTE:
        p[c] = p[c].astype("float64")
    return p.sort_values(["tenant_id", "card_id", "event_time"], kind="stable").reset_index(drop=True)


def taux(table: pd.DataFrame, cle: str, nom: str) -> pd.DataFrame:
    """Une ligne par nuit de calcul : le taux vaut à partir de minuit ce jour-là."""
    t = table[["tenant_id", cle, "taux_fraude", "date_calcul"]].rename(columns={"taux_fraude": nom})
    t["valable_des"] = pd.to_datetime(t["date_calcul"].astype(str)).dt.tz_localize("UTC")
    t[nom] = t[nom].astype("float64")
    return t.drop(columns="date_calcul").sort_values(["tenant_id", cle, "valable_des"]).reset_index(drop=True)


def reference(features: pd.DataFrame, transactions: pd.DataFrame) -> pd.DataFrame:
    """Les 22 features de l'entraînement (Gold), avec le commerçant de chaque paiement (Silver)."""
    tx = transactions[[*CLES, "merchant", "category"]].drop_duplicates(CLES)
    r = features[[*CLES, "card_id", "event_time", *FEATURES]].merge(tx, on=CLES, how="inner")
    r["event_time"] = etiquette_utc(r["event_time"])
    return r.reset_index(drop=True)


def preparer(features: pd.DataFrame, transactions: pd.DataFrame, taux_com: pd.DataFrame | None,
             taux_cat: pd.DataFrame | None, sortie: Path = DONNEES) -> dict[str, int]:
    sortie.mkdir(parents=True, exist_ok=True)
    tables = {
        "profil_carte": profil_carte(features),
        "reference": reference(features, transactions),
    }
    if taux_com is not None and not taux_com.empty:
        tables["taux_marchand"] = taux(taux_com, "merchant", "taux_fraude_commercant")
    if taux_cat is not None and not taux_cat.empty:
        tables["taux_categorie"] = taux(taux_cat, "category", "taux_fraude_categorie")
    for nom, df in tables.items():
        df.to_parquet(sortie / f"{nom}.parquet", index=False)
    return {nom: len(df) for nom, df in tables.items()}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Prépare les fichiers de Feast à partir de Gold (M3-06)")
    p.add_argument("--racine", help="dossier local du Data Lake, avec silver/ et gold/ (défaut : s3://<bucket>)")
    p.add_argument("--sortie", type=Path, default=DONNEES)
    args = p.parse_args(argv)

    from quality.controles import charger

    filesystem, racine = None, args.racine
    if not racine:
        from batch.s3 import config
        from quality.controles import systeme_fichiers

        try:
            cfg = config()
        except ValueError as e:
            print(f"Erreur : {e}", file=sys.stderr)
            return 1
        filesystem, racine = systeme_fichiers(cfg), cfg["bucket"]

    features = charger(f"{racine}/gold/features_transactions", filesystem)
    transactions = charger(f"{racine}/silver/transactions", filesystem)
    if features is None or features.empty or transactions is None:
        print("gold/features_transactions vide : lance d'abord « python -m batch.gold ».", file=sys.stderr)
        return 1
    volumes = preparer(features, transactions, charger(f"{racine}/gold/taux_fraude_commercant", filesystem),
                       charger(f"{racine}/gold/taux_fraude_categorie", filesystem), args.sortie)
    for nom, n in volumes.items():
        print(f"{nom} : {n} lignes")
    if "taux_marchand" not in volumes:
        print("(pas de taux dans Gold : les features 21 et 22 prendront la valeur par défaut 0,005)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
