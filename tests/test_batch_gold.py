"""Tests de la couche Gold (M3-05) : contrat docs/datalake.md, mêmes features que ml.features (H8),
taux de fraude, indicateurs, écriture sans doublon."""

import json

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("pyarrow")

from batch.gold import COLONNES, TABLES, calculer, ecrire, main
from ml import metrics
from ml.features import (
    FEATURES,
    LISSAGE_P0,
    calculer_features,
    taux_lisse,
)

IDENTITES = {"cc_num", "first", "last", "street", "city", "zip", "lat", "long", "dob", "job", "gender", "state"}
CALCULE_LE = pd.Timestamp("2026-12-03 02:00:00")
BANQUE = "banque-demo"
DATE_CALCUL = pd.Timestamp("2020-08-25")  # après le rejeu : toutes ses étiquettes sont connues


def reference(n=400, graine=0):
    """Fausse base Sparkov préparée (même colonnes que ml.donnees) : 8 cartes sur ~80 jours."""
    rng = np.random.default_rng(graine)
    debut = pd.Timestamp("2020-05-01")
    temps = debut + pd.to_timedelta(np.sort(rng.integers(0, 80 * 24 * 3600, n)), unit="s")
    ref = pd.DataFrame({
        "transaction_id": [f"t{i:04d}" for i in range(n)],
        "card_id": [f"{c:064x}" for c in rng.integers(0, 8, n)],
        "event_time": temps,
        "amount": np.round(rng.gamma(2, 40, n), 2),
        "category": rng.choice(["grocery_pos", "shopping_net", "misc_net", "travel"], n),
        "merchant": rng.choice([f"fraud_M{i}" for i in range(6)], n),
        "distance_km": np.round(rng.uniform(1, 120, n), 3),
        "city_pop": rng.integers(500, 200_000, n),
        "tranche_age": rng.choice(["30-39", "50-59"], n),
        "is_fraud": (rng.random(n) < 0.08).astype("int8"),
    })
    ref["periode"] = np.where(ref["event_time"] < pd.Timestamp("2020-06-21"), "validation", "rejeu")
    return ref


def silver(ref, depuis="2020-06-21"):
    """Silver = la période rejouée, telle que Spark l'écrit (heure étiquetée UTC)."""
    r = ref[ref["event_time"] >= pd.Timestamp(depuis)]
    tx = r[["transaction_id", "card_id", "event_time", "amount", "category", "merchant", "distance_km",
            "city_pop"]].copy()
    tx["tenant_id"] = BANQUE
    tx["event_time"] = tx["event_time"].dt.tz_localize("UTC")
    tx["merch_lat"], tx["merch_long"], tx["schema_version"] = 36.0, -82.0, 1
    return tx.reset_index(drop=True)


def decisions(tx, graine=1):
    rng = np.random.default_rng(graine)
    n = len(tx)
    return pd.DataFrame({
        "transaction_id": tx["transaction_id"], "card_id": tx["card_id"], "tenant_id": tx["tenant_id"],
        "event_time": (tx["event_time"].astype("int64") // 10**6), "decision": rng.choice(["accepter", "3ds", "refuser"], n,
                                                                                            p=[0.8, 0.15, 0.05]),
        "score": np.round(rng.random(n), 3), "model_version": "lgbm-v0",
        "valeur_json": [json.dumps({"latence_ms": float(v)}) for v in rng.integers(5, 60, n)],
    })


@pytest.fixture(scope="module")
def jeu():
    ref = reference()
    tx = silver(ref)
    dec = decisions(tx)
    gold = calculer(tx, dec, ref, DATE_CALCUL, calcule_le=CALCULE_LE)
    return ref, tx, dec, gold


def test_colonnes_du_contrat(jeu):
    *_, gold = jeu
    assert set(gold) == set(TABLES)
    for table, df in gold.items():
        assert list(df.columns) == COLONNES[table], table
        assert not IDENTITES & set(df.columns)
        assert (df["tenant_id"] == BANQUE).all()
        assert len(df) > 0, table


def test_memes_features_que_l_entrainement(jeu):
    """H8 : Gold = ml.features.calculer_features sur toute la base, pour les paiements de Silver."""
    ref, tx, _, gold = jeu
    f = gold["features_transactions"].set_index("transaction_id")
    attendu = calculer_features(ref).set_index(ref["transaction_id"]).loc[tx["transaction_id"]]
    assert len(f) == len(tx)
    for c in FEATURES:
        if c == "categorie":
            assert (f.loc[attendu.index, c] == attendu[c].astype(str)).all()
        else:
            np.testing.assert_allclose(f.loc[attendu.index, c].to_numpy(float), attendu[c].to_numpy(float),
                                       rtol=1e-9, atol=1e-9, equal_nan=True, err_msg=c)
    # l'historique d'amorçage (fraudTrain) a bien servi : les cartes ne sont pas neuves
    assert (f["nb_tx_30j"] > 0).mean() > 0.9


def test_heure_jamais_convertie(jeu):
    ref, _, _, gold = jeu
    f = gold["features_transactions"].set_index("transaction_id")
    r = ref.set_index("transaction_id").loc[f.index]
    assert (f["event_time"] == r["event_time"]).all()
    assert (f["heure"] == r["event_time"].dt.hour).all()


def test_etiquettes_et_cible(jeu):
    ref, tx, _, gold = jeu
    e = gold["etiquettes"].set_index("transaction_id")
    assert len(e) == len(tx)
    assert (e["connue_le"] - e["event_time"] == pd.Timedelta(days=30)).all()
    vrai = ref.set_index("transaction_id")["is_fraud"]
    assert (e["is_fraud"] == vrai.loc[e.index]).all()
    f = gold["features_transactions"].set_index("transaction_id")
    assert (f["is_fraud"].astype(int) == vrai.loc[f.index]).all()
    assert set(f["periode"]) == {"rejeu"} and set(f["version_features"]) == {"v1"}


def test_taux_de_fraude(jeu):
    ref, *_, gold = jeu
    t = gold["taux_fraude_commercant"].set_index("merchant")
    connus = ref[ref["event_time"] <= DATE_CALCUL - pd.Timedelta(days=30)]
    g = connus.groupby("merchant")["is_fraud"].agg(["size", "sum"])
    for m, (n, fr) in g.iterrows():
        assert t.loc[m, "paiements"] == n and t.loc[m, "fraudes"] == fr
        assert t.loc[m, "taux_fraude"] == pytest.approx(float(taux_lisse(fr, n)))
    assert t["taux_fraude"].between(0, 1).all()
    assert set(gold["taux_fraude_categorie"]["date_calcul"]) == {"2020-08-25"}


def test_taux_identique_a_la_feature(jeu):
    """Le taux poussé dans Redis la nuit D = la feature d'un paiement à l'instant D (même règle des 30 jours)."""
    ref, tx, *_ = jeu
    quand = pd.Timestamp("2020-07-20 00:00:00")
    ajout = ref.iloc[[0]].assign(transaction_id="tnouveau", event_time=quand, merchant="fraud_M2")
    ref2 = pd.concat([ref, ajout], ignore_index=True).sort_values("event_time", kind="stable")
    attendu = calculer_features(ref2).set_index(ref2["transaction_id"]).loc["tnouveau"]
    gold = calculer(tx, None, ref, quand, tables=["taux_fraude_commercant"], calcule_le=CALCULE_LE)
    t = gold["taux_fraude_commercant"].set_index("merchant")
    assert t.loc["fraud_M2", "taux_fraude"] == pytest.approx(attendu["taux_fraude_commercant"])


def test_indicateurs_jour(jeu):
    ref, tx, dec, gold = jeu
    ind = gold["indicateurs_jour"]
    assert ind["transactions"].sum() == len(tx)
    assert ind[["decisions_accepter", "decisions_3ds", "decisions_refuser"]].to_numpy().sum() == len(dec)
    assert ind["montant_total"].sum() == pytest.approx(tx["amount"].sum(), abs=0.05)
    jour = ind.iloc[0]
    du_jour = tx["event_time"].dt.strftime("%Y-%m-%d") == jour["event_date"]
    latences = dec.loc[du_jour, "valeur_json"].map(lambda v: json.loads(v)["latence_ms"])
    assert jour["latence_p95_ms"] == pytest.approx(latences.quantile(0.95))
    fraudes = ref.set_index("transaction_id").loc[tx.loc[du_jour, "transaction_id"], "is_fraud"]
    assert jour["fraudes_connues"] == fraudes.sum()
    assert jour["taux_fraude"] == pytest.approx(fraudes.mean())
    cat = gold["indicateurs_categorie_jour"]
    assert cat["transactions"].sum() == len(tx)


def test_performance_comme_ml_metrics(jeu):
    ref, tx, dec, gold = jeu
    perf = gold["performance_modele_jour"]
    j = tx.merge(dec[["transaction_id", "decision"]]).merge(ref[["transaction_id", "is_fraud"]])
    j["jour"] = j["event_time"].dt.strftime("%Y-%m-%d")
    for _, ligne in perf.iterrows():
        g = j[j["jour"] == ligne["event_date"]]
        m = metrics.metriques(g["is_fraud"], metrics.alertes_depuis_decisions(g["decision"]), g["amount"])
        assert ligne["etiquetees"] == len(g)
        assert ligne["fraudes_bloquees"] == m["matrice_confusion"]["vp"]
        assert ligne["fausses_alertes"] == m["matrice_confusion"]["fp"]
        assert ligne["cout_total"] == pytest.approx(m["cout_total"])
        assert ligne["montant_fraude_bloque"] == pytest.approx(m["montant_intercepte"])


def test_etiquette_pas_encore_connue():
    """Avant 30 jours, une fraude n'apparaît ni dans les indicateurs ni dans la performance."""
    ref = reference()
    tx = silver(ref)
    dec = decisions(tx)
    gold = calculer(tx, dec, ref, pd.Timestamp("2020-06-25"), calcule_le=CALCULE_LE)
    assert gold["indicateurs_jour"]["fraudes_connues"].sum() == 0
    assert gold["indicateurs_jour"]["taux_fraude"].isna().all()
    assert gold["performance_modele_jour"].empty
    assert len(gold["etiquettes"]) == len(tx)  # la vérité est rangée, mais pas encore utilisée


def test_paiement_absent_de_la_reference():
    ref = reference()
    tx = silver(ref)
    inconnu = tx.iloc[[5]].assign(transaction_id="hors-sparkov")
    tx = pd.concat([tx, inconnu], ignore_index=True)
    gold = calculer(tx, None, ref, pd.Timestamp("2020-07-20"), calcule_le=CALCULE_LE)
    f = gold["features_transactions"].set_index("transaction_id").loc["hors-sparkov"]
    assert pd.isna(f["is_fraud"]) and np.isnan(f["tranche_age"]) and pd.isna(f["periode"])
    assert "hors-sparkov" not in set(gold["etiquettes"]["transaction_id"])
    assert gold["indicateurs_jour"]["transactions"].sum() == len(tx)
    assert gold["performance_modele_jour"].empty  # aucune décision fournie


def test_sans_historique_taux_par_defaut():
    ref = reference()
    tx = silver(ref, depuis="2020-01-01")  # tout est dans Silver : pas d'amorçage
    gold = calculer(tx, None, ref, pd.Timestamp("2020-05-15"), tables=["taux_fraude_commercant"],
                    calcule_le=CALCULE_LE)
    assert np.allclose(gold["taux_fraude_commercant"]["taux_fraude"], LISSAGE_P0)


def test_ecriture_sans_doublon_et_un_seul_jour(tmp_path):
    pa = pytest.importorskip("pyarrow")
    ref = reference()
    tx, dec = silver(ref), None
    dec = decisions(tx)
    racine = tmp_path / "lac"
    import pyarrow.dataset as ds

    for table, df in (("transactions", tx), ("decisions", dec)):
        d = df.copy()
        d["event_date"] = tx["event_time"].dt.strftime("%Y-%m-%d")
        ds.write_dataset(pa.Table.from_pandas(d, preserve_index=False), str(racine / "silver" / table),
                         format="parquet", partitioning=["event_date"], partitioning_flavor="hive")
    ref_chemin = tmp_path / "ref.parquet"
    ref.to_parquet(ref_chemin, index=False)
    args = ["--racine", str(racine), "--reference", str(ref_chemin), "--date-calcul", "2020-07-20"]

    assert main(args) == 0
    assert main(args) == 0  # relance : rien ne double
    lire = lambda t: ds.dataset(str(racine / "gold" / t), format="parquet", partitioning="hive").to_table()
    assert lire("features_transactions").num_rows == len(tx)
    assert lire("indicateurs_jour").num_rows == tx["event_time"].dt.date.nunique()

    jour = tx["event_time"].dt.strftime("%Y-%m-%d").iloc[0]
    assert main([*args, "--jour", jour, "--tables", "features_transactions"]) == 0
    assert lire("features_transactions").num_rows == len(tx)  # les autres jours n'ont pas été effacés


def test_ecrire_table_vide(tmp_path):
    assert ecrire(pd.DataFrame(columns=COLONNES["etiquettes"]), str(tmp_path / "x"), "event_date") == 0


def test_arguments(tmp_path, capsys):
    assert main(["--tables", "inconnue"]) == 2
    assert main(["--reference", str(tmp_path / "absente.parquet"), "--racine", str(tmp_path)]) == 1
    ref = tmp_path / "ref.parquet"
    reference().to_parquet(ref, index=False)
    assert main(["--reference", str(ref), "--racine", str(tmp_path)]) == 0
    assert "pas encore de données" in capsys.readouterr().out


def test_redis(jeu):
    fakeredis = pytest.importorskip("fakeredis")
    from api.redis_etat import EtatCartesRedis, cle_taux
    from batch import gold as module

    *_, gold = jeu
    serveur = fakeredis.FakeRedis(decode_responses=True)
    etat = EtatCartesRedis(serveur)
    original = EtatCartesRedis.depuis_url
    EtatCartesRedis.depuis_url = classmethod(lambda cls, url=None: etat)
    try:
        assert module.pousser_redis(gold) == 2
    finally:
        EtatCartesRedis.depuis_url = original
    t = gold["taux_fraude_commercant"].set_index("merchant")["taux_fraude"]
    dans_redis = serveur.hgetall(cle_taux(BANQUE, "commercant"))
    assert set(dans_redis) == set(t.index)
    assert float(dans_redis["fraud_M1"]) == pytest.approx(t["fraud_M1"])
