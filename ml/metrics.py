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

Coût à trois zones (M5-05, celui qui a servi à choisir les seuils) : il distingue le 3-D Secure du refus,
voir `Couts` ci-dessous. `metriques_decisions()` (M5-07, page Importer) le renvoie dans `cout_trois_zones`,
avec le détail des fraudes et des paiements légitimes par décision.

Seule dépendance : numpy.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

COUT_FAUX_POSITIF = 5.0  # client légitime bloqué ou dérangé à tort
COUT_ALERTE = 3.0  # temps d'analyste par alerte traitée
DECISIONS = ("accepter", "3ds", "refuser")
DECISIONS_ALERTE = frozenset({"3ds", "refuser"})


@dataclass(frozen=True)
class Couts:
    """Coût d'une décision à trois zones (M5-05, docs/hypotheses.md).

    | Décision  | Paiement légitime        | Fraude                                |
    |-----------|--------------------------|---------------------------------------|
    | accepter  | 0                        | montant perdu                         |
    | 3ds       | gene_3ds + alerte        | alerte + (1 - efficacite_3ds) × montant |
    | refuser   | refus_legitime + alerte  | alerte                                |
    """

    gene_3ds: float = 5.0  # client légitime dérangé par un 3-D Secure (le « faux positif » du Livrable 1)
    alerte: float = 3.0  # traitement de toute alerte (3ds ou refus)
    efficacite_3ds: float = 0.90  # part des fraudes stoppées par le 3-D Secure (HYPOTHÈSE)
    refus_legitime: float = 25.0  # vente perdue + client mécontent (HYPOTHÈSE)


COUTS = Couts()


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


def _decisions(decisions, n: int) -> np.ndarray:
    d = np.asarray(decisions, dtype=object)
    if d.shape != (n,):
        raise ValueError("decisions doit avoir la même longueur que y")
    inconnues = set(d.tolist()) - set(DECISIONS)
    if inconnues:
        raise ValueError(f"décision inconnue : {sorted(map(str, inconnues))}")
    return d


def cout_trois_zones(y, decisions, montants, couts: Couts = COUTS) -> float:
    """Coût de M5-05 : le 3-D Secure arrête `efficacite_3ds` des fraudes, un refus à tort coûte plus cher."""
    y, _, m = _tableaux(y, np.zeros(len(np.asarray(y)), dtype=bool), montants)
    d = _decisions(decisions, len(y))
    acc, tds, ref = (d == "accepter"), (d == "3ds"), (d == "refuser")
    cout = (m[acc & y].sum()
            + (tds & ~y).sum() * (couts.gene_3ds + couts.alerte)
            + (tds & y).sum() * couts.alerte + (1 - couts.efficacite_3ds) * m[tds & y].sum()
            + (ref & ~y).sum() * (couts.refus_legitime + couts.alerte)
            + (ref & y).sum() * couts.alerte)
    return round(float(cout), 2)


def metriques_decisions(y, decisions, montants, couts: Couts = COUTS) -> dict:
    """Métriques de la page Importer (POST /upload, M5-07) à partir des décisions accepter / 3ds / refuser.

    Même format que `metriques()` (une alerte = 3ds ou refuser), plus :
    - `par_decision` : pour chaque décision, nombre de fraudes, de paiements légitimes et montant fraudé ;
    - `montant_fraude` : montant total des fraudes du fichier ;
    - `cout_trois_zones` : le coût qui a servi à choisir les seuils (M5-05).
    """
    y, _, m = _tableaux(y, np.zeros(len(np.asarray(y)), dtype=bool), montants)
    d = _decisions(decisions, len(y))
    sortie = metriques(y, alertes_depuis_decisions(d), m)
    sortie["montant_fraude"] = round(float(m[y].sum()), 2)
    sortie["par_decision"] = {
        nom: {
            "fraudes": int((y & (d == nom)).sum()),
            "legitimes": int((~y & (d == nom)).sum()),
            "montant_fraude": round(float(m[y & (d == nom)].sum()), 2),
        }
        for nom in DECISIONS
    }
    sortie["cout_trois_zones"] = cout_trois_zones(y, d, m, couts)
    return sortie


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
