"""Explications SHAP du modèle LightGBM (M5-04).

Les valeurs SHAP disent, pour un paiement, de combien chaque feature a poussé le score vers « fraude »
(positif) ou vers « légitime » (négatif), en log-odds. Elles sont calculées par LightGBM lui-même
(TreeSHAP exact, `pred_contrib=True`) : aucune dépendance au paquet `shap`.

- local : les 3 raisons d'une décision (ml.modele.ModeleFraudGuard.evaluer) ;
- global : quelles features comptent le plus, et dans quel sens (graphiques de ce module).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import FEATURES


def contributions(booster, x: pd.DataFrame) -> pd.DataFrame:
    """Valeurs SHAP, une colonne par feature (la colonne de biais est retirée)."""
    c = booster.predict(x, pred_contrib=True)
    return pd.DataFrame(c[:, :-1], columns=list(FEATURES), index=x.index)


def importance_shap(shap: pd.DataFrame) -> pd.DataFrame:
    """Importance globale = moyenne des |SHAP|, et sens moyen de l'effet."""
    t = pd.DataFrame({"shap_moyen_abs": shap.abs().mean(), "shap_moyen": shap.mean()})
    t["part_pct"] = (100 * t["shap_moyen_abs"] / t["shap_moyen_abs"].sum()).round(2)
    return t.sort_values("shap_moyen_abs", ascending=False).round(4)


def echantillon(y: np.ndarray, n_legitimes: int = 20_000, graine: int = 0) -> np.ndarray:
    """Indices : toutes les fraudes + un échantillon de légitimes (les graphiques restent lisibles et rapides)."""
    rng = np.random.default_rng(graine)
    fraudes = np.flatnonzero(y == 1)
    legitimes = np.flatnonzero(y == 0)
    legitimes = rng.choice(legitimes, size=min(n_legitimes, len(legitimes)), replace=False)
    return np.sort(np.r_[fraudes, legitimes])


def graphiques(shap: pd.DataFrame, x: pd.DataFrame, dossier: Path, prefixe: str = "shap", top: int = 12) -> list[Path]:
    """Deux PNG : importance globale (barres) et nuage « beeswarm » (effet selon la valeur de la feature)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    dossier.mkdir(parents=True, exist_ok=True)
    imp = importance_shap(shap).head(top)
    noms = list(imp.index)[::-1]

    # 1. barres
    fig, ax = plt.subplots(figsize=(8, 0.45 * len(noms) + 1.2))
    ax.barh(noms, imp["shap_moyen_abs"].to_numpy()[::-1], color="#3b6ea8")
    ax.set_xlabel("moyenne des |valeurs SHAP| (log-odds)")
    ax.set_title("Ce qui pèse le plus dans le score de fraude")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    barres = dossier / f"{prefixe}_importance.png"
    fig.savefig(barres, dpi=130)
    plt.close(fig)

    # 2. beeswarm : chaque point = un paiement ; couleur = valeur de la feature (rang), position = effet
    rng = np.random.default_rng(0)
    fig, ax = plt.subplots(figsize=(9, 0.5 * len(noms) + 1.5))
    for i, nom in enumerate(noms):
        s = shap[nom].to_numpy()
        v = x[nom]
        v = pd.Series(pd.Categorical(v).codes, index=v.index) if nom == "categorie" else v.astype(float)
        couleur = v.rank(pct=True).fillna(0.5).to_numpy()
        ax.scatter(s, i + rng.normal(0, 0.12, len(s)), c=couleur, cmap="coolwarm", s=3, alpha=0.5, linewidths=0)
    ax.axvline(0, color="#888", lw=0.8)
    ax.set_yticks(range(len(noms)), noms)
    ax.set_xlabel("valeur SHAP (← vers légitime · vers fraude →)")
    ax.set_title("Effet de chaque feature (bleu = valeur basse, rouge = valeur haute)")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    nuage = dossier / f"{prefixe}_nuage.png"
    fig.savefig(nuage, dpi=130)
    plt.close(fig)
    return [barres, nuage]
