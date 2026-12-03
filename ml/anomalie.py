"""Détection d'anomalies par Isolation Forest (M5-04, hypothèse H3).

Idée : le modèle supervisé (LightGBM) ne reconnaît que les fraudes qui ressemblent à celles du passé.
Un Isolation Forest, appris **uniquement sur des paiements légitimes**, repère ce qui ne ressemble
à rien de connu, sans avoir besoin d'étiquettes. H3 : il récupère au moins 15 % des fraudes que
LightGBM laisse passer.

Score d'anomalie ∈ [0, 1] = part des paiements légitimes d'apprentissage MOINS anormaux que ce paiement
(0,99 = plus anormal que 99 % des paiements normaux). Il se lit comme un percentile, ce qui rend le seuil
facile à expliquer : « on contrôle le 1 % le plus étrange ».
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ml.features import CATEGORIES, FEATURES

GRAINE = 42
NB_ARBRES = 200
TAILLE_ECHANTILLON_ARBRE = 256  # valeur recommandée par les auteurs d'Isolation Forest
MAX_LIGNES_APPRENTISSAGE = 300_000
SEUIL_ANOMALIE = 0.99  # « le 1 % le plus étrange »


def _numerique(x: pd.DataFrame, valeurs_manquantes: dict[str, float]) -> np.ndarray:
    """Isolation Forest veut des nombres sans trou : catégorie -> rang, vides -> médiane d'apprentissage."""
    x = x[list(FEATURES)].copy()
    x["categorie"] = pd.Categorical(x["categorie"].astype(str), categories=CATEGORIES).codes.astype(float)
    x = x.astype(float).fillna(valeurs_manquantes)
    return x.to_numpy()


class DetecteurAnomalie:
    """Isolation Forest + table de percentiles des paiements légitimes."""

    def __init__(self, foret, valeurs_manquantes: dict[str, float], reference: np.ndarray,
                 seuil: float = SEUIL_ANOMALIE):
        self.foret = foret
        self.valeurs_manquantes = valeurs_manquantes
        self.reference = np.sort(reference)  # scores bruts des légitimes d'apprentissage (croissant = plus anormal)
        self.seuil = seuil

    @classmethod
    def entrainer(cls, x_legitimes: pd.DataFrame, graine: int = GRAINE) -> DetecteurAnomalie:
        from sklearn.ensemble import IsolationForest

        if len(x_legitimes) > MAX_LIGNES_APPRENTISSAGE:
            x_legitimes = x_legitimes.sample(MAX_LIGNES_APPRENTISSAGE, random_state=graine)
        manquantes = {c: float(np.nan_to_num(x_legitimes[c].astype(float).median()))
                      for c in FEATURES if c != "categorie"}
        manquantes["categorie"] = 0.0
        x = _numerique(x_legitimes, manquantes)
        foret = IsolationForest(n_estimators=NB_ARBRES, max_samples=TAILLE_ECHANTILLON_ARBRE,
                                random_state=graine, n_jobs=-1).fit(x)
        return cls(foret, manquantes, -foret.score_samples(x))

    def score(self, x: pd.DataFrame) -> np.ndarray:
        """Score d'anomalie ∈ [0, 1] (percentile parmi les légitimes d'apprentissage)."""
        brut = -self.foret.score_samples(_numerique(x, self.valeurs_manquantes))
        return np.searchsorted(self.reference, brut, side="right") / len(self.reference)

    def alerte(self, x: pd.DataFrame) -> np.ndarray:
        return self.score(x) >= self.seuil


def evaluer_h3(y: np.ndarray, score_supervise: np.ndarray, score_anomalie: np.ndarray, montants: np.ndarray,
               seuil_supervise: float = 0.5, seuil_anomalie: float = SEUIL_ANOMALIE) -> dict:
    """H3 : part des fraudes manquées par LightGBM que l'Isolation Forest récupère, et ce que ça coûte."""
    from ml import metrics

    y = np.asarray(y).astype(bool)
    alerte_sup = score_supervise >= seuil_supervise
    alerte_ano = score_anomalie >= seuil_anomalie
    manquees = y & ~alerte_sup
    recuperees = manquees & alerte_ano
    seul = metrics.metriques(y, alerte_sup, montants)
    combine = metrics.metriques(y, alerte_sup | alerte_ano, montants)
    return {
        "fraudes_manquees_par_lightgbm": int(manquees.sum()),
        "recuperees_par_isolation_forest": int(recuperees.sum()),
        "part_recuperee": round(float(recuperees.sum() / manquees.sum()), 4) if manquees.any() else 0.0,
        "montant_recupere": round(float(montants[recuperees].sum()), 2),
        "alertes_en_plus": int((alerte_ano & ~alerte_sup).sum()),
        "pr_auc_isolation_forest_seul": metrics.pr_auc(y, score_anomalie),
        "lightgbm_seul": seul,
        "lightgbm_plus_anomalie": combine,
        "anomalie_rentable": combine["cout_total"] < seul["cout_total"],
    }
