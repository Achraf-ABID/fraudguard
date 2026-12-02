"""Tests du service des alertes (M4-04) : decisions (Kafka) -> alertes (MongoDB)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from alerts.construction import MessageIncomplet, construire_alerte
from alerts.consumer import traiter
from alerts.stockage import StockageAlertes

SCHEMA = Path(__file__).resolve().parents[1] / "contracts" / "alert.schema.json"
MAINTENANT = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)


def decision(**champs):
    """Un message « decisions » complet (sortie de /score + contexte du paiement)."""
    return {
        "transaction_id": "2da90c7d", "card_id": "9f2c41", "tenant_id": "banque-demo", "event_time": 1764470000000,
        "amount": 949.0, "category": "shopping_net", "merchant": "Rippin, Kub and Mann",
        "decision": "3ds", "score": 0.62, "seuils": {"seuil_3ds": 0.5, "seuil_refus": 0.85},
        "raisons": [{"feature": "amount", "impact": 0.2, "libelle": "Montant élevé (949 $)"},
                    {"feature": "hour", "impact": 0.2, "libelle": "Paiement de nuit (2 h)"},
                    {"feature": "carte_sans_historique", "impact": 0.0, "libelle": "Carte inconnue"}],
        "model_version": "regles-v0", "latence_ms": 0.4, **champs,
    }


class FausseCollection:
    """Juste ce qu'il faut de pymongo pour les tests."""

    def __init__(self):
        self.docs, self.index = [], []

    def create_index(self, cles, **options):
        self.index.append((cles, options))

    def find_one(self, filtre):
        return next((d for d in self.docs if all(d.get(k) == v for k, v in filtre.items())), None)

    def insert_one(self, doc):
        self.docs.append(doc)

    def find_one_and_update(self, filtre, maj, upsert=False, return_document=False):
        doc = self.find_one(filtre)
        if doc is None:
            doc = {**filtre, "valeur": 0}
            self.docs.append(doc)
        doc["valeur"] += maj["$inc"]["valeur"]
        return doc


@pytest.fixture
def stockage():
    s = StockageAlertes(FausseCollection(), FausseCollection())
    s.creer_index()
    return s


def test_construire_une_alerte():
    a = construire_alerte(decision(), 8812, MAINTENANT)
    assert a["alert_id"] == "a-8812"
    assert (a["statut"], a["traitee_par"], a["traitee_le"], a["commentaire"]) == ("ouverte", None, None, None)
    assert a["cree_le"] == "2026-12-02T09:30:00Z"
    assert (a["amount"], a["merchant"], a["decision"]) == (949.0, "Rippin, Kub and Mann", "3ds")
    assert "latence_ms" not in a  # mesure technique, pas dans le contrat


def test_alerte_conforme_au_contrat():
    jsonschema = pytest.importorskip("jsonschema")
    validateur = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    for d in (decision(), decision(decision="refuser", score=1.0,
                                   raisons=[{"feature": "carte_bloquee", "impact": 1.0, "libelle": "Carte bloquée"}]),
              decision(contexte_carte={"statut": "active", "nb_tx_24h": 6, "montant_moyen_30j": 54.2})):
        assert not list(validateur.iter_errors(construire_alerte(d, 1, MAINTENANT)))


def test_message_actuel_de_l_api_est_incomplet():
    """Message publié par api/consumer.py (PR #12) : il manque montant, catégorie et commerçant."""
    actuel = {k: v for k, v in decision().items() if k not in ("amount", "category", "merchant")}
    with pytest.raises(MessageIncomplet) as e:
        construire_alerte(actuel, 1, MAINTENANT)
    assert e.value.manquants == ["amount", "category", "merchant"]


def test_accepter_ne_cree_pas_d_alerte(stockage):
    assert stockage.enregistrer(decision(decision="accepter", score=0.1)) is None
    assert stockage.collection.docs == []


def test_enregistrer_et_numeroter(stockage):
    a1 = stockage.enregistrer(decision(), MAINTENANT)
    a2 = stockage.enregistrer(decision(transaction_id="autre", decision="refuser", score=0.9), MAINTENANT)
    assert (a1["alert_id"], a2["alert_id"]) == ("a-1", "a-2")
    assert len(stockage.collection.docs) == 2


def test_message_rejoue_par_kafka_sans_doublon(stockage):
    stockage.enregistrer(decision(), MAINTENANT)
    assert stockage.enregistrer(decision(), MAINTENANT) is None
    assert len(stockage.collection.docs) == 1


def test_meme_paiement_autre_banque_garde_son_alerte(stockage):
    stockage.enregistrer(decision(), MAINTENANT)
    assert stockage.enregistrer(decision(tenant_id="banque-b"), MAINTENANT) is not None


def test_index_un_par_paiement(stockage):
    noms = {opts["name"]: opts.get("unique", False) for _, opts in stockage.collection.index}
    assert noms["un_par_paiement"] is True
    assert "file_a_traiter" in noms


def test_journal_du_consommateur(stockage):
    assert traiter(stockage, json.dumps(decision())).startswith("Alerte a-1 créée (3ds")
    assert traiter(stockage, json.dumps(decision(decision="accepter", transaction_id="x"))) == ""
    assert "illisible" in traiter(stockage, b"pas du json")
    incomplet = json.dumps({k: v for k, v in decision(transaction_id="y").items() if k != "merchant"})
    ligne = traiter(stockage, incomplet)
    assert "merchant" in ligne and "Rippin" not in ligne
