"""Baseline : 5 règles métier, mesurées (M5-01).

C'est le point de comparaison de H2 (« un modèle supervisé bat les règles actuelles »).
Chaque règle n'utilise que le passé de la carte (point-in-time) : aucune information
postérieure à la transaction, et jamais l'étiquette is_fraud.

    R1 montant_nuit         montant ≥ 300 entre 22 h et 3 h 59
    R2 rafale               ≥ 5 paiements de la carte en 10 minutes (celui-ci compris)
    R3 voyage_impossible    vitesse implicite depuis le paiement précédent > 900 km/h
    R4 montant_anormal      montant ≥ 5 × moyenne des 30 derniers jours (≥ 5 paiements passés)
    R5 gros_achat_en_ligne  catégorie shopping_net ou misc_net et montant ≥ 500

Alerte = au moins une règle déclenchée. Score de la baseline = nombre de règles déclenchées
(0 à 5), utilisé pour la PR-AUC et le rappel à 1 % d'alertes.

Usage :
    python -m ml.baseline                       # périodes validation et rejeu
    python -m ml.baseline --periodes rejeu
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ml import metrics
from ml.donnees import SORTIE, charger

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"

SEUIL_MONTANT_NUIT = 300.0
HEURES_NUIT = (22, 23, 0, 1, 2, 3)
SEUIL_RAFALE = 5
FENETRE_RAFALE = pd.Timedelta(minutes=10)
SEUIL_VITESSE_KMH = 900.0
FACTEUR_MONTANT = 5.0
MIN_HISTORIQUE_30J = 5
FENETRE_PROFIL = pd.Timedelta(days=30)
CATEGORIES_EN_LIGNE = ("shopping_net", "misc_net")
SEUIL_EN_LIGNE = 500.0

REGLES = ("montant_nuit", "rafale", "voyage_impossible", "montant_anormal", "gros_achat_en_ligne")


def _haversine(lat1, lon1, lat2, lon2) -> np.ndarray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def signaux(df: pd.DataFrame) -> pd.DataFrame:
    """Signaux point-in-time par carte, alignés sur l'index de df.

    Astuce : on trie par (carte, temps) et on fabrique une clé numérique
    carte × grand décalage + temps ; une recherche dichotomique (searchsorted) sur cette clé
    donne, pour chaque paiement, le début de sa fenêtre sans jamais sortir de sa carte.
    """
    colonnes = ["nb_tx_10min", "nb_tx_30j", "montant_moyen_30j", "vitesse_kmh"]
    if df.empty:
        return pd.DataFrame(columns=colonnes, index=df.index, dtype=float)
    tri = df.sort_values(["card_id", "event_time"], kind="stable")
    carte = pd.factorize(tri["card_id"])[0].astype(np.int64)
    # Temps en secondes (résolution de Sparkov) : la clé tient largement dans un int64
    t = tri["event_time"].to_numpy("datetime64[s]").astype(np.int64)
    t = t - t.min() if len(t) else t
    fenetre_max = int(max(FENETRE_RAFALE, FENETRE_PROFIL).total_seconds())
    decalage = np.int64((int(t.max()) if len(t) else 0) + fenetre_max + 1)  # > étendue de temps + fenêtre
    cle = carte * decalage + t
    rang = np.arange(len(tri))

    # R2 : nombre de paiements dans ]t - 10 min, t]
    debut_10 = np.searchsorted(cle, cle - int(FENETRE_RAFALE.total_seconds()), side="right")
    nb_10min = rang - debut_10 + 1

    # R4 : moyenne des montants des 30 jours précédents (paiement courant exclu)
    montants = tri["amount"].to_numpy(float)
    cumul = np.r_[0.0, np.cumsum(montants)]
    debut_30 = np.searchsorted(cle, cle - int(FENETRE_PROFIL.total_seconds()), side="left")
    nb_30j = rang - debut_30
    with np.errstate(invalid="ignore", divide="ignore"):
        moyenne_30j = np.where(nb_30j > 0, (cumul[rang] - cumul[debut_30]) / nb_30j, np.nan)

    # R3 : vitesse implicite depuis le paiement précédent de la même carte
    meme_carte = np.r_[False, carte[1:] == carte[:-1]]
    lat, lon = tri["merch_lat"].to_numpy(float), tri["merch_long"].to_numpy(float)
    dist = _haversine(np.r_[lat[0], lat[:-1]], np.r_[lon[0], lon[:-1]], lat, lon)
    heures = np.maximum(np.diff(t, prepend=t[:1]) / 3600, 1 / 60)  # au moins 1 minute
    vitesse = np.where(meme_carte, dist / heures, 0.0)

    sortie = pd.DataFrame(
        {"nb_tx_10min": nb_10min, "nb_tx_30j": nb_30j, "montant_moyen_30j": moyenne_30j, "vitesse_kmh": vitesse},
        index=tri.index,
    )
    return sortie.reindex(df.index)


def appliquer_regles(df: pd.DataFrame, sig: pd.DataFrame | None = None) -> pd.DataFrame:
    """Une colonne booléenne par règle, plus `alerte` et `score` (nombre de règles)."""
    sig = signaux(df) if sig is None else sig
    heure = df["event_time"].dt.hour
    r = pd.DataFrame(index=df.index)
    r["montant_nuit"] = (df["amount"] >= SEUIL_MONTANT_NUIT) & heure.isin(HEURES_NUIT)
    r["rafale"] = sig["nb_tx_10min"] >= SEUIL_RAFALE
    r["voyage_impossible"] = sig["vitesse_kmh"] > SEUIL_VITESSE_KMH
    r["montant_anormal"] = (sig["nb_tx_30j"] >= MIN_HISTORIQUE_30J) & (
        df["amount"] >= FACTEUR_MONTANT * sig["montant_moyen_30j"]
    )
    r["gros_achat_en_ligne"] = df["category"].astype(str).isin(CATEGORIES_EN_LIGNE) & (df["amount"] >= SEUIL_EN_LIGNE)
    r["score"] = r[list(REGLES)].sum(axis=1)
    r["alerte"] = r["score"] > 0
    return r


def evaluer(df: pd.DataFrame, regles: pd.DataFrame) -> dict:
    """Métriques globales et par règle sur un sous-ensemble (une période)."""
    y, montants = df["is_fraud"].to_numpy(), df["amount"].to_numpy()
    resultat = {
        "transactions": len(df),
        "fraudes": int(y.sum()),
        "global": metrics.metriques(y, regles["alerte"], montants),
        "pr_auc": metrics.pr_auc(y, regles["score"]),
        "rappel_a_1pct_alertes": metrics.rappel_a_taux_alertes(y, regles["score"], 0.01),
        "cout_sans_detection": metrics.cout_total(y, np.zeros(len(y), bool), montants),
        "par_regle": {},
    }
    for nom in REGLES:
        m = metrics.metriques(y, regles[nom], montants)
        resultat["par_regle"][nom] = {
            "alertes": int(regles[nom].sum()),
            "vp": m["matrice_confusion"]["vp"],
            "precision": m["precision"],
            "rappel": m["rappel"],
        }
    return resultat


def tableau_markdown(nom_periode: str, res: dict) -> str:
    g = res["global"]
    lignes = [
        f"### Baseline — période {nom_periode} ({res['transactions']:,} transactions, {res['fraudes']:,} fraudes)",
        "",
        "| Règle | Alertes | Fraudes détectées | Précision | Rappel |",
        "|---|---:|---:|---:|---:|",
    ]
    for nom, r in res["par_regle"].items():
        lignes.append(f"| {nom} | {r['alertes']:,} | {r['vp']:,} | {r['precision']:.1%} | {r['rappel']:.1%} |")
    mc = g["matrice_confusion"]
    lignes.append(f"| **5 règles (au moins une)** | **{mc['vp'] + mc['fp']:,}** | **{mc['vp']:,}** | "
                  f"**{g['precision']:.1%}** | **{g['rappel']:.1%}** |")
    lignes += [
        "",
        f"- Taux d'alertes : {g['taux_alertes']:.2%} · faux positifs : {g['taux_faux_positifs']:.2%} des transactions",
        f"- Montant frauduleux intercepté : {g['montant_intercepte']:,.0f} ({g['part_montant_intercepte']:.1%})",
        f"- PR-AUC (score = nb de règles) : {res['pr_auc']:.4f} · rappel à 1 % d'alertes : {res['rappel_a_1pct_alertes']:.1%}",
        f"- Coût total : {g['cout_total']:,.0f} (sans aucune détection : {res['cout_sans_detection']:,.0f})",
    ]
    return "\n".join(lignes)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Mesure la baseline à 5 règles.")
    p.add_argument("--base", type=Path, default=SORTIE, help="base préparée par python -m ml.donnees")
    p.add_argument("--periodes", nargs="+", default=["validation", "rejeu"])
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / "baseline.json")
    args = p.parse_args(argv)

    if not args.base.exists():
        print(f"{args.base} introuvable : lance d'abord « python -m ml.donnees ».", file=sys.stderr)
        return 1

    df = charger(args.base)
    # Les signaux sont calculés sur TOUTE la base (le passé de chaque carte), puis on évalue par période
    regles = appliquer_regles(df)
    resultats = {}
    for periode in args.periodes:
        masque = df["periode"].eq(periode).to_numpy()
        resultats[periode] = evaluer(df[masque], regles[masque])
        print(tableau_markdown(periode, resultats[periode]), end="\n\n")

    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(json.dumps(resultats, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Résultats : {args.sortie}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
