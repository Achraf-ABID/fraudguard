"""Tests de l'extraction des clients fictifs (M1-05)."""

from datetime import date

import pytest

from ingestion.transform import card_id
from oltp.clients import age, extraire_clients, tranche_age

SEL = "sel-de-test"


def ligne(cc_num, prenom="Jennifer", dob="1988-03-09"):
    return {
        "cc_num": cc_num,
        "first": prenom,
        "last": "Banks",
        "street": "561 Perry Cove",
        "city": "Moravian Falls",
        "state": "NC",
        "zip": "28654",
        "dob": dob,
        "job": "Psychologist, counselling",
        "amt": "4.97",
    }


def test_une_fiche_par_carte():
    lignes = [ligne("2703186189652095"), ligne("2703186189652095"), ligne("630423337322")]
    assert len(extraire_clients(lignes, SEL)) == 2


def test_meme_card_id_que_le_simulateur():
    fiche = extraire_clients([ligne("2703186189652095")], SEL)[0]
    assert fiche["card_id"] == card_id("2703186189652095", SEL)
    assert fiche["derniers_4"] == "2095"


def test_contenu_de_la_fiche():
    fiche = extraire_clients([ligne("2703186189652095")], SEL)[0]
    assert fiche["prenom"] == "Jennifer"
    assert fiche["adresse"] == "561 Perry Cove, 28654 Moravian Falls, NC"
    assert fiche["ville"] == "Moravian Falls"
    assert fiche["tranche_age"] == "30-39"
    assert "cc_num" not in fiche


def test_age():
    ref = date(2020, 12, 31)
    assert age("1988-03-09", ref) == 32
    assert age("2000-12-31", ref) == 20
    assert age("2001-01-01", ref) == 19


@pytest.mark.parametrize(
    ("dob", "tranche"),
    [("2000-06-01", "18-29"), ("1985-06-01", "30-39"), ("1962-06-01", "50-59"), ("1940-06-01", "70+")],
)
def test_tranche_age(dob, tranche):
    assert tranche_age(dob) == tranche


def test_colonne_manquante():
    incomplete = ligne("123")
    del incomplete["dob"]
    with pytest.raises(KeyError):
        extraire_clients([incomplete], SEL)
