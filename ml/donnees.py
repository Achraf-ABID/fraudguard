"""Préparation du jeu Sparkov pour la data science (M5-01).

Une seule base pour tout le travail de M5 : fraudTrain.csv et fraudTest.csv réunis,
nettoyés, triés dans le temps et découpés en quatre périodes.

Pourquoi réunir les deux fichiers : les features d'une carte (moyenne sur 30 jours,
nombre de paiements sur 24 h...) ont besoin de son passé. Les premières transactions de
fraudTest (21 juin 2020) ont leur historique dans fraudTrain.

Pourquoi ne jamais mélanger au hasard : le modèle serait évalué avec des transactions
plus anciennes que celles de l'entraînement (fuite temporelle, risque n° 1 de la roadmap).

Découpage (une colonne `periode`) :

    historique    2019-01-01 -> 2019-01-31   sert seulement à amorcer les profils de carte
    entrainement  2019-02-01 -> 2019-12-31   apprentissage des modèles
    validation    2020-01-01 -> fin de fraudTrain (21/06/2020)   réglages, seuils
    rejeu         fraudTest.csv entier       période rejouée par le simulateur = test final

Minimisation (RGPD) : la base préparée ne contient ni nom, ni adresse, ni sexe, ni métier,
ni date de naissance, ni position du client, ni numéro de carte. Elle garde card_id
(même HMAC que l'ingestion, donc mêmes clés que Kafka et Redis), la tranche d'âge,
la taille de la ville et la distance client-commerçant.

Usage :
    python -m ml.donnees                  # lit data/ (ou S3 raw/sparkov/), écrit data/ml/sparkov_prepare.parquet
    python -m ml.donnees --source s3      # télécharge d'abord raw/sparkov/*.csv depuis le S3
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ingestion.transform import card_id
from oltp.clients import tranche_age

RACINE = Path(__file__).resolve().parent.parent
DOSSIER_DATA = RACINE / "data"
FICHIERS = {"train": "fraudTrain.csv", "test": "fraudTest.csv"}
SORTIE = DOSSIER_DATA / "ml" / "sparkov_prepare.parquet"
PREFIXE_S3 = "raw/sparkov/"

# Bornes du découpage (dates de début, incluses). La période « rejeu » = fraudTest.csv.
DEBUT_ENTRAINEMENT = pd.Timestamp("2019-02-01")
DEBUT_VALIDATION = pd.Timestamp("2020-01-01")
PERIODES = ("historique", "entrainement", "validation", "rejeu")

COLONNES_SPARKOV = (
    "trans_date_trans_time", "cc_num", "merchant", "category", "amt", "first", "last",
    "gender", "street", "city", "state", "zip", "lat", "long", "city_pop", "job", "dob",
    "trans_num", "unix_time", "merch_lat", "merch_long", "is_fraud",
)
TYPES = {"cc_num": str, "zip": str, "trans_num": str, "is_fraud": "int8", "city_pop": "int64"}

# Colonnes de la base préparée, dans l'ordre
COLONNES_SORTIE = (
    "transaction_id", "card_id", "event_time", "amount", "category", "merchant",
    "merch_lat", "merch_long", "distance_km", "city_pop", "taille_ville", "state",
    "tranche_age", "is_fraud", "fichier_origine", "periode",
)

# Taille de la ville du client (même découpage pour l'EDA et l'analyse d'équité)
BORNES_VILLE = (0, 10_000, 100_000, 1_000_000, np.inf)
TAILLES_VILLE = ("petite (<10k)", "moyenne (10k-100k)", "grande (100k-1M)", "metropole (>1M)")


# ---------------------------------------------------------------- lecture

def lire_csv(chemin: Path | str, origine: str) -> pd.DataFrame:
    """Lit un CSV Sparkov et ajoute la colonne fichier_origine ('train' ou 'test')."""
    df = pd.read_csv(chemin, dtype=TYPES)
    df = df.drop(columns=[c for c in df.columns if c.startswith("Unnamed")])
    manquantes = [c for c in COLONNES_SPARKOV if c not in df.columns]
    if manquantes:
        raise KeyError(f"{chemin} : colonnes Sparkov manquantes : {', '.join(manquantes)}")
    df["fichier_origine"] = origine
    return df


def telecharger_depuis_s3(dossier: Path = DOSSIER_DATA) -> None:
    """Copie raw/sparkov/*.csv du Data Lake (M3-01) dans data/, s'ils n'y sont pas déjà."""
    from batch import s3 as s3lib

    cfg = s3lib.config()
    client = s3lib.client(cfg)
    dossier.mkdir(parents=True, exist_ok=True)
    for nom in FICHIERS.values():
        cible = dossier / nom
        if cible.exists():
            print(f"déjà présent : {cible}")
            continue
        print(f"téléchargement de s3://{cfg['bucket']}/{PREFIXE_S3}{nom} ...")
        client.download_file(cfg["bucket"], PREFIXE_S3 + nom, str(cible))


# ---------------------------------------------------------------- préparation

def distance_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Haversine vectorisée : même formule et même arrondi que ingestion.transform.distance_km."""
    r = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp = p2 - p1
    dl = np.radians(np.asarray(lon2) - np.asarray(lon1))
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return np.round(2 * r * np.arcsin(np.sqrt(a)), 3)


def taille_ville(city_pop: pd.Series) -> pd.Series:
    return pd.cut(city_pop, bins=BORNES_VILLE, labels=TAILLES_VILLE, right=False).astype(str)


def affecter_periode(event_time: pd.Series, origine: pd.Series) -> pd.Series:
    periode = np.select(
        [origine.eq("test"), event_time < DEBUT_ENTRAINEMENT, event_time < DEBUT_VALIDATION],
        ["rejeu", "historique", "entrainement"],
        default="validation",
    )
    return pd.Series(periode, index=event_time.index, name="periode")


def preparer(train: pd.DataFrame, test: pd.DataFrame, sel: str) -> tuple[pd.DataFrame, dict]:
    """Réunit, nettoie, minimise, trie et découpe. Renvoie (base, rapport de contrôle)."""
    brut = pd.concat([train, test], ignore_index=True)
    rapport = {
        "lignes_train": len(train),
        "lignes_test": len(test),
        "valeurs_manquantes": int(brut[list(COLONNES_SPARKOV)].isna().sum().sum()),
    }

    doublons = brut.duplicated("trans_num", keep="first")
    rapport["doublons_trans_num"] = int(doublons.sum())
    brut = brut.loc[~doublons]

    # Une seule fiche par carte : HMAC et tranche d'âge calculés 1 fois par carte, pas par ligne
    cartes = brut.drop_duplicates("cc_num")[["cc_num", "dob"]]
    cle = dict(zip(cartes["cc_num"], (card_id(c, sel) for c in cartes["cc_num"]), strict=True))
    age = dict(zip(cartes["cc_num"], (tranche_age(d) for d in cartes["dob"]), strict=True))

    df = pd.DataFrame({
        "transaction_id": brut["trans_num"],
        "card_id": brut["cc_num"].map(cle),
        # Même convention que l'ingestion : l'heure du fichier est traitée comme UTC
        "event_time": pd.to_datetime(brut["trans_date_trans_time"], format="%Y-%m-%d %H:%M:%S"),
        "amount": brut["amt"].astype(float),
        "category": brut["category"],
        "merchant": brut["merchant"],
        "merch_lat": brut["merch_lat"],
        "merch_long": brut["merch_long"],
        "distance_km": distance_km(brut["lat"], brut["long"], brut["merch_lat"], brut["merch_long"]),
        "city_pop": brut["city_pop"],
        "taille_ville": taille_ville(brut["city_pop"]),
        "state": brut["state"],
        "tranche_age": brut["cc_num"].map(age),
        "is_fraud": brut["is_fraud"].astype("int8"),
        "fichier_origine": brut["fichier_origine"],
    })
    df["periode"] = affecter_periode(df["event_time"], df["fichier_origine"])
    df = df.sort_values(["event_time", "transaction_id"], kind="stable").reset_index(drop=True)
    for col in ("category", "state", "tranche_age", "taille_ville", "fichier_origine", "periode"):
        df[col] = df[col].astype("category")

    fin_train = df.loc[df["fichier_origine"].eq("train"), "event_time"].max()
    debut_test = df.loc[df["fichier_origine"].eq("test"), "event_time"].min()
    rapport.update({
        "lignes_finales": len(df),
        "cartes": int(df["card_id"].nunique()),
        "commercants": int(df["merchant"].nunique()),
        "fraudes": int(df["is_fraud"].sum()),
        "taux_fraude": round(float(df["is_fraud"].mean()), 5),
        "debut": str(df["event_time"].min()),
        "fin": str(df["event_time"].max()),
        "chevauchement_train_test": bool(pd.notna(fin_train) and pd.notna(debut_test) and fin_train > debut_test),
        "periodes": resume_periodes(df).to_dict(orient="index"),
    })
    return df[list(COLONNES_SORTIE)], rapport


def resume_periodes(df: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par période : dates, volume, fraudes, taux."""
    g = df.groupby("periode", observed=True)
    resume = pd.DataFrame({
        "debut": g["event_time"].min().astype(str),
        "fin": g["event_time"].max().astype(str),
        "transactions": g.size(),
        "fraudes": g["is_fraud"].sum(),
    })
    resume["taux_fraude_pct"] = (100 * resume["fraudes"] / resume["transactions"]).round(3)
    return resume.reindex([p for p in PERIODES if p in resume.index])


def charger(chemin: Path | str = SORTIE, periodes: tuple[str, ...] | None = None) -> pd.DataFrame:
    """Relit la base préparée (pour les notebooks et les autres scripts de ml/)."""
    df = pd.read_parquet(chemin)
    if periodes:
        df = df[df["periode"].isin(periodes)]
    return df


# ---------------------------------------------------------------- ligne de commande

def main(argv=None) -> int:
    from ingestion.simulator import charger_env

    p = argparse.ArgumentParser(description="Prépare Sparkov (train + test) pour M5.")
    p.add_argument("--source", choices=("local", "s3"), default="local",
                   help="local : data/*.csv ; s3 : télécharge d'abord raw/sparkov/ dans data/")
    p.add_argument("--data", type=Path, default=DOSSIER_DATA, help="dossier des CSV (défaut : data/)")
    p.add_argument("--sortie", type=Path, default=SORTIE)
    args = p.parse_args(argv)

    charger_env()
    sel = os.getenv("CARD_SALT", "")
    if not sel:
        print("CARD_SALT est vide : renseigne-le dans .env (le même que l'équipe).", file=sys.stderr)
        return 1
    if args.source == "s3":
        telecharger_depuis_s3(args.data)

    chemins = {k: args.data / v for k, v in FICHIERS.items()}
    absents = [str(c) for c in chemins.values() if not c.exists()]
    if absents:
        print(f"Fichiers introuvables : {', '.join(absents)}", file=sys.stderr)
        print("Mets fraudTrain.csv et fraudTest.csv dans data/, ou lance avec --source s3.", file=sys.stderr)
        return 1

    print("Lecture des CSV ...")
    train = lire_csv(chemins["train"], "train")
    test = lire_csv(chemins["test"], "test")
    df, rapport = preparer(train, test, sel)

    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(args.sortie, index=False)

    print(f"\nBase écrite : {args.sortie}")
    for cle in ("lignes_train", "lignes_test", "lignes_finales", "doublons_trans_num", "valeurs_manquantes",
                "cartes", "commercants", "fraudes", "taux_fraude", "debut", "fin", "chevauchement_train_test"):
        print(f"  {cle:<26} {rapport[cle]}")
    print("\nDécoupage :")
    print(resume_periodes(df).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
