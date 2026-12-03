"""Tests de Feast (M3-06).

La préparation des fichiers (features/preparer.py) est testée partout. Le test de bout en bout
(Gold -> Feast hors ligne et en ligne, écart avec l'entraînement) a besoin de Feast : il est ignoré
si Feast n'est pas installé (cas de la CI) ; en local : pip install -r features/requirements.txt.
"""

import shutil
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("pyarrow")

from features.preparer import (
    FEATURES_CARTE,
    preparer,
    profil_carte,
    reference,
    taux,
)
from ml.features import FEATURES

RACINE = Path(__file__).resolve().parent.parent


def gold_et_silver():
    from batch.gold import calculer
    from tests.test_batch_gold import CALCULE_LE, DATE_CALCUL, decisions, silver
    from tests.test_batch_gold import reference as base_sparkov

    ref = base_sparkov(n=1500)
    tx = silver(ref, "2020-06-01")
    gold = calculer(tx, decisions(tx), ref, DATE_CALCUL, calcule_le=CALCULE_LE)
    return ref, tx, gold


def nuits_de_taux(ref, tx, debut="2020-06-01", fin="2020-07-21"):
    """Les taux de chaque nuit, comme si Gold tournait tous les soirs."""
    from batch.gold import preparer_reference, preparer_transactions, taux_fraude
    from tests.test_batch_gold import CALCULE_LE

    txp, refp = preparer_transactions(tx), preparer_reference(ref)
    com, cat = [], []
    for jour in pd.date_range(debut, fin):
        com.append(taux_fraude(txp, refp, "merchant", jour, CALCULE_LE))
        cat.append(taux_fraude(txp, refp, "category", jour, CALCULE_LE))
    return pd.concat(com, ignore_index=True), pd.concat(cat, ignore_index=True)


@pytest.fixture(scope="module")
def jeu():
    ref, tx, gold = gold_et_silver()
    com, cat = nuits_de_taux(ref, tx)
    return ref, tx, gold, com, cat


def test_features_de_carte_bien_choisies():
    """Features 8 à 20 de docs/features.md : ni celles du message Kafka (1-7), ni les taux (21-22)."""
    assert list(FEATURES_CARTE) == list(FEATURES[7:20])


def test_profil_carte(jeu):
    _, _, gold, _, _ = jeu
    p = profil_carte(gold["features_transactions"])
    assert list(p.columns) == ["tenant_id", "card_id", "event_time", *FEATURES_CARTE]
    assert str(p["event_time"].dt.tz) == "UTC"
    # étiquette UTC ajoutée, heure inchangée (23 h reste 23 h)
    brut = gold["features_transactions"].set_index("transaction_id")["event_time"]
    assert sorted(p["event_time"].dt.tz_localize(None)) == sorted(brut)
    assert not {"is_fraud", "periode", "montant", "categorie"} & set(p.columns)


def test_taux_valables_a_minuit(jeu):
    *_, com, _ = jeu
    t = taux(com, "merchant", "taux_fraude_commercant")
    assert list(t.columns) == ["tenant_id", "merchant", "taux_fraude_commercant", "valable_des"]
    assert (t["valable_des"].dt.hour == 0).all() and str(t["valable_des"].dt.tz) == "UTC"
    assert t["valable_des"].min() == pd.Timestamp("2020-06-01", tz="UTC")
    assert t["taux_fraude_commercant"].between(0, 1).all()


def test_reference(jeu):
    _, tx, gold, _, _ = jeu
    r = reference(gold["features_transactions"], tx)
    assert len(r) == len(gold["features_transactions"])
    assert {"merchant", "category", *FEATURES} <= set(r.columns)
    assert (r["category"] == r["categorie"]).all()


def test_preparer_ecrit_les_fichiers(jeu, tmp_path):
    _, tx, gold, com, cat = jeu
    volumes = preparer(gold["features_transactions"], tx, com, cat, tmp_path)
    assert set(volumes) == {"profil_carte", "reference", "taux_marchand", "taux_categorie"}
    for nom in volumes:
        assert len(pd.read_parquet(tmp_path / f"{nom}.parquet")) == volumes[nom]
    sans_taux = preparer(gold["features_transactions"], tx, None, None, tmp_path / "b")
    assert set(sans_taux) == {"profil_carte", "reference"}


def test_preparer_sans_gold(tmp_path, capsys):
    from features.preparer import main

    assert main(["--racine", str(tmp_path), "--sortie", str(tmp_path / "out")]) == 1
    assert "batch.gold" in capsys.readouterr().err


# ---------- avec Feast ----------

def test_ecart_entrainement_production(jeu, tmp_path, monkeypatch):
    pytest.importorskip("feast")
    import importlib

    _, tx, gold, com, cat = jeu
    depot = tmp_path / "depot"
    depot.mkdir()
    shutil.copy(RACINE / "features" / "feature_store.yaml", depot)
    monkeypatch.setenv("FRAUDGUARD_FEAST_DONNEES", str(depot / "data"))
    import features.definitions

    importlib.reload(features.definitions)
    from features import definitions
    from features.ecart import hors_ligne, magasin, main

    assert definitions.DONNEES == depot / "data"
    assert list(definitions.FEATURES_CARTE) == list(FEATURES_CARTE)
    preparer(gold["features_transactions"], tx, com, cat, depot / "data")

    # hors ligne : les features de carte servies par Feast = celles de l'entraînement
    store = magasin(depot)
    ref = pd.read_parquet(depot / "data" / "reference.parquet").head(400)
    t = hors_ligne(store, ref)
    assert t.loc[t["groupe"] == "carte", "part_differente"].max() == 0
    # taux : celui de la nuit (production) diffère un peu du taux exact (entraînement), mais reste proche
    assert t.loc["taux_fraude_commercant", "ecart_moyen"] < 0.05

    # programme complet : hors ligne + en ligne, rapport JSON, code de sortie 0
    rapport = tmp_path / "ecart.json"
    assert main(["--n", "300", "--dossier", str(depot), "--rapport", str(rapport)]) == 0
    import json

    r = json.loads(rapport.read_text(encoding="utf-8"))
    assert r["ok"] and r["ecart_max_carte"] == 0 and r["ecart_en_ligne"] == 0
    importlib.reload(features.definitions)
