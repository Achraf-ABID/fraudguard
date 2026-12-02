"""Métriques de détection et coût (M5).

Utilisé par la baseline et les modèles de M5, et par la page « Importer un fichier »
(POST /upload, docs/api.md § 11) : même format de sortie que l'API.

Une « alerte » = une transaction que l'on ne laisse pas passer sans contrôle
(décision 3ds ou refuser). Vocabulaire :
    vp  fraude alertée            fp  transaction légitime alertée (client gêné à tort)
    fn  fraude laissée passer     vn  transaction légitime acceptée

Coût total (fiche M5, Sprint 2) :
    Coût = Σ montants des fraudes manquées + 5 × faux positifs + 3 × alertes
Les montants Sparkov sont en dollars, les coûts unitaires en euros : on les additionne
tels quels (1 $ ≈ 1 € pour un POC), ce qui est documenté dans docs/hypotheses.md.

Seule dépendance : numpy.
"""

from __future__ import annotations

import numpy as np

COUT_FAUX_POSITIF = 5.0  # client légitime bloqué ou dérangé à tort
COUT_ALERTE = 3.0  # temps d'analyste par alerte traitée
DECISIONS_ALERTE = frozenset({"3ds", "refuser"})


def _tableaux(y, alerte, montants=None):
    y = np.asarray(y).astype(bool)
    alerte = np.asarray(alerte).astype(bool)
    if y.shape != alerte.shape:
        raise ValueError("y et alerte doivent avoir la même longueur")
    m = None if montants is None else np.asarray(montants, dtype=float)
    if m is not None and m.shape != y.shape:
        raise ValueError("montants doit avoir la même longueur que y")
    return y, alerte, m


def alertes_depuis_decisions(decisions) -> np.ndarray:
    """['accepter', '3ds', 'refuser', ...] -> booléens (True = alerte)."""
    return np.isin(np.asarray(decisions, dtype=object), list(DECISIONS_ALERTE))


def matrice_confusion(y, alerte) -> dict:
    y, alerte, _ = _tableaux(y, alerte)
    return {
        "vp": int((y & alerte).sum()),
        "fp": int((~y & alerte).sum()),
        "fn": int((y & ~alerte).sum()),
        "vn": int((~y & ~alerte).sum()),
    }


def _ratio(a: float, b: float) -> float:
    return float(a / b) if b else 0.0


def cout_total(y, alerte, montants, cout_fp: float = COUT_FAUX_POSITIF, cout_alerte: float = COUT_ALERTE) -> float:
    y, alerte, m = _tableaux(y, alerte, montants)
    fraude_manquee = m[y & ~alerte].sum()
    return round(float(fraude_manquee + cout_fp * (~y & alerte).sum() + cout_alerte * alerte.sum()), 2)


def metriques(y, alerte, montants) -> dict:
    """Format de POST /upload (« metriques »), plus les indicateurs de la roadmap."""
    y, alerte, m = _tableaux(y, alerte, montants)
    mc = matrice_confusion(y, alerte)
    montant_fraude = float(m[y].sum())
    montant_intercepte = float(m[y & alerte].sum())
    return {
        "matrice_confusion": mc,
        "precision": round(_ratio(mc["vp"], mc["vp"] + mc["fp"]), 4),
        "rappel": round(_ratio(mc["vp"], mc["vp"] + mc["fn"]), 4),
        "montant_intercepte": round(montant_intercepte, 2),
        # Indicateurs supplémentaires (KPI de la roadmap)
        "part_montant_intercepte": round(_ratio(montant_intercepte, montant_fraude), 4),
        "taux_alertes": round(_ratio(int(alerte.sum()), len(y)), 5),
        "taux_faux_positifs": round(_ratio(mc["fp"], len(y)), 5),
        "cout_total": cout_total(y, alerte, m),
    }


def pr_auc(y, score) -> float:
    """Aire sous la courbe précision-rappel (average precision, comme sklearn)."""
    y = np.asarray(y).astype(bool)
    score = np.asarray(score, dtype=float)
    if not y.any():
        return 0.0
    ordre = np.argsort(-score, kind="stable")
    y_tri, s_tri = y[ordre], score[ordre]
    # On ne coupe qu'entre deux scores différents (les ex aequo sont décidés ensemble)
    fin_groupe = np.r_[np.flatnonzero(np.diff(s_tri)), len(s_tri) - 1]
    vp = np.cumsum(y_tri)[fin_groupe]
    n = fin_groupe + 1
    precision = vp / n
    rappel = vp / y.sum()
    rappel_precedent = np.r_[0.0, rappel[:-1]]
    return round(float(np.sum((rappel - rappel_precedent) * precision)), 4)


def rappel_a_taux_alertes(y, score, taux: float = 0.01) -> float:
    """Rappel obtenu si l'on alerte les `taux` × 100 % de transactions les plus risquées."""
    y = np.asarray(y).astype(bool)
    score = np.asarray(score, dtype=float)
    k = int(np.ceil(taux * len(y)))
    if k == 0 or not y.any():
        return 0.0
    alerte = np.zeros(len(y), dtype=bool)
    alerte[np.argsort(-score, kind="stable")[:k]] = True
    return round(_ratio(int((y & alerte).sum()), int(y.sum())), 4)
