"""Tests M5-09 : simulation de l'effet des seuils sur le coût (ml/simulation.py)."""

import pytest

np = pytest.importorskip("numpy")

from ml import simulation
from ml.metrics import Couts
from ml.simulation import Calibration, probabilites, simuler, simuler_journal


def _jeu(n=40_000, graine=0, facteur=1.0):
    """Paiements dont la vraie probabilité de fraude est facteur × score."""
    rng = np.random.default_rng(graine)
    score = rng.beta(0.3, 12, n)
    y = (rng.random(n) < np.clip(facteur * score, 0, 1)).astype(int)
    montants = rng.lognormal(3.5, 1.0, n)
    return score, y, montants


def test_calibration_score_deja_calibre():
    score, y, _ = _jeu()
    c = Calibration.apprendre(score, y)
    assert len(c.bornes) == len(c.taux) + 1
    assert list(c.taux) == sorted(c.taux)  # un score plus haut n'est jamais moins risqué
    assert c.probabilite(score).sum() == pytest.approx(y.sum(), rel=0.05)


def test_calibration_corrige_un_score_trop_optimiste():
    score, y, _ = _jeu(facteur=0.5)  # la vraie fraude est deux fois plus rare que le score ne le dit
    c = Calibration.apprendre(score, y)
    assert c.probabilite(score).sum() == pytest.approx(y.sum(), rel=0.08)
    assert score.sum() > 1.6 * y.sum()  # le score brut, lui, se trompe


def test_calibration_aller_retour_et_erreurs():
    c = Calibration.apprendre(*_jeu(5000)[:2])
    assert Calibration.depuis_dict(c.to_dict()) == c
    with pytest.raises(ValueError):
        Calibration.depuis_dict({"bornes": [0, 1], "taux": [0.1, 0.2]})
    assert c.probabilite([-1.0, 2.0]).tolist() == [c.taux[0], c.taux[-1]]  # bornée


def test_la_verite_connue_l_emporte():
    p = probabilites([0.9, 0.9, 0.9], [1.0, 0.0, np.nan])
    assert p.tolist() == [1.0, 0.0, 0.9]


def test_avec_toute_la_verite_meme_cout_que_le_choix_des_seuils():
    seuils = pytest.importorskip("ml.seuils")
    score, y, montants = _jeu(3000)
    for s3, sr in [(0.004, 0.13), (0.05, 0.5), (0.5, 0.85)]:
        attendu = seuils.simuler(score, y, montants, s3, sr)
        r = simuler(score, montants, s3, sr, y)
        assert r["cout"] == attendu["cout"]
        assert (r["accepter"], r["3ds"], r["refus"]) == (attendu["accepter"], attendu["3ds"], attendu["refuser"])
        assert r["fraudes_manquees"] == attendu["fraudes_acceptees"]


def test_cout_attendu_a_la_main():
    # un paiement de 100 $ à 30 % de risque : accepté 30 ; en 3DS 0,7 × 8 + 0,3 × (3 + 10) ; refusé 0,7 × 28 + 0,3 × 3
    c = Couts()
    assert simuler([0.5], [100.0], 0.9, 0.95, [0.3], c)["cout"] == pytest.approx(30.0)
    assert simuler([0.5], [100.0], 0.4, 0.95, [0.3], c)["cout"] == pytest.approx(0.7 * 8 + 0.3 * 13)
    assert simuler([0.5], [100.0], 0.1, 0.4, [0.3], c)["cout"] == pytest.approx(0.7 * 28 + 0.3 * 3)


def test_reponse_de_l_api():
    decisions = [{"transaction_id": "a", "score": 0.9, "amount": 50.0},
                 {"transaction_id": "b", "score": 0.3, "amount": 20.0},
                 {"transaction_id": "c", "score": 0.01, "amount": 500.0},
                 {"transaction_id": "d", "score": None, "amount": 1.0}]  # sans score : ignoré
    statuts = {"a": "confirmee", "b": "fausse_alerte", "c": "ouverte"}
    r = simuler_journal(decisions, statuts, {"seuil_3ds": 0.2, "seuil_refus": 0.8},
                        {"seuil_3ds": 0.005, "seuil_refus": 0.5})
    assert r["transactions"] == 3 and r["verite_connue"] == 2 and r["methode"] == "score brut"
    assert r["avant"] == {"refus": 1, "3ds": 1, "fraudes_manquees": 0.0}  # c : 1 % de 1 fraude attendue → 0,0
    assert r["apres"] == {"refus": 1, "3ds": 2, "fraudes_manquees": 0.0}
    assert set(r["cout_estime"]) == {"avant", "apres"}
    cal = simuler_journal(decisions, statuts, {"seuil_3ds": 0.2, "seuil_refus": 0.8},
                          {"seuil_3ds": 0.005, "seuil_refus": 0.5}, Calibration((0.0, 1.0), (0.5,)))
    assert cal["methode"] == "score calibré"
    assert cal["avant"]["fraudes_manquees"] == 0.5  # c : risque calibré 50 %


def test_controle_la_methode_provisoire_ne_voit_pas_les_fraudes_rattrapees():
    score, y, montants = _jeu(60_000, graine=3)
    jours = [(f"j{i}", score[i::40], y[i::40], montants[i::40]) for i in range(40)]
    c = Calibration.apprendre(*_jeu(60_000, graine=4)[:2])
    res = simulation.controler(jours, (0.5, 0.9), c, {"plus strict": (0.2, 0.6)})
    assert res["jours"] == 40 and res["semaines"] == 6
    assert res["reel"]["plus strict"] < 0  # baisser les seuils fait gagner de l'argent ici
    aucune = res["cas"]["aucune alerte traitée"]
    assert aucune[simulation.M509]["reglages"]["plus strict"]["simule"] < 0
    assert aucune[simulation.PROVISOIRE]["reglages"]["plus strict"]["simule"] > 0  # elle conseille l'inverse
    assert aucune[simulation.M509]["reglages"]["plus strict"]["bon_sens_total"]
    assert not aucune[simulation.PROVISOIRE]["reglages"]["plus strict"]["bon_sens_total"]
    assert aucune[simulation.M509]["bons_totaux"] == 1 and aucune[simulation.PROVISOIRE]["bons_totaux"] == 0
    # toute la vérité des alertes : M5-09 garde l'avantage, la provisoire ne voit toujours pas les fraudes acceptées
    toutes = res["cas"]["toutes traitées"]
    assert toutes[simulation.M509]["reglages"]["plus strict"]["erreur_relative"] <= (
        toutes[simulation.PROVISOIRE]["reglages"]["plus strict"]["erreur_relative"])

    complet = {"version": "test@1", "avant": (0.5, 0.9), "controle": res,
               "calibration_rejeu": [{"mois": "2020-07", "paiements": 10, "fraudes": 2, "calibre": 2.1, "brut": 3.0}]}
    complet["conclusion"] = simulation.conclusion(complet)
    texte = simulation.rapport(complet)
    assert "| aucune alerte traitée |" in texte and "## Conclusion" in texte and "**réel**" in texte


def test_de_bout_en_bout(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    lgb = pytest.importorskip("lightgbm")
    import json

    from ml import donnees
    from ml.features import calculer_features
    from ml.modele import ModeleFraudGuard, matrice
    from tests.test_ml_verifier_import import SEL, _sparkov

    train, test = _sparkov("2019-11-01", 240, "a", 1), _sparkov("2020-06-21", 20, "b", 2)
    train["fichier_origine"], test["fichier_origine"] = "train", "test"
    base, _ = donnees.preparer(train, test, SEL)
    base.to_parquet(tmp_path / "base.parquet")
    booster = lgb.train({"objective": "binary", "verbose": -1, "seed": 1, "min_data_in_leaf": 5},
                        lgb.Dataset(matrice(calculer_features(base)), base["is_fraud"].to_numpy()), num_boost_round=20)
    modele = ModeleFraudGuard(booster, "lightgbm-test@1", seuils_recommandes={"seuil_3ds": 0.004, "seuil_refus": 0.13})
    monkeypatch.setattr(donnees, "SORTIE", tmp_path / "base.parquet")
    monkeypatch.setattr(ModeleFraudGuard, "charger", classmethod(lambda cls, **_: modele))
    sortie = tmp_path / "simulation.md"
    assert simulation.main(["--tracking-uri", "x", "--sortie", str(sortie)]) == 0
    res = json.loads(sortie.with_suffix(".json").read_text(encoding="utf-8"))
    assert res["controle"]["jours"] == 20 and res["avant"] == [0.004, 0.13]
    assert set(res["controle"]["reel"]) == set(simulation.PAIRES)
    assert set(res["controle"]["cas"]) == set(simulation.TRAITEES)
    assert "## Conclusion" in sortie.read_text(encoding="utf-8")
