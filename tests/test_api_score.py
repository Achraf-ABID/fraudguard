"""Tests M2-04 : POST /score, /health, format d'erreur, règles et consommateur Kafka."""

import time
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth
from api.cartes import EtatCartesMemoire
from api.consumer import Latences, traiter
from api.decision import appliquer_seuils, decider
from api.main import app
from api.regles import ModeleRegles
from api.schemas import Transaction

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SEUILS = {"seuil_3ds": 0.50, "seuil_refus": 0.85}


@pytest.fixture(autouse=True)
def cle_de_test(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    app.state.cartes = EtatCartesMemoire()
    app.state.seuils = dict(SEUILS)


def jeton(roles=("testeur",), tenant="banque-demo"):
    now = int(time.time())
    return jwt.encode(
        {"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": "u1", "preferred_username": "testeur",
         "iat": now, "exp": now + 300, "realm_access": {"roles": list(roles)}, "tenant_id": tenant},
        KEY, algorithm="RS256",
    )


def ms(heure: int, minute: int = 15, jour: int = 30) -> int:
    return int(datetime(2026, 11, jour, heure, minute, tzinfo=UTC).timestamp() * 1000)


def historique(cartes, instants, montant=50.0, card_id="carte-1", tenant="banque-demo"):
    """Ajoute des paiements passés à la carte (comme si l'API les avait déjà décidés)."""
    for i, t in enumerate(instants):
        cartes.enregistrer(tenant, Transaction(**tx(transaction_id=f"passe-{i}", card_id=card_id, event_time=t,
                                                    amount=montant)))


def tx(**champs) -> dict:
    base = {"transaction_id": "t1", "card_id": "carte-1", "tenant_id": "banque-demo", "event_time": ms(14),
            "amount": 42.5, "category": "gas_transport", "merchant": "Rippin", "merch_lat": 36.0,
            "merch_long": -82.0, "distance_km": 12.3, "city_pop": 3495, "schema_version": 1}
    return {**base, **champs}


client = TestClient(app)


def post_score(corps, token=None):
    headers = {"Authorization": f"Bearer {token or jeton()}"}
    return client.post("/score", json=corps, headers=headers)


# --- HTTP -------------------------------------------------------------------

def test_health_public():
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["statut"] == "ok"


def test_score_paiement_ordinaire_accepte():
    historique(app.state.cartes, [ms(14, jour=j) for j in range(20, 25)])  # 5 paiements de 50 $, jours passés
    r = post_score(tx())
    assert r.status_code == 200
    corps = r.json()
    assert corps["decision"] == "accepter"
    assert corps["transaction_id"] == "t1"
    assert len(corps["raisons"]) == 3
    assert corps["model_version"] == "regles-v0"
    assert corps["seuils"] == SEUILS
    assert corps["latence_ms"] >= 0


def test_score_paiement_suspect():
    historique(app.state.cartes, [ms(1, m) for m in (20, 30, 40, 50)])  # 4 paiements dans l'heure
    r = post_score(tx(amount=900.0, event_time=ms(2), category="shopping_net", distance_km=450))
    corps = r.json()
    assert corps["decision"] == "refuser"
    assert corps["raisons"][0]["feature"] == "amount_vs_mean_30d"
    impacts = [x["impact"] for x in corps["raisons"]]
    assert impacts == sorted(impacts, reverse=True)


def test_carte_bloquee_refusee_sans_modele():
    app.state.cartes.definir("banque-demo", "carte-1", statut="bloquee")
    corps = post_score(tx()).json()
    assert corps["decision"] == "refuser" and corps["score"] == 1.0
    assert [x["feature"] for x in corps["raisons"]] == ["carte_bloquee"]


def test_carte_inconnue_signalee():
    corps = post_score(tx(card_id="jamais-vue")).json()
    assert len(corps["raisons"]) == 3
    assert corps["raisons"][-1]["feature"] == "carte_sans_historique"


def test_tenant_du_jeton_prioritaire():
    """La carte bloquée chez banque-demo ne l'est pas chez une autre banque, même si le corps ment."""
    app.state.cartes.definir("banque-demo", "carte-1", statut="bloquee")
    corps = post_score(tx(tenant_id="banque-demo"), token=jeton(tenant="banque-b")).json()
    features = [x["feature"] for x in corps["raisons"]]
    assert "carte_bloquee" not in features
    assert features[-1] == "carte_sans_historique"


@pytest.mark.parametrize("roles,attendu", [(("analyste",), 200), (("superviseur",), 200), (("admin",), 403)])
def test_roles(roles, attendu):
    assert post_score(tx(), token=jeton(roles=roles)).status_code == attendu


def test_sans_jeton_format_erreur():
    r = client.post("/score", json=tx())
    assert r.status_code == 401
    err = r.json()["error"]
    assert err["code"] == "non_authentifie" and err["message"] and err["request_id"]


def test_champ_manquant_422():
    corps = tx()
    del corps["amount"]
    r = post_score(corps)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "donnees_invalides"
    assert "amount" in r.json()["error"]["message"]


# --- Logique ----------------------------------------------------------------

@pytest.mark.parametrize("score,attendu", [(0.1, "accepter"), (0.5, "3ds"), (0.84, "3ds"), (0.85, "refuser"), (1.0, "refuser")])
def test_seuils(score, attendu):
    assert appliquer_seuils(score, SEUILS) == attendu


def test_regles_score_borne():
    modele = ModeleRegles()
    pire = Transaction(**tx(amount=10_000, event_time=ms(23), category="misc_net", distance_km=900))
    score, raisons = modele.evaluer(pire, {"montant_moyen_30j": 20.0, "nb_tx_1h": 9})
    assert 0 <= score <= 0.99
    assert all(r["libelle"] for r in raisons)


def test_decider_latence_mesuree():
    resultat = decider(Transaction(**tx()), "banque-demo", EtatCartesMemoire(), ModeleRegles(), SEUILS)
    assert resultat["latence_ms"] < 50


# --- Consommateur Kafka -----------------------------------------------------

def test_consumer_traiter_ajoute_tenant_et_carte():
    sortie = traiter(tx(), EtatCartesMemoire(), ModeleRegles(), SEUILS)
    assert sortie["tenant_id"] == "banque-demo" and sortie["card_id"] == "carte-1"
    assert sortie["decision"] in {"accepter", "3ds", "refuser"}
    assert len(sortie["raisons"]) == 3


# Champs que M4-04 (alerts/construction.py) exige dans « decisions »
CHAMPS_ALERTE = ("tenant_id", "transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                 "decision", "score", "seuils", "raisons", "model_version")


def test_consumer_message_suffit_pour_une_alerte():
    cartes = EtatCartesMemoire()
    historique(cartes, [ms(1, m) for m in (20, 30, 40, 50)] + [ms(h, jour=29) for h in (8, 10, 12, 14, 16)])
    sortie = traiter(tx(amount=900.0, event_time=ms(2), category="shopping_net"), cartes, ModeleRegles(), SEUILS)
    assert all(sortie.get(c) is not None for c in CHAMPS_ALERTE)
    assert (sortie["amount"], sortie["category"], sortie["merchant"]) == (900.0, "shopping_net", "Rippin")
    assert sortie["contexte_carte"] == {"statut": "active", "nb_tx_1h": 4, "nb_tx_24h": 9, "montant_moyen_30j": 50.0}
    assert "UTC" in next(r["libelle"] for r in sortie["raisons"] if r["feature"] == "hour")


def test_consumer_sans_contexte_si_carte_inconnue():
    sortie = traiter(tx(card_id="inconnue"), EtatCartesMemoire(), ModeleRegles(), SEUILS)
    assert "contexte_carte" not in sortie


def test_latences_p95():
    lat = Latences(tous=20)
    lignes = [lat.ajouter(float(i)) for i in range(1, 21)]
    assert lignes[:-1] == [None] * 19
    assert "p95" in lignes[-1]
