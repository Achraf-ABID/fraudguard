"""Tests du choix des seuils par le coût (M5-05, H4)."""

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pandas")

from ml.seuils import (
    GRILLE,
    Couts,
    avec_anomalie,
    matrice_couts,
    optimiser,
    sensibilite,
    simuler,
)


@pytest.fixture
def jeu():
    rng = np.random.default_rng(0)
    y = rng.random(5000) < 0.02
    score = np.clip(np.where(y, rng.beta(5, 2, 5000), rng.beta(1, 8, 5000)), 0, 1)
    montants = rng.lognormal(4, 1, 5000)
    return score, y, montants


def test_matrice_egale_simulation(jeu):
    score, y, m = jeu
    mat = matrice_couts(score, y, m)
    for i, j in [(0, 0), (10, 40), (49, 84), (30, len(GRILLE)), (len(GRILLE) - 1, len(GRILLE) - 1)]:
        sr = GRILLE[j] if j < len(GRILLE) else 1.0001
        assert mat[i, j] == pytest.approx(simuler(score, y, m, GRILLE[i], sr)["cout"], abs=0.01)
    assert np.isinf(mat[50, 20])  # seuil de refus sous le seuil 3DS : interdit


def test_optimum_est_le_minimum(jeu):
    score, y, m = jeu
    o = optimiser(score, y, m)
    meilleur = min(simuler(score, y, m, s3, sr)["cout"] for s3 in GRILLE[::5] for sr in [*GRILLE[::5], 1.0001]
                   if sr >= s3)
    assert o["cout"] <= meilleur + 1e-6
    assert 0 < o["seuil_3ds"] <= o["seuil_refus"] <= 1


def test_refus_tres_cher_ne_refuse_aucun_client_legitime(jeu):
    score, y, m = jeu
    c = Couts(efficacite_3ds=1.0, refus_legitime=1e9)
    o = optimiser(score, y, m, c)
    sr = 1.0001 if o["jamais_de_refus"] else o["seuil_refus"]
    assert simuler(score, y, m, o["seuil_3ds"], sr, c)["legitimes_refuses"] == 0


def test_simulation_compte_les_zones():
    s = simuler([0.1, 0.6, 0.9, 0.95], [0, 1, 0, 1], [10, 100, 10, 200], 0.5, 0.85)
    assert (s["accepter"], s["3ds"], s["refuser"]) == (1, 1, 2)
    assert s["legitimes_refuses"] == 1 and s["fraudes_en_3ds"] == 1
    c = Couts()
    attendu = c.alerte + (1 - c.efficacite_3ds) * 100 + (c.refus_legitime + c.alerte) + c.alerte
    assert s["cout"] == pytest.approx(attendu)


def test_anomalie_remonte_au_seuil_3ds():
    servi = avec_anomalie(np.array([0.1, 0.1, 0.9]), np.array([0.995, 0.5, 0.999]), 0.99, 0.3)
    assert servi.tolist() == [0.3, 0.1, 0.9]


def test_grille_fine_sous_un_centieme():
    assert GRILLE[0] == 0.001 and 0.005 in GRILLE and 0.01 in GRILLE and GRILLE[-1] == 1.0
    assert (np.diff(GRILLE) > 0).all()


def test_sensibilite(jeu):
    t = sensibilite(*jeu, efficacites=(0.9,), refus=(10.0, 50.0))
    assert len(t) == 2 and {"seuil_3ds", "seuil_refus"} <= set(t.columns)


def test_seuils_publies_et_relus(tmp_path, monkeypatch):
    pd = pytest.importorskip("pandas")
    lgb = pytest.importorskip("lightgbm")
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    from ml.modele import ModeleFraudGuard
    from ml.seuils import publier
    from ml.train import enregistrer
    from tests.test_ml_modele import _jeu

    x, yy = _jeu(1500)
    booster = lgb.train({"objective": "binary", "verbose": -1}, lgb.Dataset(x, yy), num_boost_round=10)
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    mm = {"rappel": 0.5, "cout_total": 1.0}
    partie = {"pr_auc": 0.6, "rappel_a_1pct_alertes": 0.5, "comparaison_baseline": {"modele": mm, "baseline": mm}}
    version, _ = enregistrer(booster, {"nb_arbres": 10, "validation": partie, "rejeu": partie},
                             pd.DataFrame({"part_pct": [1.0]}, index=["montant"]), pd.DataFrame(), uri)
    publier(f"lightgbm-{version}", {"seuil_3ds": 0.12, "seuil_refus": 0.93}, False, uri)
    charge = ModeleFraudGuard.charger(tracking_uri=uri)
    assert charge.seuils_recommandes == {"seuil_3ds": 0.12, "seuil_refus": 0.93}
    assert charge.score_anomalie == 0.12 and charge.utiliser_anomalie is False
    assert charge.calibration is None  # pas encore de calibration : la simulation prend le score brut

    # M5-09 : la calibration publiée avec les seuils est relue avec le modèle
    from ml.simulation import Calibration

    calibration = Calibration((0.0, 0.5, 1.0), (0.01, 0.6))
    publier(f"lightgbm-{version}", {"seuil_3ds": 0.12, "seuil_refus": 0.93}, False, uri, calibration)
    assert ModeleFraudGuard.charger(tracking_uri=uri).calibration == calibration
