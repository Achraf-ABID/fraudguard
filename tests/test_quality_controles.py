"""Tests des contrôles qualité de Silver (M3-08).

Les tests Great Expectations sont ignorés si la bibliothèque n'est pas installée (cas de la CI).
"""

from datetime import UTC, datetime

import pytest

from quality.controles import COLONNES_SILVER, CONTROLES, TABLES

IDENTITES = {"cc_num", "first", "last", "street", "city", "zip", "lat", "long", "dob", "job", "gender", "is_fraud"}


def test_structure_des_controles():
    assert set(CONTROLES) == set(TABLES) == set(COLONNES_SILVER)
    for controles in CONTROLES.values():
        libelles = [libelle for libelle, _, _ in controles]
        assert len(libelles) == len(set(libelles))


def test_aucune_identite_attendue_dans_silver():
    for colonnes in COLONNES_SILVER.values():
        assert not IDENTITES & set(colonnes)


# ---------- Tests Great Expectations ----------

CARTE = "a" * 64


def _transactions(n=4):
    pd = pytest.importorskip("pandas")
    quand = datetime(2019, 1, 1, 12, tzinfo=UTC)
    return pd.DataFrame({
        "transaction_id": [f"t{i}" for i in range(n)], "card_id": [CARTE] * n, "tenant_id": ["banque-demo"] * n,
        "event_time": [quand] * n, "amount": [10.0 + i for i in range(n)], "category": ["misc_net"] * n,
        "merchant": ["fraud_X"] * n, "merch_lat": [36.0] * n, "merch_long": [-82.0] * n,
        "distance_km": [12.5] * n, "city_pop": [3495] * n, "schema_version": [1] * n,
        "kafka_partition": [0] * n, "kafka_offset": list(range(n)), "kafka_timestamp": [quand] * n,
        "ingere_le": [quand] * n, "nettoye_le": [quand] * n,
        "event_date": ["2019-01-01", "2019-01-02"] * (n // 2) + ["2019-01-01"] * (n % 2),
    })


def _decisions():
    pd = pytest.importorskip("pandas")
    quand = datetime(2019, 1, 1, 12, tzinfo=UTC)
    return pd.DataFrame({
        "transaction_id": ["t1", "t2"], "card_id": [CARTE] * 2, "tenant_id": ["banque-demo"] * 2,
        "event_time": [1546344000000] * 2, "decision": ["3ds", "accepter"], "score": [0.6, 0.1],
        "model_version": ["regles-v0"] * 2, "valeur_json": ["{}"] * 2, "kafka_partition": [0] * 2,
        "kafka_offset": [0, 1], "kafka_timestamp": [quand] * 2, "ingere_le": [quand] * 2,
        "nettoye_le": [quand] * 2, "event_date": ["2019-01-01"] * 2,
    })


def _ecrire(df, dossier):
    """Écrit une table Silver comme Spark : un dossier event_date=… par jour."""
    pa = pytest.importorskip("pyarrow")
    import pyarrow.dataset as ds

    ds.write_dataset(pa.Table.from_pandas(df, preserve_index=False), str(dossier), format="parquet",
                     partitioning=["event_date"], partitioning_flavor="hive")


@pytest.fixture
def gx():
    return pytest.importorskip("great_expectations")


def _rates(lignes):
    return sorted(x["controle"] for x in lignes if not x["ok"])


def test_silver_propre_passe(gx, tmp_path):
    from quality.controles import charger, valider

    _ecrire(_transactions(), tmp_path / "transactions")
    df = charger(str(tmp_path / "transactions"))
    assert len(df) == 4
    assert _rates(valider(df, "transactions")) == []
    assert _rates(valider(_decisions(), "decisions")) == []


def test_problemes_detectes(gx):
    from quality.controles import valider

    df = _transactions()
    df.loc[1, "transaction_id"] = "t0"            # doublon
    df.loc[2, "card_id"] = "2703186189652095"      # vrai numéro de carte au lieu du code caché
    df.loc[3, "amount"] = -4.0                     # montant négatif
    assert _rates(valider(df, "transactions")) == [
        "carte cachée (HMAC 64 caractères)", "montant positif", "pas de doublon"]


def test_colonne_d_identite_detectee(gx):
    from quality.controles import valider

    df = _transactions()
    df["first"] = "Jennifer"
    assert _rates(valider(df, "transactions")) == ["colonnes exactes, aucune identité"]


def test_decisions_invalides(gx):
    from quality.controles import valider

    df = _decisions()
    df.loc[0, "decision"] = "peut-etre"
    df.loc[1, "score"] = 1.5
    assert _rates(valider(df, "decisions")) == ["décision connue", "score entre 0 et 1"]


def test_un_seul_jour(gx, tmp_path):
    from quality.controles import charger

    _ecrire(_transactions(), tmp_path / "transactions")
    assert len(charger(str(tmp_path / "transactions"), jour="2019-01-02")) == 2


def test_programme_code_de_sortie(gx, tmp_path, capsys):
    from quality.controles import main

    _ecrire(_transactions(), tmp_path / "transactions")
    assert main(["--racine", str(tmp_path), "--rapport", str(tmp_path / "rapport.json")]) == 0
    sortie = capsys.readouterr().out
    assert "decisions : pas encore de données" in sortie
    assert "Qualité : OK" in sortie

    mauvais = _transactions()
    mauvais.loc[0, "amount"] = -1.0
    _ecrire(mauvais, tmp_path / "autre" / "transactions")
    assert main(["--racine", str(tmp_path / "autre"), "--tables", "transactions"]) == 1
    assert "ÉCHEC montant positif" in capsys.readouterr().out
