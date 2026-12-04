"""État en ligne des cartes, lu et écrit par /score et le consommateur Kafka (docs/redis_keys.md).

Deux implémentations, même interface :
- `EtatCartesMemoire` : tests, démo sans Redis, POST /upload (un état neuf par fichier) ;
- `api.redis_etat.EtatCartesRedis` : production (M2-05).

Une carte = une fiche (statut, tranche d'âge) + l'historique de ses paiements des 30 derniers jours.
Les features sont calculées à partir de cet historique par `ml.features.ProfilCarte` (M5-02),
le même code qu'à l'entraînement (H8).
"""

from __future__ import annotations

import json
from typing import Protocol

import pandas as pd

UNE_HEURE_MS = 3_600_000
UN_JOUR_MS = 24 * UNE_HEURE_MS
TRENTE_JOURS_MS = 30 * UN_JOUR_MS
MAX_PAIEMENTS = 1000  # garde-fou par carte (docs/redis_keys.md § 3.1)


class EtatIndisponible(RuntimeError):
    """Le stockage de l'état (Redis) ne répond pas : /score renvoie 503."""


# --- Format commun ------------------------------------------------------------------


def membre(tx) -> str:
    """Un paiement dans l'historique : JSON compact, clés triées (docs/redis_keys.md § 3.1)."""
    return json.dumps({"c": tx.category, "id": tx.transaction_id, "k": tx.merchant, "m": float(tx.amount)},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def historique_avant(entrees: list[tuple[int, str]], t_ms: int, transaction_id: str) -> list[tuple]:
    """Paiements connus AVANT le paiement (t, transaction_id), dans l'ordre de ml.features.

    entrees : (event_time en ms, membre JSON), déjà limitées à ]t - 30 j, t].
    Renvoie des tuples (Timestamp, montant, catégorie, commerçant) pour `ProfilCarte`.
    """
    lignes = []
    for ms, brut in entrees:
        m = json.loads(brut)
        if ms < t_ms or (ms == t_ms and m["id"] < transaction_id):
            lignes.append((ms, m["id"], m["m"], m["c"], m["k"]))
    lignes.sort()
    return [(pd.Timestamp(ms, unit="ms"), montant, cat, com) for ms, _, montant, cat, com in lignes]


def tx_pour_features(tx) -> dict:
    """Transaction de l'API -> entrée de ProfilCarte.features (event_time en Timestamp, pas en ms)."""
    return {"event_time": pd.Timestamp(tx.event_time, unit="ms"), "amount": tx.amount, "category": tx.category,
            "merchant": tx.merchant, "distance_km": tx.distance_km, "city_pop": tx.city_pop}


def profil_affiche(fiche: dict | None, entrees: list[tuple[int, str]]) -> dict | None:
    """Profil de GET /cards/{id}/profile, à l'instant du dernier paiement (docs/redis_keys.md § 3.2)."""
    if fiche is None and not entrees:
        return None
    fiche = fiche or {}
    profil = {"statut": fiche.get("statut", "active"), "tranche_age": fiche.get("tranche_age"),
              "nb_tx_1h": 0, "nb_tx_24h": 0, "montant_moyen_30j": None, "derniere_tx": None}
    if entrees:
        derniere = max(ms for ms, _ in entrees)
        fenetre = [(ms, json.loads(b)["m"]) for ms, b in entrees if ms > derniere - TRENTE_JOURS_MS]
        profil.update(
            nb_tx_1h=sum(1 for ms, _ in fenetre if ms > derniere - UNE_HEURE_MS),
            nb_tx_24h=sum(1 for ms, _ in fenetre if ms > derniere - UN_JOUR_MS),
            montant_moyen_30j=round(sum(m for _, m in fenetre) / len(fenetre), 2),
            derniere_tx=pd.Timestamp(derniere, unit="ms").strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    return profil


# --- Interface ------------------------------------------------------------------------


class EtatCartes(Protocol):
    def contexte(self, tenant_id: str, tx) -> dict:
        """{fiche: dict | None, historique: [(Timestamp, montant, cat, com)], taux_commercant, taux_categorie}."""

    def enregistrer(self, tenant_id: str, tx) -> None:
        """Ajoute le paiement à l'historique de la carte (après la décision)."""

    def profil(self, tenant_id: str, card_id: str) -> dict | None:
        """Profil affiché, ou None si la carte est inconnue."""

    def definir(self, tenant_id: str, card_id: str, **fiche) -> None:
        """Crée ou complète la fiche (statut, tranche_age)."""

    def seuils(self, tenant_id: str) -> dict | None:
        """Seuils réglés par le superviseur de la banque (PUT /config/thresholds), ou None."""

    def definir_seuils(self, tenant_id: str, seuils: dict) -> None: ...


def lire_seuils(brut: dict | None) -> dict | None:
    """Fiche de seuils stockée (textes) -> {seuil_3ds, seuil_refus, maj_le, maj_par}, ou None si incomplète."""
    if not brut or "seuil_3ds" not in brut or "seuil_refus" not in brut:
        return None
    return {"seuil_3ds": float(brut["seuil_3ds"]), "seuil_refus": float(brut["seuil_refus"]),
            "maj_le": brut.get("maj_le"), "maj_par": brut.get("maj_par")}


# --- En mémoire -------------------------------------------------------------------------


class EtatCartesMemoire:
    """Même comportement que Redis, sans serveur."""

    def __init__(self) -> None:
        self._fiches: dict[tuple[str, str], dict] = {}
        self._tx: dict[tuple[str, str], dict[str, int]] = {}  # membre -> event_time (ms)
        self._taux: dict[tuple[str, str], dict[str, float]] = {}
        self._seuils: dict[str, dict] = {}

    def seuils(self, tenant_id: str) -> dict | None:
        return lire_seuils(self._seuils.get(tenant_id))

    def definir_seuils(self, tenant_id: str, seuils: dict) -> None:
        self._seuils[tenant_id] = {k: str(v) for k, v in seuils.items() if v is not None}

    def definir(self, tenant_id: str, card_id: str, **fiche) -> None:
        actuelle = self._fiches.setdefault((tenant_id, card_id), {"statut": "active"})
        actuelle.update(fiche)

    def definir_taux(self, tenant_id: str, type_: str, taux: dict[str, float]) -> None:
        self._taux[(tenant_id, type_)] = dict(taux)

    def lire_taux(self, tenant_id: str, type_: str) -> dict[str, float]:
        return dict(self._taux.get((tenant_id, type_), {}))

    def _entrees(self, tenant_id: str, card_id: str) -> list[tuple[int, str]]:
        return [(ms, m) for m, ms in self._tx.get((tenant_id, card_id), {}).items()]

    def contexte(self, tenant_id: str, tx) -> dict:
        entrees = [(ms, m) for ms, m in self._entrees(tenant_id, tx.card_id)
                   if tx.event_time - TRENTE_JOURS_MS < ms <= tx.event_time]
        return {
            "fiche": self._fiches.get((tenant_id, tx.card_id)),
            "historique": historique_avant(entrees, tx.event_time, tx.transaction_id),
            "taux_commercant": self._taux.get((tenant_id, "commercant"), {}).get(tx.merchant),
            "taux_categorie": self._taux.get((tenant_id, "categorie"), {}).get(tx.category),
            "seuils": self.seuils(tenant_id),
        }

    def enregistrer(self, tenant_id: str, tx) -> None:
        paiements = self._tx.setdefault((tenant_id, tx.card_id), {})
        paiements[membre(tx)] = tx.event_time
        limite = tx.event_time - TRENTE_JOURS_MS
        for m in [m for m, ms in paiements.items() if ms <= limite]:
            del paiements[m]
        while len(paiements) > MAX_PAIEMENTS:
            del paiements[min(paiements, key=lambda m: (paiements[m], m))]

    def enregistrer_lot(self, tenant_id: str, transactions) -> int:
        n = 0
        for tx in transactions:
            self.enregistrer(tenant_id, tx)
            n += 1
        return n

    def effacer_carte(self, tenant_id: str, card_id: str) -> int:
        n = int(self._fiches.pop((tenant_id, card_id), None) is not None)
        return n + int(self._tx.pop((tenant_id, card_id), None) is not None)

    def profil(self, tenant_id: str, card_id: str) -> dict | None:
        return profil_affiche(self._fiches.get((tenant_id, card_id)), self._entrees(tenant_id, card_id))
