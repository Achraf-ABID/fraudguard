"""Tests des features (M5-02) : valeurs exactes, point-in-time, et même résultat en ligne / hors ligne (H8)."""

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")

from ml.features import (
    FEATURES,
    LISSAGE_P0,
    ProfilCarte,
    calculer_features,
    ecart_en_ligne_hors_ligne,
    rejouer_en_ligne,
    taux_lisse,
)


def base(lignes):
    df = pd.DataFrame(lignes, columns=["transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                                       "is_fraud"])
    df["event_time"] = pd.to_datetime(df["event_time"])
    df["distance_km"], df["city_pop"], df["tranche_age"] = 50.0, 1000, "30-39"
    return df


def tx(i, carte, quand, montant=20.0, cat="grocery_pos", com="M1", fraude=0):
    return (f"t{i:03d}", carte, quand, montant, cat, com, fraude)


def test_colonnes_et_ordre():
    f = calculer_features(base([tx(1, "A", "2019-05-01 10:00:00")]))
    assert list(f.columns) == list(FEATURES)


def test_premier_paiement_sans_historique():
    f = calculer_features(base([tx(1, "A", "2019-05-01 23:00:00", 100.0)])).iloc[0]
    assert f["nb_tx_24h"] == 0 and f["nb_tx_30j"] == 0
    assert np.isnan(f["montant_moyen_30j"]) and np.isnan(f["minutes_depuis_derniere_tx"])
    assert f["commercant_deja_vu_30j"] == 0
    assert f["nuit"] == 1 and f["tranche_age"] == 1
    assert f["taux_fraude_commercant"] == pytest.approx(LISSAGE_P0)


def test_fenetres_de_la_carte():
    lignes = [
        tx(1, "A", "2019-05-01 08:00:00", 10.0, com="M1"),
        tx(2, "A", "2019-05-02 09:00:00", 30.0, com="M2"),
        tx(3, "A", "2019-05-02 09:30:00", 50.0, "shopping_net", "M2"),
        tx(4, "B", "2019-05-02 09:40:00", 999.0),  # autre carte : ne compte pas
        tx(5, "A", "2019-05-02 10:00:00", 200.0, "shopping_net", "M3"),
    ]
    f = calculer_features(base(lignes)).loc[4]
    assert f["nb_tx_1h"] == 1  # 09:30 ; 09:00 est exactement 1 h avant : exclu (fenêtre ]t - 1 h, t[)
    assert f["nb_tx_24h"] == 2  # 09:00 et 09:30 ; la veille à 08:00 est à plus de 24 h
    assert f["montant_24h"] == 80.0
    assert f["nb_tx_30j"] == 3
    assert f["montant_moyen_30j"] == pytest.approx(30.0)
    assert f["ratio_montant_moyenne_30j"] == pytest.approx(200 / 30)
    assert f["montant_ecart_type_30j"] == pytest.approx(np.std([10, 30, 50]))
    assert f["part_categorie_30j"] == pytest.approx(1 / 3)
    assert f["commercant_deja_vu_30j"] == 0
    assert f["minutes_depuis_derniere_tx"] == pytest.approx(30.0)
    assert f["activite_24h_vs_30j"] == pytest.approx(2 / (3 / 30))


def test_le_paiement_courant_et_le_futur_ne_comptent_jamais():
    lignes = [tx(1, "A", "2019-05-01 10:00:00", 10.0), tx(2, "A", "2019-05-01 10:05:00", 5000.0, fraude=1)]
    f = calculer_features(base(lignes))
    assert f.loc[0, "nb_tx_24h"] == 0
    assert f.loc[1, "montant_moyen_30j"] == 10.0


def test_taux_de_fraude_avec_delai_d_etiquette():
    lignes = [
        tx(1, "A", "2019-01-01 10:00:00", com="MX", fraude=1),
        tx(2, "B", "2019-01-20 10:00:00", com="MX"),  # fraude du 01/01 pas encore connue (< 30 j)
        tx(3, "C", "2019-02-05 10:00:00", com="MX"),  # connue : 1 fraude sur 1 paiement
    ]
    f = calculer_features(base(lignes))
    assert f.loc[1, "taux_fraude_commercant"] == pytest.approx(LISSAGE_P0)
    assert f.loc[2, "taux_fraude_commercant"] == pytest.approx(float(taux_lisse(1, 1)))


def test_profil_oublie_apres_30_jours():
    p = ProfilCarte()
    p.ajouter({"event_time": "2019-01-01 10:00:00", "amount": 10.0, "category": "home", "merchant": "M"})
    v = p.features({"event_time": "2019-01-31 10:00:00", "amount": 5.0, "category": "home", "merchant": "M",
                    "distance_km": 1.0, "city_pop": 10})
    assert v["nb_tx_30j"] == 0 and v["commercant_deja_vu_30j"] == 0


def _aleatoire(n=1500, graine=1):
    rng = np.random.default_rng(graine)
    debut = pd.Timestamp("2019-01-01").value // 10**9
    quand = pd.to_datetime(np.sort(rng.integers(debut, debut + 120 * 86400, n)), unit="s")
    # quelques paiements à la même seconde pour tester l'ordre
    quand = quand.where(rng.random(n) > 0.05, quand.to_series().shift(1).bfill().to_numpy())
    lignes = [
        (f"t{i:05d}", f"C{rng.integers(0, 12)}", q, float(rng.lognormal(3, 1)),
         ["grocery_pos", "shopping_net", "home"][rng.integers(0, 3)], f"M{rng.integers(0, 6)}", int(rng.random() < 0.1))
        for i, q in enumerate(quand)
    ]
    return base(lignes)


def test_h8_en_ligne_egal_hors_ligne():
    df = _aleatoire()
    hors_ligne = calculer_features(df)
    en_ligne = rejouer_en_ligne(df, taux=hors_ligne[["taux_fraude_commercant", "taux_fraude_categorie"]])
    ecarts = ecart_en_ligne_hors_ligne(hors_ligne, en_ligne)
    assert ecarts.max() == 0, ecarts[ecarts > 0]


def test_taux_hors_ligne_egal_calcul_naif():
    df = _aleatoire(400, graine=3)
    f = calculer_features(df)
    for i in df.sample(60, random_state=0).index:
        r = df.loc[i]
        connus = df[(df["merchant"] == r["merchant"]) & (df["event_time"] <= r["event_time"] - pd.Timedelta(days=30))]
        attendu = float(taux_lisse(connus["is_fraud"].sum(), len(connus)))
        assert f.loc[i, "taux_fraude_commercant"] == pytest.approx(attendu)
