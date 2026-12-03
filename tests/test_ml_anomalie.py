"""Tests de M5-04 : Isolation Forest (H3), SHAP, et modèle servi avec le détecteur d'anomalie."""

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
lgb = pytest.importorskip("lightgbm")

from ml import explication
from ml.anomalie import DetecteurAnomalie, evaluer_h3
from ml.features import FEATURES
from ml.modele import SCORE_ANOMALIE, ModeleFraudGuard, matrice
from tests.test_ml_modele import PROFIL, TX, _jeu


@pytest.fixture(scope="module")
def jeu():
    x, y = _jeu(3000)
    booster = lgb.train({"objective": "binary", "verbose": -1, "seed": 1}, lgb.Dataset(x, y), num_boost_round=30)
    return x, y, booster, DetecteurAnomalie.entrainer(x[y == 0])


def test_score_anomalie_est_un_percentile(jeu):
    x, y, _, det = jeu
    s = det.score(x[y == 0])
    assert 0 <= s.min() and s.max() <= 1
    assert np.mean(s >= det.seuil) == pytest.approx(0.01, abs=0.01)  # ~1 % des normaux au-dessus du seuil


def test_paiement_aberrant_tres_anormal(jeu):
    x, _, _, det = jeu
    bizarre = x.head(1).copy()
    for c in FEATURES:
        if c != "categorie":
            bizarre[c] = 1e6
    assert det.score(bizarre)[0] >= det.seuil


def test_valeurs_manquantes_acceptees(jeu):
    x, _, _, det = jeu
    trou = x.head(3).copy()
    trou["montant_moyen_30j"] = np.nan
    assert np.isfinite(det.score(trou)).all()


def test_evaluer_h3():
    y = np.array([1, 1, 1, 0, 0])
    sup = np.array([0.9, 0.1, 0.1, 0.1, 0.1])
    ano = np.array([0.5, 0.995, 0.2, 0.999, 0.1])
    r = evaluer_h3(y, sup, ano, np.array([100.0, 200.0, 50.0, 10.0, 10.0]))
    assert r["fraudes_manquees_par_lightgbm"] == 2
    assert r["recuperees_par_isolation_forest"] == 1
    assert r["part_recuperee"] == 0.5
    assert r["alertes_en_plus"] == 2
    assert r["montant_recupere"] == 200.0


def test_shap_somme_egale_au_score(jeu):
    x, _, booster, _ = jeu
    shap = explication.contributions(booster, x.head(50))
    biais = booster.predict(x.head(50), pred_contrib=True)[:, -1]
    logit = booster.predict(x.head(50), raw_score=True)
    assert np.allclose(shap.sum(axis=1).to_numpy() + biais, logit)
    imp = explication.importance_shap(shap)
    assert imp.index[0] in {"montant", "nuit"}  # le jeu synthétique ne dépend que de ces deux features


def test_graphiques(jeu, tmp_path):
    pytest.importorskip("matplotlib")
    x, y, booster, _ = jeu
    ech = explication.echantillon(y, n_legitimes=300)
    images = explication.graphiques(explication.contributions(booster, x.iloc[ech]), x.iloc[ech], tmp_path)
    assert all(p.exists() and p.stat().st_size > 1000 for p in images)


def test_modele_releve_le_score_d_une_anomalie(jeu):
    _, _, booster, det = jeu
    det.seuil = 0.0  # tout paiement est « anormal » : on vérifie la mécanique
    actif = ModeleFraudGuard(booster, "t", det, utiliser_anomalie=True)
    score, raisons = actif.evaluer({**TX, "amount": 12.0, "event_time": 1_577_966_400_000}, PROFIL)
    assert score >= SCORE_ANOMALIE
    assert raisons[0]["feature"] == "anomalie" and len(raisons) == 3
    inactif = ModeleFraudGuard(booster, "t", det, utiliser_anomalie=False)
    assert inactif.evaluer({**TX, "amount": 12.0, "event_time": 1_577_966_400_000}, PROFIL)[0] < SCORE_ANOMALIE
    det.seuil = 0.99


def test_features_fournies_par_l_api_reutilisees(jeu):
    _, _, booster, _ = jeu
    m = ModeleFraudGuard(booster, "t")
    calculees = m.features(TX, PROFIL)
    fournies = m.features(TX, {"features": {**calculees, "montant": 1.0}})
    assert fournies["montant"] == 1.0  # pris tel quel, pas recalculé


def test_mlflow_charge_le_detecteur(jeu, tmp_path, monkeypatch):
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    from ml.train import enregistrer

    _, _, booster, det = jeu
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    m = {"rappel": 0.5, "cout_total": 1.0}
    partie = {"pr_auc": 0.6, "rappel_a_1pct_alertes": 0.5, "comparaison_baseline": {"modele": m, "baseline": m}}
    h3 = {"part_recuperee": 0.3, "lightgbm_plus_anomalie": m}
    resultats = {"nb_arbres": 30, "validation": partie, "rejeu": partie, "h3": {"validation": h3, "rejeu": h3},
                 "utiliser_anomalie": True}
    enregistrer(booster, resultats, pd.DataFrame({"part_pct": [100.0]}, index=["montant"]), pd.DataFrame(), uri,
                anomalie=det)
    charge = ModeleFraudGuard.charger(tracking_uri=uri)
    assert charge.utiliser_anomalie and charge.anomalie is not None
    x = matrice([charge.features(TX, PROFIL)])
    assert charge.anomalie.score(x)[0] == pytest.approx(det.score(x)[0])
