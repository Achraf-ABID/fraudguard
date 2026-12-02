"""État des cartes lu par /score.

M2-04 utilise une version en mémoire. M2-05 la remplacera par Redis
(même interface : `profil(tenant_id, card_id)`), alimenté par Debezium (M1-07).
"""

from __future__ import annotations

from typing import Protocol


class EtatCartes(Protocol):
    def profil(self, tenant_id: str, card_id: str) -> dict | None:
        """Profil de la carte, ou None si elle est inconnue.

        Clés attendues : statut ('active' | 'bloquee'), et si disponibles
        nb_tx_1h, montant_moyen_30j (cf. docs/api.md § 3.6).
        """


class EtatCartesMemoire:
    """Remplaçant de Redis pour le squelette et les tests."""

    def __init__(self) -> None:
        self._cartes: dict[tuple[str, str], dict] = {}

    def definir(self, tenant_id: str, card_id: str, **profil) -> None:
        self._cartes[(tenant_id, card_id)] = {"statut": "active", **profil}

    def profil(self, tenant_id: str, card_id: str) -> dict | None:
        return self._cartes.get((tenant_id, card_id))
