"""Tests des 5 scénarios de démo (M5-06) : format, chronologie, heure locale, rejeu."""

from datetime import UTC, datetime

import pytest

from ml.scenarios import SCENARIOS, construire

MAINTENANT = datetime(2020, 12, 15, 12, 0, tzinfo=UTC)
CLES_CONTRAT = {"transaction_id", "card_id", "event_time", "amount", "category", "merchant", "merch_lat",
                "merch_long", "distance_km", "city_pop", "schema_version"}


def test_cinq_scenarios_complets():
    assert len(SCENARIOS) == 5
    for s in SCENARIOS.values():
        assert {"titre", "texte", "icone", "teinte", "etapes"} <= set(s)
        assert all(e[-1] in {"accepter", "alerte"} for e in s["etapes"])
    attendus = {e[-1] for s in SCENARIOS.values() for e in s["etapes"]}
    assert attendus == {"accepter", "alerte"}  # la démo montre les deux


@pytest.mark.parametrize("nom", list(SCENARIOS))
def test_paiements_au_format_du_contrat_et_dans_l_ordre(nom):
    p = construire(nom, MAINTENANT)
    assert all(set(x["tx"]) == CLES_CONTRAT for x in p)
    temps = [x["tx"]["event_time"] for x in p]
    assert temps == sorted(temps)
    assert len({x["tx"]["card_id"] for x in p}) == 1
    roles = [x["role"] for x in p]
    assert roles[: roles.index("etape")] == ["historique"] * roles.index("etape")  # historique puis étapes
    assert roles.count("etape") == len(SCENARIOS[nom]["etapes"])
    assert max(temps) <= int(MAINTENANT.timestamp() * 1000)


@pytest.mark.parametrize("nom", list(SCENARIOS))
def test_etapes_definies_dans_l_ordre(nom):
    cles = [(-j, h, m) for j, h, m, *_ in SCENARIOS[nom]["etapes"]]
    assert cles == sorted(cles)


@pytest.mark.parametrize("heure", [0, 2, 9, 12, 23])
def test_jamais_dans_le_futur_et_heures_conservees(heure):
    maintenant = datetime(2020, 12, 15, heure, 30, tzinfo=UTC)
    for nom, s in SCENARIOS.items():
        etapes = [x["tx"] for x in construire(nom, maintenant) if x["role"] == "etape"]
        assert max(t["event_time"] for t in etapes) <= maintenant.timestamp() * 1000
        heures = [datetime.fromtimestamp(t["event_time"] / 1000, UTC).hour for t in etapes]
        assert heures == [e[1] for e in s["etapes"]]


def test_heure_locale_transmise_telle_quelle():
    nuit = [x for x in construire("nuit_en_ligne", MAINTENANT) if x["role"] == "etape"][-1]["tx"]
    assert datetime.fromtimestamp(nuit["event_time"] / 1000, UTC).hour == 2
    assert nuit["amount"] == 949.0


def test_historique_ordinaire_sur_30_jours():
    p = construire("normal", MAINTENANT)
    hist = [x["tx"] for x in p if x["role"] == "historique"]
    assert len(hist) >= 40
    heures = {datetime.fromtimestamp(t["event_time"] / 1000, UTC).hour for t in hist}
    assert heures <= set(range(8, 21))  # que des paiements de journée
    assert max(t["amount"] for t in hist) < 100


def test_rejouer_compare_aux_attendus():
    pytest.importorskip("pandas")
    from ml.scenarios import rejouer

    class Faux:
        version = "faux"

        def evaluer(self, tx, profil):  # « fraude » si gros montant de nuit
            heure = profil["features"]["heure"]
            return (0.95 if tx["amount"] > 200 and (heure >= 22 or heure <= 3) else 0.05), [{"libelle": "x"}]

    r = rejouer("nuit_en_ligne", Faux(), {"seuil_3ds": 0.5, "seuil_refus": 0.85}, MAINTENANT)
    assert [x["decision"] for x in r] == ["accepter", "refuser"]
    assert all(x["conforme"] for x in r)
