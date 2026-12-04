"""Tests M5-07 : vérification de POST /upload contre le calcul hors ligne (ml/verifier_import.py)."""

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
lgb = pytest.importorskip("lightgbm")

from ml import donnees, verifier_import
from ml.features import LISSAGE_P0, calculer_features
from ml.modele import ModeleFraudGuard, matrice

SEL = "sel-de-test"
CATEGORIES = ("grocery_pos", "shopping_net", "misc_net", "gas_transport")


def _sparkov(debut: str, jours: int, prefixe: str, graine: int) -> pd.DataFrame:
    """Faux Sparkov : 40 cartes, 3 paiements par jour ; fraude = gros achat en ligne la nuit."""
    rng = np.random.default_rng(graine)
    lignes = []
    for j in range(jours):
        jour = pd.Timestamp(debut) + pd.Timedelta(days=j)
        for c in range(40):
            for k in range(3):
                fraude = rng.random() < 0.02
                heure = int(rng.integers(0, 4)) if fraude else int(rng.integers(8, 21))
                quand = jour + pd.Timedelta(hours=heure, minutes=int(rng.integers(0, 60)), seconds=c * 3 + k)
                lignes.append({
                    "trans_date_trans_time": quand.strftime("%Y-%m-%d %H:%M:%S"), "cc_num": f"40000000000{c:05d}",
                    "merchant": f"fraud_M{int(rng.integers(0, 15))}",
                    "category": "shopping_net" if fraude else str(rng.choice(CATEGORIES)),
                    "amt": round(float(rng.uniform(400, 1200) if fraude else rng.lognormal(3.2, 0.6)), 2),
                    "first": "Jean", "last": "Dupont", "gender": "M", "street": "1 rue", "city": "Ville",
                    "state": "NC", "zip": "28654", "lat": 36.0, "long": -81.0, "city_pop": 3495, "job": "Prof",
                    "dob": f"19{50 + c % 40}-05-01", "trans_num": f"{prefixe}{j:03d}{c:03d}{k}", "unix_time": 0,
                    "merch_lat": 36.1, "merch_long": -81.2, "is_fraud": int(fraude),
                })
    return pd.DataFrame(lignes)


@pytest.fixture(scope="module")
def environnement(tmp_path_factory):
    dossier = tmp_path_factory.mktemp("data")
    train = _sparkov("2019-11-01", 90, "a", 1)
    test = _sparkov("2020-06-21", 45, "b", 2)
    test.insert(0, "Unnamed: 0", range(len(test)))  # comme le vrai fraudTest.csv
    test.to_csv(dossier / "fraudTest.csv", index=False)
    train["fichier_origine"], t = "train", test.drop(columns="Unnamed: 0")
    t["fichier_origine"] = "test"
    base, _ = donnees.preparer(train, t, SEL)
    base.to_parquet(dossier / "base.parquet")
    f = calculer_features(base)
    booster = lgb.train({"objective": "binary", "verbose": -1, "seed": 1, "min_data_in_leaf": 5},
                        lgb.Dataset(matrice(f), base["is_fraud"].to_numpy()), num_boost_round=30)
    return dossier, ModeleFraudGuard(booster, "lightgbm-test@1",
                                     seuils_recommandes={"seuil_3ds": 0.05, "seuil_refus": 0.5})


def test_extrait_csv_garde_l_en_tete(tmp_path):
    chemin = tmp_path / "f.csv"
    chemin.write_bytes(b"a,b\n1,2\n3,4\n5,6\n")
    assert verifier_import.extrait_csv(chemin, 2) == b"a,b\n1,2\n3,4\n"


def test_taux_batch_ne_voit_que_les_etiquettes_vieilles_de_30_jours():
    df = pd.DataFrame({
        "event_time": pd.to_datetime(["2020-01-01", "2020-01-02", "2020-02-25"]),
        "merchant": ["m1", "m1", "m2"], "category": ["c", "c", "c"], "is_fraud": [1, 0, 1],
    })
    taux = verifier_import.taux_batch(df, pd.Timestamp("2020-03-01"))
    assert set(taux["commercant"]) == {"m1"}  # la fraude de m2 a moins de 30 jours : pas encore connue
    assert taux["commercant"]["m1"] > LISSAGE_P0


def test_de_bout_en_bout(environnement, tmp_path, monkeypatch):
    dossier, modele = environnement
    monkeypatch.setattr(donnees, "DOSSIER_DATA", dossier)
    monkeypatch.setattr(donnees, "SORTIE", dossier / "base.parquet")
    monkeypatch.setattr(ModeleFraudGuard, "charger", classmethod(lambda cls, **_: modele))
    sortie = tmp_path / "import.md"
    assert verifier_import.main(["--lignes", "4000", "--sortie", str(sortie), "--tracking-uri", "x"]) == 0

    res = __import__("json").loads(sortie.with_suffix(".json").read_text(encoding="utf-8"))
    assert res["lignes"] == 4000 and res["seuils"] == {"seuil_3ds": 0.05, "seuil_refus": 0.5}
    tout = res["comparaison"]["tout le fichier"]
    assert set(tout) >= {"hors ligne", "import", "import sans taux", "accord"}
    # avec 30 jours d'historique dans le fichier, l'import décide comme le calcul hors ligne
    assert res["comparaison"]["après 30 jours"]["accord"]["import"] >= 0.95
    assert res["reponse_upload"]["metriques"]["par_decision"]
    texte = sortie.read_text(encoding="utf-8")
    assert "## Conclusion" in texte and "| hors ligne |" in texte
