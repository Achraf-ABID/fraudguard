"""Transformer un message du topic « decisions » en document d'alerte (M4-04).

Le document suit contracts/alert.schema.json (M4-01). Une décision « accepter »
ne crée pas d'alerte. Module sans dépendance : testé en CI.
"""

from __future__ import annotations

from datetime import UTC, datetime

DECISIONS_ALERTE = {"3ds", "refuser"}

# Champs que le message « decisions » doit contenir pour fabriquer une alerte
CHAMPS_REQUIS = (
    "tenant_id", "transaction_id", "card_id", "event_time", "amount", "category", "merchant",
    "decision", "score", "seuils", "raisons", "model_version",
)


class MessageIncomplet(ValueError):
    """Le message « decisions » ne contient pas tout ce qu'il faut pour une alerte."""

    def __init__(self, manquants: list[str]):
        self.manquants = manquants
        super().__init__(f"Message « decisions » incomplet, champs manquants : {', '.join(manquants)}")


def est_une_alerte(message: dict) -> bool:
    return message.get("decision") in DECISIONS_ALERTE


def iso_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def construire_alerte(message: dict, numero: int, maintenant: datetime | None = None) -> dict:
    """Document d'alerte prêt à enregistrer. `numero` donne l'identifiant `a-<numero>`."""
    manquants = [c for c in CHAMPS_REQUIS if message.get(c) is None]
    if manquants:
        raise MessageIncomplet(manquants)
    if not est_une_alerte(message):
        raise ValueError(f"Une décision « {message['decision']} » ne crée pas d'alerte.")

    alerte = {
        "alert_id": f"a-{numero}",
        **{c: message[c] for c in ("tenant_id", "transaction_id", "card_id", "category", "merchant",
                                   "decision", "model_version")},
        "event_time": int(message["event_time"]),
        "amount": float(message["amount"]),
        "score": float(message["score"]),
        "seuils": {"seuil_3ds": float(message["seuils"]["seuil_3ds"]),
                   "seuil_refus": float(message["seuils"]["seuil_refus"])},
        "raisons": [{"feature": r["feature"], "impact": float(r["impact"]), "libelle": r["libelle"]}
                    for r in message["raisons"]],
        "statut": "ouverte",
        "cree_le": iso_utc(maintenant or datetime.now(UTC)),
        "traitee_par": None,
        "traitee_le": None,
        "commentaire": None,
        "schema_version": 1,
    }
    if isinstance(message.get("contexte_carte"), dict):  # facultatif : profil de la carte (Redis)
        alerte["contexte_carte"] = message["contexte_carte"]
    return alerte
