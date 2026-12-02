"""Modèle provisoire à base de règles (M2-04).

Il remplace le modèle de M5 (LightGBM + SHAP, M5-03/M5-04) tant que celui-ci
n'existe pas, avec exactement la même interface :

    score, raisons = modele.evaluer(transaction, profil)

Pour brancher le vrai modèle, il suffit de fournir un objet avec la même
méthode `evaluer` et un attribut `version`, puis de le passer à `decider()`.
Les règles s'inspirent des signaux connus de Sparkov : gros montants,
paiements de nuit, achats en ligne, cartes très actives.
"""

from __future__ import annotations

from datetime import UTC, datetime

from api.schemas import Transaction

CATEGORIES_A_RISQUE = {"shopping_net", "misc_net", "grocery_pos"}
SCORE_DE_BASE = 0.02


class ModeleRegles:
    version = "regles-v0"

    def evaluer(self, tx: Transaction, profil: dict | None) -> tuple[float, list[dict]]:
        facteurs = [
            self._montant(tx, profil),
            self._heure(tx),
            self._categorie(tx),
            self._distance(tx),
            self._activite(profil),
        ]
        score = round(min(SCORE_DE_BASE + sum(f["impact"] for f in facteurs), 0.99), 2)
        raisons = sorted(facteurs, key=lambda f: f["impact"], reverse=True)
        return score, raisons

    @staticmethod
    def _montant(tx: Transaction, profil: dict | None) -> dict:
        moyenne = (profil or {}).get("montant_moyen_30j")
        if moyenne:
            ratio = tx.amount / max(moyenne, 1.0)
            impact = 0.35 if ratio >= 5 else 0.2 if ratio >= 3 else 0.0
            libelle = f"Montant {ratio:.0f}× supérieur à la moyenne de la carte" if ratio >= 3 else "Montant habituel pour cette carte"
            return {"feature": "amount_vs_mean_30d", "impact": impact, "libelle": libelle}
        impact = 0.3 if tx.amount >= 1000 else 0.2 if tx.amount >= 500 else 0.08 if tx.amount >= 200 else 0.0
        libelle = f"Montant élevé ({tx.amount:.0f} $)" if impact else f"Montant courant ({tx.amount:.0f} $)"
        return {"feature": "amount", "impact": impact, "libelle": libelle}

    @staticmethod
    def _heure(tx: Transaction) -> dict:
        heure = datetime.fromtimestamp(tx.event_time / 1000, UTC).hour
        nuit = heure >= 22 or heure < 4
        return {
            "feature": "hour",
            "impact": 0.2 if nuit else 0.0,
            "libelle": f"Paiement de nuit ({heure} h UTC)" if nuit else f"Paiement en journée ({heure} h UTC)",
        }

    @staticmethod
    def _categorie(tx: Transaction) -> dict:
        risque = tx.category in CATEGORIES_A_RISQUE
        return {
            "feature": "category",
            "impact": 0.1 if risque else 0.0,
            "libelle": f"Catégorie souvent fraudée ({tx.category})" if risque else f"Catégorie peu fraudée ({tx.category})",
        }

    @staticmethod
    def _distance(tx: Transaction) -> dict:
        loin = tx.distance_km > 100
        return {
            "feature": "distance_km",
            "impact": 0.1 if loin else 0.0,
            "libelle": f"À {tx.distance_km:.0f} km du domicile",
        }

    @staticmethod
    def _activite(profil: dict | None) -> dict:
        n = (profil or {}).get("nb_tx_1h", 0)
        return {
            "feature": "nb_tx_1h",
            "impact": 0.15 if n >= 3 else 0.0,
            "libelle": f"{n} paiements dans la dernière heure",
        }
