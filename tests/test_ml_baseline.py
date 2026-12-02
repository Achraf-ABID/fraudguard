"""Tests de la baseline à 5 règles (M5-01) : chaque règle et le caractère point-in-time."""

import pytest

pd = pytest.importorskip("pandas")

from ml.baseline import REGLES, appliquer_regles, evaluer, signaux


def base(lignes):
    df = pd.DataFrame(lignes, columns=["card_id", "event_time", "amount", "category", "merch_lat", "merch_long",
                                       "is_fraud"])
    df["event_time"] = pd.to_datetime(df["event_time"])
    return df


def tx(carte, quand, montant=20.0, categorie="grocery_pos", lat=36.0, lon=-81.0, fraude=0):
    return (carte, quand, montant, categorie, lat, lon, fraude)


def test_rafale_compte_les_10_dernieres_minutes_par_carte():
    lignes = [tx("A", f"2019-05-01 10:0{i}:00") for i in range(5)] + [tx("B", "2019-05-01 10:04:30")]
    df = base(lignes)
    sig = signaux(df)
    assert sig["nb_tx_10min"].tolist() == [1, 2, 3, 4, 5, 1]
    assert appliquer_regles(df, sig)["rafale"].tolist() == [False] * 4 + [True, False]


def test_montant_anormal_n_utilise_que_le_passe():
    lignes = [tx("A", f"2019-05-0{i} 12:00:00", 20.0) for i in range(1, 6)] + [tx("A", "2019-05-06 12:00:00", 150.0)]
    df = base(lignes)
    sig = signaux(df)
    assert sig["montant_moyen_30j"].iloc[-1] == 20.0  # le paiement courant n'entre pas dans sa moyenne
    assert sig["nb_tx_30j"].iloc[-1] == 5
    assert appliquer_regles(df, sig)["montant_anormal"].tolist() == [False] * 5 + [True]


def test_montant_anormal_ignore_un_historique_de_plus_de_30_jours():
    lignes = [tx("A", f"2019-01-0{i} 12:00:00", 20.0) for i in range(1, 6)] + [tx("A", "2019-03-01 12:00:00", 150.0)]
    assert not appliquer_regles(base(lignes))["montant_anormal"].iloc[-1]


def test_voyage_impossible():
    lignes = [tx("A", "2019-05-01 10:00:00", lat=40.7, lon=-74.0), tx("A", "2019-05-01 10:30:00", lat=34.0, lon=-118.2)]
    assert appliquer_regles(base(lignes))["voyage_impossible"].tolist() == [False, True]


def test_montant_nuit_et_achat_en_ligne():
    lignes = [
        tx("A", "2019-05-01 23:15:00", 350.0),
        tx("B", "2019-05-01 14:00:00", 350.0),
        tx("C", "2019-05-01 14:00:00", 600.0, "shopping_net"),
    ]
    r = appliquer_regles(base(lignes))
    assert r["montant_nuit"].tolist() == [True, False, False]
    assert r["gros_achat_en_ligne"].tolist() == [False, False, True]
    assert r["score"].tolist() == [1, 0, 1]


def test_signaux_alignes_sur_l_index_d_origine():
    df = base([tx("B", "2019-05-01 10:00:00"), tx("A", "2019-05-01 09:00:00"), tx("B", "2019-05-01 10:01:00")])
    assert signaux(df)["nb_tx_10min"].tolist() == [1, 1, 2]


def test_evaluer():
    df = base([tx("A", "2019-05-01 23:15:00", 350.0, fraude=1), tx("B", "2019-05-01 14:00:00", 30.0)])
    res = evaluer(df, appliquer_regles(df))
    assert res["global"]["rappel"] == 1.0
    assert set(res["par_regle"]) == set(REGLES)


def test_tableaux_eda():
    from ml import eda

    df = base([tx("A", "2019-05-01 23:15:00", 350.0, fraude=1), tx("A", "2019-05-02 14:00:00", 30.0),
               tx("B", "2019-05-03 14:00:00", 30.0)])
    t = eda.taux_par(df, "card_id")
    assert t.loc["A", "transactions"] == 2
    assert t.loc["A", "taux_fraude_pct"] == 50.0
    assert t["part_des_fraudes_pct"].sum() == 100.0
    assert eda.episodes_de_fraude(df).loc["cartes_fraudees", "nb_fraudes"] == 1
