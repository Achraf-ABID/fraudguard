"""Tests du contrat Avro contracts/transaction.avsc (M1-01)."""

import json
from pathlib import Path

AVSC = Path(__file__).resolve().parents[1] / "contracts" / "transaction.avsc"

CHAMPS_ATTENDUS = {
    "transaction_id",
    "card_id",
    "tenant_id",
    "event_time",
    "amount",
    "category",
    "merchant",
    "merch_lat",
    "merch_long",
    "distance_km",
    "city_pop",
    "schema_version",
}

# Kafka ne doit jamais voir d'identité ni l'étiquette de fraude
CHAMPS_INTERDITS = {
    "cc_num",
    "first",
    "last",
    "street",
    "city",
    "zip",
    "lat",
    "long",
    "dob",
    "job",
    "gender",
    "is_fraud",
}


def _schema():
    return json.loads(AVSC.read_text(encoding="utf-8"))


def _noms():
    return {champ["name"] for champ in _schema()["fields"]}


def test_contrat_est_un_record():
    schema = _schema()
    assert schema["type"] == "record"
    assert schema["name"] == "Transaction"
    assert schema["namespace"] == "fraudguard"


def test_champs_attendus():
    assert _noms() == CHAMPS_ATTENDUS


def test_aucun_champ_interdit():
    assert not (_noms() & CHAMPS_INTERDITS)


def test_schema_version_a_une_valeur_par_defaut():
    champ = next(c for c in _schema()["fields"] if c["name"] == "schema_version")
    assert champ["default"] == 1
