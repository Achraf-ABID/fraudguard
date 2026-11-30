"""Tests de la transformation Sparkov -> message Transaction (M1-04)."""

import json
from pathlib import Path

import pytest

from ingestion.transform import card_id, distance_km, event_time_ms, transformer

AVSC = Path(__file__).resolve().parents[1] / "contracts" / "transaction.avsc"

# Une vraie forme de ligne Sparkov (valeurs fictives)
LIGNE = {
    "": "0",
    "trans_date_trans_time": "2019-01-01 00:00:18",
    "cc_num": "2703186189652095",
    "merchant": "fraud_Rippin, Kub and Mann",
    "category": "misc_net",
    "amt": "4.97",
    "first": "Jennifer",
    "last": "Banks",
    "gender": "F",
    "street": "561 Perry Cove",
    "city": "Moravian Falls",
    "state": "NC",
    "zip": "28654",
    "lat": "36.0788",
    "long": "-81.1781",
    "city_pop": "3495",
    "job": "Psychologist, counselling",
    "dob": "1988-03-09",
    "trans_num": "0b242abb623afc578575680df30655b9",
    "unix_time": "1325376018",
    "merch_lat": "36.011293",
    "merch_long": "-82.048315",
    "is_fraud": "0",
}

SEL = "sel-de-test"


def test_message_respecte_le_contrat():
    message = transformer(LIGNE, SEL, "banque_a")
    champs = {c["name"] for c in json.loads(AVSC.read_text(encoding="utf-8"))["fields"]}
    assert set(message) == champs


def test_aucune_identite_ni_etiquette():
    message = transformer(LIGNE, SEL, "banque_a")
    texte = json.dumps(message)
    for valeur in ("2703186189652095", "Jennifer", "Banks", "Perry Cove", "1988-03-09", "Psychologist"):
        assert valeur not in texte
    assert "is_fraud" not in message


def test_card_id_stable_et_dependant_du_sel():
    assert card_id("123", SEL) == card_id("123", SEL)
    assert card_id("123", SEL) != card_id("123", "autre-sel")
    assert len(card_id("123", SEL)) == 64


def test_sel_vide_refuse():
    with pytest.raises(ValueError):
        card_id("123", "")


def test_valeurs_converties():
    message = transformer(LIGNE, SEL, "banque_a")
    assert message["amount"] == 4.97
    assert message["city_pop"] == 3495
    assert message["event_time"] == 1546300818000
    assert message["tenant_id"] == "banque_a"


def test_distance_km():
    assert distance_km(0, 0, 0, 0) == 0
    # Paris -> Lyon : environ 392 km
    assert 385 < distance_km(48.8566, 2.3522, 45.7640, 4.8357) < 400
    assert 75 < transformer(LIGNE, SEL, "banque_a")["distance_km"] < 85


def test_event_time_ms():
    assert event_time_ms("1970-01-01 00:00:01") == 1000


def test_colonne_manquante():
    ligne = dict(LIGNE)
    del ligne["amt"]
    with pytest.raises(KeyError):
        transformer(ligne, SEL, "banque_a")
