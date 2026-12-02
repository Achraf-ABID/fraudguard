"""Tests de la préparation Sparkov (M5-01) : réunion, nettoyage, minimisation, découpage."""

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")

from ingestion.transform import card_id, distance_km
from ml.donnees import COLONNES_SORTIE, lire_csv, preparer
from ml.donnees import distance_km as distance_vect

SEL = "sel-de-test"
IDENTITE = ("first", "last", "gender", "street", "city", "zip", "job", "dob", "lat", "long", "cc_num")


def ligne(trans_num, quand, cc="4000000000000001", amt=10.0, fraude=0, dob="1990-05-01", **autres):
    base = {
        "trans_date_trans_time": quand, "cc_num": cc, "merchant": "fraud_Kirlin", "category": "grocery_pos",
        "amt": amt, "first": "Jean", "last": "Dupont", "gender": "M", "street": "1 rue", "city": "Ville",
        "state": "NC", "zip": "28654", "lat": 36.0, "long": -81.0, "city_pop": 3495, "job": "Prof",
        "dob": dob, "trans_num": trans_num, "unix_time": 0, "merch_lat": 36.1, "merch_long": -81.2,
        "is_fraud": fraude,
    }
    base.update(autres)
    return base


@pytest.fixture
def fichiers():
    train = pd.DataFrame([
        ligne("t1", "2019-01-15 10:00:00"),
        ligne("t2", "2019-03-01 23:30:00", amt=900.0, fraude=1),
        ligne("t3", "2020-02-10 12:00:00", cc="4000000000000002", dob="1950-01-01", city_pop=2_500_000),
        ligne("t4", "2020-06-21 12:00:00"),
    ])
    test = pd.DataFrame([
        ligne("u2", "2020-12-31 23:59:00"),
        ligne("u1", "2020-06-21 12:30:00"),
        ligne("t4", "2020-06-21 12:00:00"),  # doublon de trans_num entre les deux fichiers
    ])
    train["fichier_origine"], test["fichier_origine"] = "train", "test"
    return train, test


def test_lire_csv_supprime_index_et_marque_origine(tmp_path):
    chemin = tmp_path / "fraudTrain.csv"
    df = pd.DataFrame([ligne("t1", "2019-01-01 00:00:18")])
    df.insert(0, "Unnamed: 0", 0)
    df.to_csv(chemin, index=False)
    lu = lire_csv(chemin, "train")
    assert "Unnamed: 0" not in lu.columns
    assert lu["fichier_origine"].tolist() == ["train"]
    assert lu["cc_num"].iloc[0] == "4000000000000001"  # numéro de carte lu comme texte, pas comme nombre


def test_lire_csv_refuse_un_fichier_incomplet(tmp_path):
    chemin = tmp_path / "x.csv"
    pd.DataFrame([{"amt": 1}]).to_csv(chemin, index=False)
    with pytest.raises(KeyError, match="colonnes Sparkov manquantes"):
        lire_csv(chemin, "train")


def test_preparer_reunit_trie_et_dedoublonne(fichiers):
    df, rapport = preparer(*fichiers, SEL)
    assert rapport["doublons_trans_num"] == 1
    assert len(df) == 6
    assert df["event_time"].is_monotonic_increasing
    assert df["transaction_id"].is_unique
    assert list(df.columns) == list(COLONNES_SORTIE)


def test_decoupage_temporel(fichiers):
    df, _ = preparer(*fichiers, SEL)
    periode = dict(zip(df["transaction_id"], df["periode"].astype(str), strict=True))
    assert periode == {
        "t1": "historique", "t2": "entrainement", "t3": "validation", "t4": "validation",
        "u1": "rejeu", "u2": "rejeu",
    }


def test_minimisation_rgpd(fichiers):
    df, _ = preparer(*fichiers, SEL)
    assert not set(IDENTITE) & set(df.columns)
    # même pseudonyme que l'ingestion (clé Kafka / Redis)
    assert set(df["card_id"]) == {card_id("4000000000000001", SEL), card_id("4000000000000002", SEL)}


def test_tranche_age_et_taille_ville(fichiers):
    df, _ = preparer(*fichiers, SEL)
    t3 = df.set_index("transaction_id").loc["t3"]
    assert t3["tranche_age"] == "70+"
    assert t3["taille_ville"] == "metropole (>1M)"
    assert df.set_index("transaction_id").loc["t1", "taille_ville"] == "petite (<10k)"


def test_distance_identique_a_l_ingestion():
    args = (36.0788, -81.1781, 36.011293, -82.048315)
    assert distance_vect(*[np.array([a]) for a in args])[0] == distance_km(*args)


def test_rapport(fichiers):
    _, rapport = preparer(*fichiers, SEL)
    assert rapport["fraudes"] == 1
    assert rapport["cartes"] == 2
    assert rapport["chevauchement_train_test"] is False
    assert rapport["periodes"]["rejeu"]["transactions"] == 2
