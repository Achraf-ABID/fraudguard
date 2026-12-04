"""Tests M2-07 : le modèle LightGBM de M5 servi par /score (api/modele_service.py).

« Terminé quand : réponse = décision, score, 3 raisons, version ».
"""

import statistics
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_api_score import KEY, jeton

from api import auth
from api.cartes import EtatCartesMemoire
from api.decision import decider, seuils_par_defaut
from api.main import app
from api.modele_service import ModeleServi, charger_modele
from api.regles import ModeleRegles
from api.schemas import Transaction
from ml.features import FEATURES
from ml.modele import ModeleFraudGuard, matrice

T0 = 1_577_923_200_000  # 2020-01-02 00:00 UTC
VARIABLES = ("FRAUDGUARD_MODELE", "MODELE_FICHIER", "MLFLOW_TRACKING_URI", "MODELE_URI",
             "REDIS_URL", "MONGO_URL", "POSTGRES_HOST")


def tx(i=1, card="c-1", t=T0, montant=950.0, cat="shopping_net", com="fraud_Kirlin") -> Transaction:
    return Transaction(transaction_id=f"t-{i:04d}", card_id=card, event_time=t, amount=montant, category=cat,
                       merchant=com, merch_lat=36.0, merch_long=-81.0, distance_km=80.0, city_pop=3495)


@pytest.fixture(scope="module")
def booster():
    """Jeu synthétique : la fraude = gros montant de nuit sur une carte très active."""
    rng = np.random.default_rng(0)
    n = 4000
    x = pd.DataFrame({c: rng.random(n) for c in FEATURES})
    x["categorie"] = rng.choice(["home", "shopping_net", "grocery_pos"], n)
    x["montant"] = rng.lognormal(3.5, 1, n)
    x["nuit"] = (rng.random(n) < 0.25).astype(float)
    x["nb_tx_24h"] = rng.integers(0, 10, n).astype(float)
    y = ((x["montant"] > 150) & (x["nuit"] == 1) & (x["nb_tx_24h"] >= 3)).astype(int).to_numpy()
    return lgb.train({"objective": "binary", "verbose": -1, "seed": 1}, lgb.Dataset(matrice(x), y), 40)


@pytest.fixture
def fichier(booster, tmp_path):
    chemin = tmp_path / "modele_v0.txt"
    booster.save_model(str(chemin))
    return str(chemin)


@pytest.fixture(autouse=True)
def env_propre(monkeypatch):
    for v in VARIABLES:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    yield
    app.state.modele = ModeleRegles()
    app.state.modele_etat = {"source": "regles", "secours": False, "erreur": None}
    app.state.cartes = EtatCartesMemoire()


# --- 1. Choix du modèle ------------------------------------------------------------------------

def test_sans_configuration_regles():
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleRegles) and etat == {"source": "regles", "secours": False, "erreur": None}


def test_fichier(monkeypatch, fichier):
    monkeypatch.setenv("MODELE_FICHIER", fichier)
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleServi) and modele.version == "lightgbm-modele_v0.txt"
    assert etat["source"] == "fichier" and not etat["secours"]


def test_regles_forcees(monkeypatch, fichier):
    monkeypatch.setenv("MODELE_FICHIER", fichier)
    monkeypatch.setenv("FRAUDGUARD_MODELE", "regles")
    assert isinstance(charger_modele()[0], ModeleRegles)


def test_fichier_illisible_regles_en_secours(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELE_FICHIER", str(tmp_path / "absent.txt"))
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleRegles) and etat["secours"] is True and etat["erreur"]


def test_mlflow_champion(monkeypatch, booster, tmp_path):
    pytest.importorskip("mlflow")
    from ml.train import enregistrer

    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    m = {"rappel": 0.5, "cout_total": 1.0}
    faux = {"pr_auc": 0.6, "rappel_a_1pct_alertes": 0.5, "comparaison_baseline": {"modele": m, "baseline": m}}
    enregistrer(booster, {"nb_arbres": 40, "validation": faux, "rejeu": faux},
                pd.DataFrame({"part_pct": [100.0]}, index=["montant"]), pd.DataFrame(), uri)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleServi) and modele.version == "lightgbm-fraudguard@1"
    assert etat == {"source": "mlflow", "secours": False, "erreur": None}


def test_mlflow_sans_champion_regles_en_secours(monkeypatch, tmp_path):
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'vide.db').as_posix()}")
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleRegles) and etat["secours"] is True


# --- 2. /score avec le modèle --------------------------------------------------------------

def test_score_repond_decision_score_3_raisons_version(monkeypatch, fichier):
    monkeypatch.setenv("MODELE_FICHIER", fichier)
    with TestClient(app) as c:  # démarrage réel : charge le modèle
        entete = {"Authorization": f"Bearer {jeton()}"}
        for i in range(4):  # 3 paiements de nuit dans l'heure, puis un gros montant
            corps = tx(i, t=T0 + i * 600_000, montant=30.0 if i < 3 else 950.0).model_dump()
            r = c.post("/score", json=corps, headers=entete)
        assert r.status_code == 200
        corps = r.json()
        assert set(corps) == {"transaction_id", "decision", "score", "seuils", "raisons", "model_version", "latence_ms"}
        assert corps["model_version"] == "lightgbm-modele_v0.txt"
        assert 0.0 <= corps["score"] <= 1.0 and corps["decision"] in {"accepter", "3ds", "refuser"}
        assert len(corps["raisons"]) == 3
        assert all(r["feature"] in FEATURES and r["libelle"] for r in corps["raisons"])
        sante = c.get("/health").json()
        assert sante["statut"] == "ok"
        assert sante["dependances"] | {"redis": None} == {"modele": "lightgbm-modele_v0.txt", "modele_source": "fichier",
                                                          "modele_secours": False, "redis": None}


def test_health_signale_le_secours(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELE_FICHIER", str(tmp_path / "absent.txt"))
    with TestClient(app) as c:
        sante = c.get("/health").json()
    assert sante["statut"] == "degrade" and sante["dependances"]["modele_secours"] is True
    assert sante["dependances"]["modele"] == "regles-v0"


def test_carte_bloquee_sans_appel_au_modele(booster):
    class Interdit(ModeleServi):
        def evaluer(self, tx, profil):
            raise AssertionError("le modèle ne doit pas être appelé")

    cartes = EtatCartesMemoire()
    cartes.definir("b", "c-1", statut="bloquee")
    d = decider(tx(), "b", cartes, Interdit(booster, "v"), seuils_par_defaut())
    assert d["decision"] == "refuser" and d["raisons"][0]["feature"] == "carte_bloquee"


# --- 3. Mêmes résultats que le modèle de M5, sans second calcul ------------------------------------

def test_meme_score_et_memes_raisons_que_ml_modele(booster):
    """ModeleServi (features de l'API) == ModeleFraudGuard (features recalculées depuis l'historique)."""
    recus = []

    class Espion(ModeleServi):
        def evaluer(self, tx, profil):
            recus.append((tx, profil))
            return super().evaluer(tx, profil)

    cartes = EtatCartesMemoire()
    cartes.definir("b", "c-1", tranche_age="50-59")
    for i in range(12):
        decider(tx(i, t=T0 + i * 1_800_000, montant=20.0 + 90 * (i % 4), cat=["home", "shopping_net"][i % 2],
                   com=f"M{i % 3}"), "b", cartes, Espion(booster, "v"), seuils_par_defaut())
    reference = ModeleFraudGuard(booster, "v")
    for t, profil in recus:
        servi = ModeleServi(booster, "v").evaluer(t, profil)
        m5 = reference.evaluer(t, {k: v for k, v in profil.items() if k != "features"})
        assert servi == m5


def test_latence_p95_sous_50_ms(booster):
    cartes, modele, seuils = EtatCartesMemoire(), ModeleServi(booster, "v"), seuils_par_defaut()
    for i in range(100):  # 100 paiements d'historique
        cartes.enregistrer("b", tx(i, t=T0 + i * 3_600_000, montant=10.0 + i))
    durees = []
    for i in range(200):
        debut = time.perf_counter()
        decider(tx(1000 + i, t=T0 + (100 + i) * 3_600_000), "b", cartes, modele, seuils)
        durees.append((time.perf_counter() - debut) * 1000)
    assert statistics.quantiles(durees, n=20)[-1] < 50


def test_mlflow_injoignable_demarre_vite_en_secours(monkeypatch):
    """Sans limite, le client MLflow réessaie plusieurs minutes et l'API ne démarre pas."""
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:1")
    for v in ("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "MLFLOW_HTTP_REQUEST_BACKOFF_FACTOR", "MLFLOW_HTTP_REQUEST_TIMEOUT"):
        monkeypatch.delenv(v, raising=False)
    debut = time.perf_counter()
    modele, etat = charger_modele()
    assert isinstance(modele, ModeleRegles) and etat["secours"] is True
    assert time.perf_counter() - debut < 30


# --- 4. Seuils recommandés par M5-05 (publiés avec le modèle) ---------------------------------------

class AvecSeuils:
    version = "v"

    def __init__(self, seuils):
        self.seuils_recommandes = seuils


@pytest.mark.parametrize("modele,attendu", [
    (None, {"seuil_3ds": 0.5, "seuil_refus": 0.85}),
    (ModeleRegles(), {"seuil_3ds": 0.5, "seuil_refus": 0.85}),
    (AvecSeuils(None), {"seuil_3ds": 0.5, "seuil_refus": 0.85}),
    (AvecSeuils({"seuil_3ds": 0.004, "seuil_refus": 0.13}), {"seuil_3ds": 0.004, "seuil_refus": 0.13}),
    (AvecSeuils({"seuil_3ds": 0.9, "seuil_refus": 0.1}), {"seuil_3ds": 0.5, "seuil_refus": 0.85}),  # incohérents
    (AvecSeuils({"seuil_3ds": 0.004}), {"seuil_3ds": 0.5, "seuil_refus": 0.85}),  # incomplets
])
def test_seuils_par_defaut_selon_le_modele(monkeypatch, modele, attendu):
    from api.decision import seuils_par_defaut

    monkeypatch.delenv("SEUIL_3DS", raising=False)
    monkeypatch.delenv("SEUIL_REFUS", raising=False)
    assert seuils_par_defaut(modele) == attendu


def test_variables_d_environnement_priment(monkeypatch):
    from api.decision import seuils_par_defaut

    monkeypatch.setenv("SEUIL_REFUS", "0.5")
    assert seuils_par_defaut(AvecSeuils({"seuil_3ds": 0.004, "seuil_refus": 0.13})) == {
        "seuil_3ds": 0.004, "seuil_refus": 0.5}


def test_champion_avec_seuils_mlflow_appliques_par_score(monkeypatch, booster, tmp_path):
    """Chaîne complète : M5-05 écrit les seuils en étiquettes de la version, /score les applique."""
    pytest.importorskip("mlflow")
    from mlflow import MlflowClient

    from ml.train import enregistrer

    monkeypatch.delenv("SEUIL_3DS", raising=False)
    monkeypatch.delenv("SEUIL_REFUS", raising=False)
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    m = {"rappel": 0.5, "cout_total": 1.0}
    faux = {"pr_auc": 0.6, "rappel_a_1pct_alertes": 0.5, "comparaison_baseline": {"modele": m, "baseline": m}}
    enregistrer(booster, {"nb_arbres": 40, "validation": faux, "rejeu": faux},
                pd.DataFrame({"part_pct": [100.0]}, index=["montant"]), pd.DataFrame(), uri)
    client_mlflow = MlflowClient(uri)
    for cle, valeur in (("seuil_3ds", "0.004"), ("seuil_refus", "0.13"), ("utiliser_anomalie", "false")):
        client_mlflow.set_model_version_tag("fraudguard", "1", cle, valeur)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    with TestClient(app) as c:
        corps = c.post("/score", json=tx().model_dump(), headers={"Authorization": f"Bearer {jeton()}"}).json()
    assert corps["model_version"] == "lightgbm-fraudguard@1"
    assert corps["seuils"] == {"seuil_3ds": 0.004, "seuil_refus": 0.13}
    app.state.seuils = {"seuil_3ds": 0.5, "seuil_refus": 0.85}


def test_secours_regles_garde_les_seuils_du_code(monkeypatch, tmp_path):
    monkeypatch.delenv("SEUIL_3DS", raising=False)
    monkeypatch.delenv("SEUIL_REFUS", raising=False)
    monkeypatch.setenv("MODELE_FICHIER", str(tmp_path / "absent.txt"))
    with TestClient(app):
        assert app.state.seuils == {"seuil_3ds": 0.5, "seuil_refus": 0.85}
