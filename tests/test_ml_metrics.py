"""Tests des métriques de M5 (utilisées aussi par POST /upload)."""

import pytest

np = pytest.importorskip("numpy")

from ml import metrics

Y = [1, 1, 0, 0, 0, 1]
ALERTE = [1, 0, 1, 0, 0, 1]
MONTANTS = [100.0, 50.0, 10.0, 10.0, 10.0, 200.0]


def test_matrice_confusion():
    assert metrics.matrice_confusion(Y, ALERTE) == {"vp": 2, "fp": 1, "fn": 1, "vn": 2}


def test_metriques_format_api():
    m = metrics.metriques(Y, ALERTE, MONTANTS)
    assert {"matrice_confusion", "precision", "rappel", "montant_intercepte"} <= set(m)
    assert m["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["rappel"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["montant_intercepte"] == 300.0
    assert m["part_montant_intercepte"] == pytest.approx(300 / 350, abs=1e-4)


def test_cout_total():
    # fraude manquée 50 + 5 × 1 faux positif + 3 × 3 alertes
    assert metrics.cout_total(Y, ALERTE, MONTANTS) == 64.0


def test_alertes_depuis_decisions():
    assert metrics.alertes_depuis_decisions(["accepter", "3ds", "refuser"]).tolist() == [False, True, True]


def test_pr_auc_parfaite_et_aleatoire():
    assert metrics.pr_auc([0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9]) == 1.0
    assert metrics.pr_auc([0, 1, 0, 1], [0.5, 0.5, 0.5, 0.5]) == 0.5


def test_pr_auc_comme_sklearn():
    sklearn = pytest.importorskip("sklearn.metrics")
    rng = np.random.default_rng(0)
    y = rng.random(500) < 0.1
    score = y * 0.3 + rng.random(500)
    assert metrics.pr_auc(y, score) == pytest.approx(sklearn.average_precision_score(y, score), abs=1e-4)


def test_rappel_a_taux_alertes():
    y = [0] * 98 + [1, 1]
    score = list(range(100))  # les 2 fraudes ont les plus hauts scores
    assert metrics.rappel_a_taux_alertes(y, score, 0.01) == 0.5
    assert metrics.rappel_a_taux_alertes(y, score, 0.02) == 1.0


def test_longueurs_differentes():
    with pytest.raises(ValueError):
        metrics.matrice_confusion([1, 0], [1])
