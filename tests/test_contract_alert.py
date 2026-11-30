"""Tests du contrat JSON Schema contracts/alert.schema.json (M4-01)."""

import copy
import json
from pathlib import Path

import pytest

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "contracts" / "alert.schema.json"
AVSC_PATH = Path(__file__).resolve().parents[1] / "contracts" / "transaction.avsc"

# Une alerte ne contient jamais d'identité ni l'étiquette de fraude
CHAMPS_INTERDITS = {
    "cc_num", "first", "last", "nom", "prenom", "street", "adresse", "city", "zip",
    "lat", "long", "dob", "date_naissance", "job", "metier", "gender", "is_fraud",
}

# Champs du paiement recopiés depuis le contrat Avro (mêmes noms)
CHAMPS_DU_PAIEMENT = {"transaction_id", "card_id", "tenant_id", "event_time", "amount", "category", "merchant"}


def _schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _exemple():
    return copy.deepcopy(_schema()["examples"][0])


# --- Structure (sans dépendance) -------------------------------------------


def test_schema_est_un_objet_ferme():
    schema = _schema()
    assert schema["$schema"].endswith("2020-12/schema")
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False


def test_champs_requis_sont_decrits():
    schema = _schema()
    assert set(schema["required"]) <= set(schema["properties"])


def test_aucun_champ_interdit():
    assert not (set(_schema()["properties"]) & CHAMPS_INTERDITS)


def test_memes_noms_que_le_contrat_avro():
    avro = {c["name"] for c in json.loads(AVSC_PATH.read_text(encoding="utf-8"))["fields"]}
    assert CHAMPS_DU_PAIEMENT <= avro
    assert CHAMPS_DU_PAIEMENT <= set(_schema()["properties"])


def test_valeurs_alignees_sur_le_contrat_api():
    props = _schema()["properties"]
    assert props["decision"]["enum"] == ["3ds", "refuser"]
    assert props["statut"]["enum"] == ["ouverte", "confirmee", "fausse_alerte"]
    assert set(props["seuils"]["required"]) == {"seuil_3ds", "seuil_refus"}
    assert set(props["raisons"]["items"]["required"]) == {"feature", "impact", "libelle"}


# --- Validation (bibliothèque jsonschema) ----------------------------------

jsonschema = pytest.importorskip("jsonschema")


def _valider(doc):
    validator = jsonschema.Draft202012Validator(_schema(), format_checker=jsonschema.FormatChecker())
    return [e.message for e in validator.iter_errors(doc)]


def test_schema_lui_meme_est_valide():
    jsonschema.Draft202012Validator.check_schema(_schema())


def test_exemple_est_valide():
    assert _valider(_exemple()) == []


def test_alerte_traitee_valide():
    doc = _exemple()
    doc.update(statut="confirmee", traitee_par="analyste", traitee_le="2026-11-30T14:02:00Z",
               commentaire="Client joint : il ne reconnaît pas le paiement.")
    assert _valider(doc) == []


def test_carte_bloquee_une_seule_raison():
    doc = _exemple()
    doc.update(decision="refuser", score=1.0,
               raisons=[{"feature": "carte_bloquee", "impact": 1.0, "libelle": "Carte déjà bloquée"}])
    assert _valider(doc) == []


@pytest.mark.parametrize("champ", ["nom", "adresse", "is_fraud", "cc_num"])
def test_refuse_un_champ_personnel(champ):
    doc = _exemple()
    doc[champ] = "x"
    assert _valider(doc)


@pytest.mark.parametrize("champ", ["alert_id", "card_id", "score", "statut", "raisons"])
def test_refuse_un_champ_manquant(champ):
    doc = _exemple()
    del doc[champ]
    assert _valider(doc)


def test_refuse_decision_accepter():
    doc = _exemple()
    doc["decision"] = "accepter"
    assert _valider(doc)


def test_refuse_score_hors_bornes():
    doc = _exemple()
    doc["score"] = 1.2
    assert _valider(doc)


def test_refuse_alerte_ouverte_deja_traitee():
    doc = _exemple()
    doc["traitee_par"] = "analyste"
    assert _valider(doc)


def test_refuse_alerte_traitee_sans_auteur():
    doc = _exemple()
    doc["statut"] = "fausse_alerte"
    assert _valider(doc)


def test_refuse_trop_de_raisons():
    doc = _exemple()
    doc["raisons"] = doc["raisons"] * 2
    assert _valider(doc)


def test_refuse_tenant_mal_forme():
    doc = _exemple()
    doc["tenant_id"] = "Banque Demo"
    assert _valider(doc)
