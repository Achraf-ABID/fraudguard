"""Choix et chargement du modèle servi par /score, le consommateur Kafka et /upload (M2-07).

Ordre de choix (variables d'environnement) :

| Variable                    | Modèle servi                                               |
|-----------------------------|------------------------------------------------------------|
| `FRAUDGUARD_MODELE=regles`  | règles provisoires de M2-04 (forcé, ex. démonstration)     |
| `MODELE_FICHIER=chemin.txt` | LightGBM au format texte, sans MLflow                      |
| `MLFLOW_TRACKING_URI=…`     | `MODELE_URI`, par défaut `models:/fraudguard@champion`      |
| rien                        | règles provisoires (tests, poste sans MLflow)              |

Si le modèle demandé ne se charge pas (MLflow arrêté, aucun « champion »…), l'API démarre
quand même avec les **règles en secours** et `/health` le signale (`modele_secours: true`).
Une banque préfère des décisions dégradées à aucune décision ; la panne reste visible.
"""

from __future__ import annotations

import logging
import os

from api.regles import ModeleRegles
from ml.modele import ModeleFraudGuard

log = logging.getLogger("fraudguard.api")

URI_PAR_DEFAUT = "models:/fraudguard@champion"


class ModeleServi(ModeleFraudGuard):
    """`ml.modele.ModeleFraudGuard` sans second calcul des features.

    `api.decision` passe dans `profil["features"]` les 22 valeurs calculées depuis Redis avec
    `ml.features.ProfilCarte` (test H8). Recalculer depuis `profil["historique"]` donne le même
    résultat (vérifié par tests/test_api_modele.py) mais doublerait le travail.
    """

    def features(self, tx, profil):
        if profil and profil.get("features") is not None:
            return profil["features"]
        return super().features(tx, profil)


def charger_modele() -> tuple[object, dict]:
    """Renvoie (modèle, état) ; état = {"source": ..., "secours": bool, "erreur": str | None}."""
    if os.getenv("FRAUDGUARD_MODELE", "").lower() == "regles":
        return ModeleRegles(), {"source": "regles", "secours": False, "erreur": None}

    fichier, tracking = os.getenv("MODELE_FICHIER"), os.getenv("MLFLOW_TRACKING_URI")
    if not fichier and not tracking:
        return ModeleRegles(), {"source": "regles", "secours": False, "erreur": None}

    # Sans ces limites, le client MLflow réessaie pendant plusieurs minutes et l'API ne démarre pas.
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "2")
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_BACKOFF_FACTOR", "1")
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "10")
    try:
        if fichier:
            modele = ModeleServi.depuis_fichier(fichier, version=f"lightgbm-{os.path.basename(fichier)}")
            source = "fichier"
        else:
            modele = ModeleServi.charger(os.getenv("MODELE_URI", URI_PAR_DEFAUT), tracking)
            source = "mlflow"
        log.info("Modèle chargé : %s (%s)", modele.version, source)
        return modele, {"source": source, "secours": False, "erreur": None}
    except Exception as exc:  # MLflow injoignable, alias absent, fichier illisible, dépendance manquante
        log.exception("Modèle indisponible (%s) : règles en secours", type(exc).__name__)
        return ModeleRegles(), {"source": "regles", "secours": True, "erreur": type(exc).__name__}
