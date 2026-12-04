"""Tests M5-08 : suivi de dérive avec Evidently (ml/derive.py)."""

import json

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("evidently")

from ml import derive
from ml.features import FEATURES

D = pd.Timestamp("2020-09-01")


def jeu(n, decalage=0.0, debut="2020-01-01", jours=90, graine=0, score_utile=True):
    rng = np.random.default_rng(graine)
    d = pd.DataFrame({c: rng.normal(decalage, 1, n) for c in FEATURES})
    d["categorie"] = rng.choice(["grocery_pos", "misc_net", "shopping_net"], n)
    for c in ("nuit", "commercant_deja_vu_30j"):
        d[c] = rng.integers(0, 2, n).astype(float)
    d["jour_semaine"] = rng.integers(0, 7, n).astype(float)
    d["tranche_age"] = rng.integers(0, 6, n).astype(float)
    d["is_fraud"] = (rng.random(n) < 0.05).astype(int)
    bruit = rng.random(n) * 0.2
    d["score"] = np.clip(d["is_fraud"] * 0.8 + bruit, 0, 1) if score_utile else bruit
    d["event_time"] = pd.Timestamp(debut) + pd.to_timedelta(rng.uniform(0, jours, n), unit="D")
    return d


@pytest.fixture(scope="module")
def reference():
    return jeu(3000, graine=1)


def test_donnees_stables_pas_de_derive(reference):
    r = derive.mesurer_derive(reference, jeu(3000, graine=2))
    assert r["features_derivees"] == [] and not r["derive_donnees"] and not r["derive_score"]
    assert set(r["colonnes"]) == {*FEATURES, "score"}


def test_donnees_decalees_derive_detectee(reference, tmp_path):
    html = tmp_path / "r.html"
    r = derive.mesurer_derive(reference, jeu(3000, decalage=0.8, graine=3), html)
    assert r["derive_donnees"] and r["part_features_derivees"] >= 0.5
    assert "categorie" not in r["features_derivees"]  # la catégorie n'a pas bougé
    assert r["colonnes"]["montant"]["methode"] == "wasserstein"
    assert r["colonnes"]["categorie"]["methode"] == "jensenshannon"
    assert html.exists() and html.stat().st_size > 10_000  # rapport Evidently


def test_performance_et_statut():
    y = np.array([1, 0, 0, 1, 0, 0])
    bon = derive.mesurer_performance(y, [0.9, 0.1, 0.2, 0.8, 0.1, 0.0], pr_auc_reference=0.9)
    assert bon["pr_auc"] == 1.0 and not bon["baisse"]
    mauvais = derive.mesurer_performance(y, [0.1, 0.9, 0.8, 0.2, 0.7, 0.6], pr_auc_reference=0.9)
    assert mauvais["baisse"]
    assert derive.mesurer_performance([0, 0], [0.1, 0.2], 0.9)["pr_auc"] is None  # pas de fraude : pas de mesure

    calme = {"derive_donnees": False, "derive_score": False}
    assert derive.statut(calme, bon) == "ok"
    assert derive.statut({**calme, "derive_score": True}, bon) == "a_surveiller"
    assert derive.statut({**calme, "derive_donnees": True}, bon) == "a_surveiller"
    assert derive.statut(calme, mauvais) == "alerte"  # seule une baisse de performance alerte


def test_fenetres_de_la_nuit(reference):
    courant = jeu(6000, debut="2020-06-01", jours=92, graine=4)
    courant.loc[courant.index[:50], "is_fraud"] = np.nan  # vérité pas encore connue
    res = derive.analyser_nuit(reference, 0.5, courant, D)
    t = courant["event_time"]
    recents = ((t >= D - pd.Timedelta(days=7)) & (t < D)).sum()
    etiquetes = ((t >= D - pd.Timedelta(days=60)) & (t < D - pd.Timedelta(days=30)) & courant["is_fraud"].notna()).sum()
    assert res["derive"]["lignes_courant"] == recents
    assert res["performance"]["lignes"] == etiquetes
    assert res["statut"] == "ok" and res["date_calcul"] == "2020-09-01"


def test_nuit_sans_paiement_recent(reference):
    with pytest.raises(ValueError, match="aucun paiement"):
        derive.analyser_nuit(reference, 0.5, jeu(100, debut="2019-01-01", jours=10), D)


def test_historique_et_h7(reference):
    rejeu = jeu(4000, debut="2020-06-01", jours=60, graine=5)
    h = derive.analyser_historique(reference, 0.5, rejeu)
    assert [m["mois"] for m in h["mois"]] == ["2020-06", "2020-07"]
    assert sum(m["lignes"] for m in h["mois"]) == len(rejeu)
    assert h["h7"]["validee"]  # le score sépare toujours les fraudes
    perdu = derive.analyser_historique(reference, 0.9, jeu(4000, debut="2020-06-01", jours=60, graine=6,
                                                             score_utile=False))
    assert not perdu["h7"]["validee"] and perdu["rejeu"]["statut"] == "alerte"
    texte = derive.rapport_historique(h, "test@1")
    assert "H7 validée" in texte and "| 2020-06 |" in texte


def test_lecture_de_gold(tmp_path):
    class Modele:
        class booster:
            @staticmethod
            def predict(x):
                return np.full(len(x), 0.01)

    g = jeu(200, debut="2020-08-20", jours=10, graine=7).drop(columns="score")
    g["event_date"] = g["event_time"].dt.strftime("%Y-%m-%d")
    dossier = tmp_path / "gold" / "features_transactions"
    dossier.mkdir(parents=True)
    g.to_parquet(dossier, partition_cols=["event_date"], index=False)
    lu = derive.depuis_gold(Modele(), str(tmp_path))
    assert len(lu) == 200 and (lu["score"] == 0.01).all()
    with pytest.raises(FileNotFoundError):
        derive.depuis_gold(Modele(), str(tmp_path / "vide"))


# --- de bout en bout, avec la base préparée d'un faux Sparkov et un vrai LightGBM --------------------------

def test_de_bout_en_bout(tmp_path, monkeypatch):
    lgb = pytest.importorskip("lightgbm")
    from ml import donnees
    from ml.features import calculer_features
    from ml.modele import ModeleFraudGuard, matrice
    from tests.test_ml_verifier_import import SEL, _sparkov

    train, test = _sparkov("2019-11-01", 90, "a", 1), _sparkov("2020-06-21", 75, "b", 2)
    train["fichier_origine"], test["fichier_origine"] = "train", "test"
    base, _ = donnees.preparer(train, test, SEL)
    base.to_parquet(tmp_path / "base.parquet")
    booster = lgb.train({"objective": "binary", "verbose": -1, "seed": 1, "min_data_in_leaf": 5},
                        lgb.Dataset(matrice(calculer_features(base)), base["is_fraud"].to_numpy()), num_boost_round=30)
    modele = ModeleFraudGuard(booster, "lightgbm-test@1")
    monkeypatch.setattr(donnees, "SORTIE", tmp_path / "base.parquet")
    monkeypatch.setattr(ModeleFraudGuard, "charger", classmethod(lambda cls, **_: modele))
    monkeypatch.setattr(derive, "DOSSIER_RESULTATS", tmp_path / "resultats")
    rapports = tmp_path / "rapports"

    assert derive.main(["--historique", "--tracking-uri", "x", "--rapports", str(rapports)]) == 0
    hist = json.loads((tmp_path / "resultats" / "derive.json").read_text(encoding="utf-8"))
    assert hist["version"] == "lightgbm-test@1" and len(hist["mois"]) == 4  # du 21 juin au 3 septembre
    assert (tmp_path / "resultats" / "derive.png").exists() and (rapports / "derive_rejeu.html").exists()

    suivi = f"sqlite:///{tmp_path / 'mlflow.db'}"
    assert derive.main(["--date-calcul", "2020-08-25", "--tracking-uri", suivi, "--rapports", str(rapports)]) == 0
    nuit = json.loads((rapports / "derive_2020-08-25.json").read_text(encoding="utf-8"))
    assert nuit["statut"] in {"ok", "a_surveiller", "alerte"} and nuit["derive"]["lignes_courant"] > 0

    import mlflow

    mlflow.set_tracking_uri(suivi)
    runs = mlflow.search_runs(experiment_names=[derive.EXPERIENCE])
    assert len(runs) == 1 and runs.iloc[0]["tags.date_calcul"] == "2020-08-25"
