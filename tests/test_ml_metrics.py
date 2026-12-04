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


# --- M5-07 : métriques à partir des décisions accepter / 3ds / refuser (page Importer) ---------------

DECISIONS = ["refuser", "accepter", "3ds", "accepter", "accepter", "3ds"]  # mêmes alertes que ALERTE


def test_metriques_decisions_garde_le_format_de_metriques():
    m = metrics.metriques_decisions(Y, DECISIONS, MONTANTS)
    ancien = metrics.metriques(Y, ALERTE, MONTANTS)
    assert {k: m[k] for k in ancien} == ancien


def test_metriques_decisions_detail_par_decision():
    m = metrics.metriques_decisions(Y, DECISIONS, MONTANTS)
    assert m["par_decision"] == {
        "accepter": {"fraudes": 1, "legitimes": 2, "montant_fraude": 50.0},
        "3ds": {"fraudes": 1, "legitimes": 1, "montant_fraude": 200.0},
        "refuser": {"fraudes": 1, "legitimes": 0, "montant_fraude": 100.0},
    }
    assert m["montant_fraude"] == 350.0
    total = sum(v["fraudes"] + v["legitimes"] for v in m["par_decision"].values())
    assert total == len(Y)


def test_cout_trois_zones_a_la_main():
    # accepter : fraude 50 ; 3ds : légitime 5 + 3, fraude 3 + 10 % × 200 ; refuser : fraude 3
    assert metrics.cout_trois_zones(Y, DECISIONS, MONTANTS) == pytest.approx(50 + 8 + 23 + 3)
    c = metrics.Couts(efficacite_3ds=1.0, refus_legitime=0.0, gene_3ds=0.0, alerte=0.0)
    assert metrics.cout_trois_zones(Y, DECISIONS, MONTANTS, c) == 50.0  # seules les fraudes acceptées


def test_cout_trois_zones_egal_a_la_simulation_des_seuils():
    seuils = pytest.importorskip("ml.seuils")
    rng = np.random.default_rng(0)
    score = rng.random(500)
    y = rng.random(500) < 0.1
    montants = rng.uniform(1, 500, 500)
    s3, sr = 0.3, 0.8
    decisions = np.where(score < s3, "accepter", np.where(score < sr, "3ds", "refuser"))
    assert metrics.cout_trois_zones(y, decisions, montants) == seuils.simuler(score, y, montants, s3, sr)["cout"]


def test_metriques_decisions_fichier_vide():
    m = metrics.metriques_decisions([], [], [])
    assert m["matrice_confusion"] == {"vp": 0, "fp": 0, "fn": 0, "vn": 0}
    assert m["cout_trois_zones"] == 0.0 and m["par_decision"]["3ds"]["fraudes"] == 0


@pytest.mark.parametrize("decisions", [["accepter"] * 5, ["accepter"] * 5 + ["bloquer"]])
def test_metriques_decisions_refuse_les_entrees_incoherentes(decisions):
    with pytest.raises(ValueError):
        metrics.metriques_decisions(Y, decisions, MONTANTS)
