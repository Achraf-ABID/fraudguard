"""Tests de l'outillage du test de charge (M1-08) : paiements envoyés, jeton, verdict, API locale.

Le test de charge lui-même (Locust) se lance à la main : tests/load/README.md.
"""

import csv

import pytest

from api.schemas import Transaction
from tests.load.donnees import depuis_sparkov, jeton, paiements, synthetiques
from tests.load.verifier import juger, lire, main

ENTETE_LOCUST = ["Type", "Name", "Request Count", "Failure Count", "Median Response Time",
                 "Average Response Time", "Min Response Time", "Max Response Time", "Average Content Size",
                 "Requests/s", "Failures/s", "50%", "66%", "75%", "80%", "90%", "95%", "98%", "99%", "99.9%",
                 "99.99%", "100%"]


def stats_locust(chemin, requetes=49332, erreurs=0, debit=548.1, p95=150, nom="/score"):
    ligne = {k: "0" for k in ENTETE_LOCUST}
    ligne.update({"Type": "POST", "Name": nom, "Request Count": str(requetes), "Failure Count": str(erreurs),
                  "Requests/s": str(debit), "50%": "61", "95%": str(p95), "99%": "180", "Max Response Time": "340"})
    total = dict(ligne, Type="", Name="Aggregated")
    with open(chemin, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ENTETE_LOCUST)
        w.writeheader()
        w.writerow(ligne)
        w.writerow(total)
    return chemin


# ---------- paiements ----------

def test_paiements_synthetiques_au_format_du_contrat():
    lot = synthetiques(500)
    for p in lot:
        Transaction(**p)  # même validation que /score
    assert len({p["transaction_id"] for p in lot}) == 500
    assert len({p["card_id"] for p in lot}) > 100  # plusieurs paiements par carte : l'historique sert


def test_paiements_depuis_sparkov(tmp_path):
    colonnes = ["trans_date_trans_time", "cc_num", "merchant", "category", "amt", "first", "last", "gender",
                "street", "city", "state", "zip", "lat", "long", "city_pop", "job", "dob", "trans_num",
                "unix_time", "merch_lat", "merch_long", "is_fraud"]
    chemin = tmp_path / "fraudTest.csv"
    with open(chemin, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["", *colonnes])
        for i in range(5):
            w.writerow([i, "2020-06-21 12:14:25", "2291163933867244", "fraud_Kirlin and Sons", "personal_care",
                        "2.86", "Jeff", "Elliott", "M", "351 Darlene Green", "Columbia", "SC", "29209",
                        "33.9659", "-80.9355", "333497", "Mechanical engineer", "1968-03-19", f"num{i}",
                        "1371816865", "33.986391", "-81.200714", "0"])
    lot = depuis_sparkov(chemin, 3, sel="sel-de-test")
    assert len(lot) == 3
    for p in lot:
        Transaction(**p)
        assert "2291163933867244" not in str(p) and "Jeff" not in str(p)  # carte cachée, aucune identité
    assert lot[0]["transaction_id"] == "num0"


def test_paiements_sans_csv(monkeypatch, tmp_path):
    monkeypatch.setenv("FG_CSV", str(tmp_path / "absent.csv"))
    lot, origine = paiements(50)
    assert origine == "synthetiques" and len(lot) == 50


def test_jeton_fourni(monkeypatch):
    monkeypatch.setenv("FG_JETON", "abc")
    assert jeton() == "abc"


# ---------- verdict ----------

def test_verdict_ok(tmp_path, capsys):
    assert main([str(stats_locust(tmp_path / "s.csv"))]) == 0
    assert "Test de charge : OK" in capsys.readouterr().out


@pytest.mark.parametrize(("debit", "p95", "erreurs", "rate"), [
    (361, 150, 0, "débit"),
    (548, 250, 0, "p95"),
    (548, 150, 1000, "erreurs"),
])
def test_verdict_echec(tmp_path, debit, p95, erreurs, rate):
    stats = lire(stats_locust(tmp_path / "s.csv", debit=debit, p95=p95, erreurs=erreurs))
    rates = [nom for nom, ok, _ in juger(stats) if not ok]
    assert len(rates) == 1 and rates[0].startswith(rate)
    assert main([str(tmp_path / "s.csv")]) == 1


def test_verdict_fichier_invalide(tmp_path, capsys):
    assert main([str(tmp_path / "absent.csv")]) == 2
    assert main([str(stats_locust(tmp_path / "s.csv", nom="/health"))]) == 2
    assert "/score" in capsys.readouterr().err


def test_rapport_markdown(tmp_path):
    sortie = tmp_path / "r.md"
    main([str(stats_locust(tmp_path / "s.csv")), "--rapport", str(sortie)])
    texte = sortie.read_text(encoding="utf-8")
    assert "| débit ≥ 500 paiements/s | 548 /s | oui |" in texte


# ---------- API locale ----------

def test_api_locale_accepte_le_jeton_de_test(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from fastapi.testclient import TestClient

    from tests.load.api_locale import (
        VARIABLE_CLE,
        application,
        creer_cle,
        jeton_de_test,
    )

    cle = creer_cle(tmp_path / "cle.pem")
    monkeypatch.setenv(VARIABLE_CLE, str(tmp_path / "cle.pem"))
    client = TestClient(application())
    corps = synthetiques(1)[0]
    r = client.post("/score", json=corps, headers={"Authorization": f"Bearer {jeton_de_test(cle)}"})
    assert r.status_code == 200 and r.json()["decision"] in ("accepter", "3ds", "refuser")
    assert client.post("/score", json=corps, headers={"Authorization": "Bearer faux"}).status_code == 401
