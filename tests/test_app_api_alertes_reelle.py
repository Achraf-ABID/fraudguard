"""M4-09 : la page Alertes face aux vrais endpoints de M2-12 (/alerts, PATCH /alerts, /cards/{id}/block).

Les alertes sont fabriquées par le service M4-04 (alerts/construction.py), comme en production.
Le client du site doit recevoir les mêmes champs que le mode démo, et les erreurs que la page affiche.
"""

import importlib
import time
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

pytest.importorskip("api.routes_operations", reason="endpoints M2-12 pas encore fusionnés")

from fastapi.testclient import TestClient

from alerts.construction import construire_alerte
from api import auth
from api.main import app
from app.client import ApiClient, ApiError
from app.demo import DemoApi

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
MESSAGE = {"tenant_id": "banque-demo", "transaction_id": "t1", "card_id": "carte-a", "event_time": 1764470000000,
           "amount": 949.0, "category": "shopping_net", "merchant": "M1", "decision": "3ds", "score": 0.62,
           "seuils": {"seuil_3ds": 0.5, "seuil_refus": 0.85},
           "raisons": [{"feature": "amount", "impact": 0.2, "libelle": "Montant élevé (949 $)"}],
           "model_version": "regles-v0", "contexte_carte": {"statut": "active", "nb_tx_24h": 3}}


@pytest.fixture(autouse=True)
def donnees(monkeypatch):
    depots = importlib.import_module("api.depots")
    monkeypatch.setattr(auth, "_signing_key", lambda t: KEY.public_key())
    clients = depots.ClientsMemoire()
    clients.ajouter_client(client_id=102, tenant_id="banque-demo", prenom="Camille", nom="Garcia", ville="Metz",
                           tranche_age="30-39")
    clients.ajouter_carte(card_id="carte-a", client_id=102, tenant_id="banque-demo", derniers_4="1234")
    alertes = depots.AlertesMemoire()
    alertes.alertes.append(construire_alerte(MESSAGE, 1, datetime.now(UTC)))  # document écrit par M4-04
    nouveaux = {"clients": clients, "alertes": alertes, "audit": depots.AuditMemoire(),
                "cartes": importlib.import_module("api.cartes").EtatCartesMemoire()}
    anciens = {nom: getattr(app.state, nom, None) for nom in nouveaux}
    for nom, valeur in nouveaux.items():
        setattr(app.state, nom, valeur)
    yield
    for nom, valeur in anciens.items():
        setattr(app.state, nom, valeur)


def api(role="analyste"):
    maintenant = int(time.time())
    jeton = jwt.encode({"iss": auth.ISSUER, "aud": [auth.API_AUDIENCE], "sub": role, "preferred_username": role,
                        "iat": maintenant, "exp": maintenant + 300, "realm_access": {"roles": [role]},
                        "tenant_id": "banque-demo"}, KEY, algorithm="RS256")
    return ApiClient("http://testserver", jeton=lambda: jeton, http=TestClient(app))


def demo():
    d = DemoApi("analyste")
    return d, d.alertes()["items"][0]["alert_id"]


def test_file_et_detail_memes_champs_que_la_demo():
    d, alert_id = demo()
    vraie = api().alertes()
    assert set(vraie) == set(d.alertes())
    assert set(vraie["items"][0]) == set(d.alertes()["items"][0])
    assert set(api().alerte("a-1")) == set(d.alerte(alert_id))
    assert "tenant_id" not in api().alerte("a-1")


def test_traiter_puis_deja_traitee():
    d, alert_id = demo()
    r = api().traiter_alerte("a-1", "confirmee", "Client joint")
    assert set(r) == set(d.traiter_alerte(alert_id, "confirmee", "Client joint"))
    assert (r["statut"], r["traitee_par"]) == ("confirmee", "analyste")
    with pytest.raises(ApiError) as e:
        api().traiter_alerte("a-1", "fausse_alerte")
    assert e.value.status == 409


def test_commentaire_limite_comme_la_page():
    """La page limite le commentaire à 500 caractères : c'est la limite de l'API, et la démo fait pareil."""
    with pytest.raises(ApiError) as e:
        api().traiter_alerte("a-1", "confirmee", "x" * 501)
    assert e.value.status == 422
    d, alert_id = demo()
    with pytest.raises(ApiError):
        d.traiter_alerte(alert_id, "confirmee", "x" * 501)
    assert api().traiter_alerte("a-1", "confirmee", "x" * 500)["statut"] == "confirmee"


def test_bloquer_la_carte_avec_le_numero_d_alerte():
    d, _ = demo()
    r = api().bloquer_carte("carte-a", motif="a-1")
    assert set(r) == set(d.bloquer_carte(next(iter(d._cartes)), motif="a-1"))
    with pytest.raises(ApiError) as e:
        api().bloquer_carte("carte-a", motif="a-1")
    assert e.value.status == 409


@pytest.mark.parametrize(("appel", "code"), [
    (lambda: api("testeur").traiter_alerte("a-1", "confirmee"), 403),
    (lambda: api("testeur").bloquer_carte("carte-a", "a-1"), 403),
    (lambda: api().alerte("a-999"), 404),
    (lambda: api().bloquer_carte("carte-inconnue", "a-1"), 404),
])
def test_erreurs_affichees_par_la_page(appel, code):
    with pytest.raises(ApiError) as e:
        appel()
    assert e.value.status == code and e.value.message
