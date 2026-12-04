"""Tests du modèle v0 (M5-03) : interface de l'API, raisons, registre MLflow et règle du champion."""

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
lgb = pytest.importorskip("lightgbm")

from ml.features import FEATURES
from ml.modele import ModeleFraudGuard, matrice

TX = {
    "transaction_id": "t-1", "card_id": "c-1", "event_time": 1_577_923_200_000,  # 2020-01-02 00:00 UTC
    "amount": 950.0, "category": "shopping_net", "merchant": "fraud_Kirlin", "merch_lat": 36.0,
    "merch_long": -81.0, "distance_km": 80.0, "city_pop": 3495,
}
PROFIL = {
    "statut": "active",
    "tranche_age": "50-59",
    "historique": [
        {"event_time": "2020-01-01 10:00:00", "montant": 20.0, "categorie": "grocery_pos", "commercant": "M1"},
        {"event_time": "2020-01-01 18:00:00", "montant": 35.0, "categorie": "gas_transport", "commercant": "M2"},
    ],
}


def _jeu(n=4000, graine=0):
    """Jeu synthétique : la fraude = gros montant de nuit."""
    rng = np.random.default_rng(graine)
    x = pd.DataFrame({c: rng.random(n) for c in FEATURES})
    x["categorie"] = rng.choice(["home", "shopping_net", "grocery_pos"], n)
    x["montant"] = rng.lognormal(3.5, 1, n)
    x["nuit"] = (rng.random(n) < 0.25).astype(float)
    y = ((x["montant"] > 150) & (x["nuit"] == 1)).astype(int).to_numpy()
    return matrice(x), y


@pytest.fixture(scope="module")
def booster():
    x, y = _jeu()
    return lgb.train({"objective": "binary", "verbose": -1, "seed": 1}, lgb.Dataset(x, y), num_boost_round=40)


def test_interface_api(booster):
    modele = ModeleFraudGuard(booster, "lightgbm-test")
    score, raisons = modele.evaluer(TX, PROFIL)
    assert 0.0 <= score <= 1.0
    assert len(raisons) == 3
    assert {"feature", "impact", "libelle"} == set(raisons[0])
    assert raisons[0]["impact"] >= raisons[1]["impact"] >= raisons[2]["impact"]
    assert modele.version == "lightgbm-test"


def test_features_construites_depuis_le_profil(booster):
    v = ModeleFraudGuard(booster, "t").features(TX, PROFIL)
    assert v["nb_tx_24h"] == 2
    assert v["montant_moyen_30j"] == pytest.approx(27.5)
    assert v["nuit"] == 1  # 00 h
    assert v["tranche_age"] == 3
    sans = ModeleFraudGuard(booster, "t").features(TX, None)
    assert sans["nb_tx_30j"] == 0 and np.isnan(sans["montant_moyen_30j"])


def test_fraude_evidente_mieux_notee(booster):
    modele = ModeleFraudGuard(booster, "t")
    risque, _ = modele.evaluer(TX, PROFIL)
    calme, _ = modele.evaluer({**TX, "amount": 12.0, "event_time": 1_577_966_400_000}, PROFIL)  # 12 h, 12 $
    assert risque > calme


def test_depuis_fichier(booster, tmp_path):
    chemin = tmp_path / "modele.txt"
    booster.save_model(str(chemin))
    a = ModeleFraudGuard(booster, "t").evaluer(TX, PROFIL)
    b = ModeleFraudGuard.depuis_fichier(chemin).evaluer(TX, PROFIL)
    assert a[0] == pytest.approx(b[0])


def test_branche_dans_l_api(booster):
    decision = pytest.importorskip("api.decision")
    schemas = pytest.importorskip("api.schemas")
    from api.cartes import EtatCartesMemoire

    cartes = EtatCartesMemoire()
    cartes.definir("banque-demo", "c-1", **PROFIL)
    r = decision.decider(schemas.Transaction(**TX), "banque-demo", cartes, ModeleFraudGuard(booster, "lightgbm-t"),
                         decision.seuils_par_defaut())
    assert r["model_version"] == "lightgbm-t"
    assert r["decision"] in {"accepter", "3ds", "refuser"}
    assert len(r["raisons"]) == 3


def test_registre_mlflow_et_champion(booster, tmp_path, monkeypatch):
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    from ml.train import enregistrer

    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    imp = pd.DataFrame({"part_pct": [100.0]}, index=["montant"])

    def resultats(pr_auc):
        return {"nb_arbres": 40, "validation": _faux(pr_auc), "rejeu": _faux(pr_auc)}

    _, champion1 = enregistrer(booster, resultats(0.60), imp, pd.DataFrame(), uri)
    _, champion2 = enregistrer(booster, resultats(0.40), imp, pd.DataFrame(), uri)  # moins bon
    _, champion3 = enregistrer(booster, resultats(0.70), imp, pd.DataFrame(), uri)  # meilleur
    assert (champion1, champion2, champion3) == (True, False, True)

    charge = ModeleFraudGuard.charger(tracking_uri=uri)
    assert charge.version == "lightgbm-fraudguard@3"
    assert charge.evaluer(TX, PROFIL)[0] == pytest.approx(ModeleFraudGuard(booster, "t").evaluer(TX, PROFIL)[0])


def _faux(pr_auc):
    m = {"rappel": 0.5, "cout_total": 1.0}
    return {"pr_auc": pr_auc, "rappel_a_1pct_alertes": 0.5,
            "comparaison_baseline": {"modele": m, "baseline": m}}


def test_libelle_de_chaque_feature():
    """Régression : la catégorie (un texte) faisait planter le libellé quand elle était parmi les 3 raisons."""
    from ml.modele import _libelle

    valeurs = ModeleFraudGuard(None, "t").features(TX, PROFIL)
    for f in FEATURES:
        texte = _libelle(f, valeurs[f])
        assert isinstance(texte, str) and texte
    assert _libelle("categorie", "shopping_net") == "Catégorie shopping_net"
    assert _libelle("montant", float("nan")) == "Montant de ? $"
    assert _libelle("montant", 950.0) == "Montant de 950 $"


def test_raisons_quand_la_categorie_pese_le_plus():
    x = pd.DataFrame({c: np.zeros(600) for c in FEATURES})
    x["categorie"] = ["shopping_net", "home"] * 300
    y = (x["categorie"] == "shopping_net").astype(int).to_numpy()
    booster = lgb.train({"objective": "binary", "verbose": -1, "min_data_in_leaf": 5}, lgb.Dataset(matrice(x), y),
                        num_boost_round=10)
    _, raisons = ModeleFraudGuard(booster, "t").evaluer(TX, PROFIL)  # TX est en shopping_net
    assert raisons[0]["feature"] == "categorie"
    assert raisons[0]["libelle"] == "Catégorie shopping_net"
