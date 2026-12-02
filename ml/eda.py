"""Tableaux de l'analyse exploratoire (M5-01), réutilisés par ml/notebooks/01_eda.ipynb.

Chaque fonction renvoie un DataFrame : le notebook les affiche et les trace,
`python -m ml.eda` les écrit dans ml/resultats/eda.md (chiffres agrégés, sans donnée personnelle).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ml.donnees import SORTIE, charger, resume_periodes

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
BORNES_MONTANT = (0, 10, 50, 100, 200, 300, 500, 1000, 2000, np.inf)
BORNES_DISTANCE = (0, 25, 50, 75, 100, 125, np.inf)
JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def taux_par(df: pd.DataFrame, colonne: str | pd.Series, nom: str | None = None) -> pd.DataFrame:
    """Volume, fraudes, taux de fraude et part des fraudes par modalité."""
    cle = df[colonne] if isinstance(colonne, str) else colonne
    g = df.groupby(cle, observed=True)["is_fraud"]
    t = pd.DataFrame({"transactions": g.size(), "fraudes": g.sum()})
    t["taux_fraude_pct"] = (100 * t["fraudes"] / t["transactions"]).round(3)
    t["part_des_fraudes_pct"] = (100 * t["fraudes"] / max(int(t["fraudes"].sum()), 1)).round(2)
    t.index.name = nom or (colonne if isinstance(colonne, str) else cle.name)
    return t


def par_categorie(df):
    return taux_par(df, "category").sort_values("taux_fraude_pct", ascending=False)


def par_heure(df):
    return taux_par(df, df["event_time"].dt.hour.rename("heure"))


def par_jour(df):
    jour = pd.Categorical(df["event_time"].dt.dayofweek.map(dict(enumerate(JOURS))), categories=JOURS, ordered=True)
    return taux_par(df, pd.Series(jour, index=df.index, name="jour"))


def par_mois(df):
    return taux_par(df, df["event_time"].dt.to_period("M").astype(str).rename("mois"))


def par_montant(df):
    return taux_par(df, pd.cut(df["amount"], BORNES_MONTANT, right=False).rename("tranche_montant"))


def par_distance(df):
    return taux_par(df, pd.cut(df["distance_km"], BORNES_DISTANCE, right=False).rename("distance_km"))


def par_etat(df, minimum: int = 5_000):
    """Taux par État, seulement pour les États assez représentés (taux instables sinon)."""
    t = taux_par(df, "state")
    return t[t["transactions"] >= minimum].sort_values("taux_fraude_pct", ascending=False)


def par_tranche_age(df):
    return taux_par(df, "tranche_age")


def par_taille_ville(df):
    return taux_par(df, "taille_ville")


def montants_compares(df) -> pd.DataFrame:
    """Distribution des montants : fraudes contre transactions légitimes."""
    d = df.groupby(df["is_fraud"].map({0: "legitime", 1: "fraude"}))["amount"].describe(
        percentiles=[0.25, 0.5, 0.75, 0.95, 0.99]).round(2)
    d["count"] = d["count"].astype(int)
    return d


def episodes_de_fraude(df) -> pd.DataFrame:
    """Comment la fraude se présente par carte : nombre de fraudes, durée de l'épisode, montant.

    Sert à choisir les fenêtres de vélocité (10 min, 1 h, 24 h ?) de M5-02.
    """
    f = df[df["is_fraud"].eq(1)]
    if f.empty:
        return pd.DataFrame()
    g = f.groupby("card_id")
    ep = pd.DataFrame({
        "nb_fraudes": g.size(),
        "duree_heures": (g["event_time"].max() - g["event_time"].min()).dt.total_seconds() / 3600,
        "montant_total": g["amount"].sum(),
    })
    resume = ep.describe(percentiles=[0.25, 0.5, 0.75, 0.9]).round(2)
    resume.loc["cartes_fraudees"] = len(ep)
    resume.loc["part_cartes_fraudees_pct"] = round(100 * len(ep) / df["card_id"].nunique(), 2)
    return resume


def ecart_entre_paiements(df) -> pd.DataFrame:
    """Temps (minutes) depuis le paiement précédent de la même carte, fraude contre légitime."""
    tri = df.sort_values(["card_id", "event_time"])
    ecart = tri.groupby("card_id", observed=True)["event_time"].diff().dt.total_seconds() / 60
    lab = tri["is_fraud"].map({0: "legitime", 1: "fraude"})
    d = ecart.groupby(lab).describe(percentiles=[0.1, 0.25, 0.5, 0.75]).round(1)
    d["count"] = d["count"].astype(int)
    return d


TABLEAUX = {
    "Périodes du découpage": resume_periodes,
    "Montants : fraude contre légitime": montants_compares,
    "Par catégorie": par_categorie,
    "Par heure (heure du fichier, traitée comme UTC)": par_heure,
    "Par jour de la semaine": par_jour,
    "Par mois": par_mois,
    "Par tranche de montant": par_montant,
    "Par distance client-commerçant": par_distance,
    "Par tranche d'âge": par_tranche_age,
    "Par taille de ville": par_taille_ville,
    "Par État (≥ 5 000 transactions)": par_etat,
    "Épisodes de fraude par carte": episodes_de_fraude,
    "Minutes depuis le paiement précédent": ecart_entre_paiements,
}


def rapport_markdown(df: pd.DataFrame) -> str:
    lignes = [
        "# EDA Sparkov — chiffres (généré par `python -m ml.eda`)",
        "",
        (
            f"{len(df):,} transactions, {int(df['is_fraud'].sum()):,} fraudes "
            f"({100 * df['is_fraud'].mean():.3f} %), {df['card_id'].nunique():,} cartes, "
            f"{df['merchant'].nunique():,} commerçants, du {df['event_time'].min()} au {df['event_time'].max()}."
        ),
    ]
    for titre, fonction in TABLEAUX.items():
        lignes += ["", f"## {titre}", "", fonction(df).astype(object).to_markdown()]  # object : pas de 1.3e+06
    return "\n".join(lignes) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Chiffres de l'EDA Sparkov.")
    p.add_argument("--base", type=Path, default=SORTIE)
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / "eda.md")
    args = p.parse_args(argv)
    if not args.base.exists():
        print(f"{args.base} introuvable : lance d'abord « python -m ml.donnees ».", file=sys.stderr)
        return 1
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(rapport_markdown(charger(args.base)), encoding="utf-8")
    print(f"Rapport écrit : {args.sortie}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
