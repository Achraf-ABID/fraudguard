"""Le modèle de M5 tel que l'API l'utilise (M5-03).

Même interface que le modèle provisoire de M2 (`api/regles.py`) :

    modele = ModeleFraudGuard.charger()          # dernier modèle « champion » de MLflow
    score, raisons = modele.evaluer(tx, profil)  # score dans [0, 1], 3 raisons triées par impact
    modele.version                               # ex. « lightgbm-fraudguard@1 »

Les raisons viennent des contributions SHAP calculées par LightGBM lui-même (TreeSHAP,
`pred_contrib=True`) : pas de dépendance supplémentaire. M5-04 ajoutera Isolation Forest.

Le profil attendu (dict, docs/features.md § 4) :
    statut, tranche_age,
    historique : paiements des 30 derniers jours [{event_time, montant, categorie, commercant}, ...],
    taux_fraude_commercant, taux_fraude_categorie (tables batch, facultatifs).
Si l'historique manque, la carte est traitée comme sans passé (features de carte à 0 / vides).
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import CATEGORIES, FEATURES, ProfilCarte

NOM_MODELE = "fraudguard"
ALIAS_PRODUCTION = "champion"


# Libellé lisible de chaque feature (affiché dans le site et les alertes)
def _libelle(feature: str, v) -> str:
    def n(x, fmt=".0f"):
        return "?" if x is None or (isinstance(x, float) and np.isnan(x)) else format(x, fmt)

    textes = {
        "montant": f"Montant de {n(v)} $",
        "categorie": f"Catégorie {v}",
        "heure": f"Paiement à {n(v)} h",
        "nuit": "Paiement de nuit (22 h – 4 h)" if v == 1 else "Paiement en journée",
        "jour_semaine": "Jour de la semaine",
        "distance_km": f"À {n(v)} km du domicile",
        "city_pop": f"Ville de {n(v)} habitants",
        "tranche_age": "Tranche d'âge du porteur",
        "nb_tx_1h": f"{n(v)} paiement(s) dans la dernière heure",
        "nb_tx_24h": f"{n(v)} paiement(s) dans les dernières 24 h",
        "montant_24h": f"{n(v)} $ dépensés sur la carte en 24 h",
        "nb_tx_30j": f"{n(v)} paiement(s) en 30 jours",
        "montant_moyen_30j": f"Montant moyen habituel : {n(v)} $",
        "montant_ecart_type_30j": "Variabilité habituelle des montants",
        "ratio_montant_moyenne_30j": f"Montant {n(v, '.1f')}× la moyenne de la carte",
        "ecart_montant_30j": f"Montant inhabituel ({n(v, '.1f')} écarts-types)",
        "activite_24h_vs_30j": f"Activité du jour {n(v, '.1f')}× l'habitude",
        "minutes_depuis_derniere_tx": f"{n(v)} min depuis le paiement précédent",
        "part_categorie_30j": "Catégorie inhabituelle pour cette carte" if v == 0 else "Catégorie habituelle",
        "commercant_deja_vu_30j": "Commerçant déjà utilisé" if v == 1 else "Nouveau commerçant pour cette carte",
        "taux_fraude_commercant": f"Commerçant à risque ({n(100 * v, '.1f')} % de fraude)",
        "taux_fraude_categorie": f"Catégorie à risque ({n(100 * v, '.1f')} % de fraude)",
    }
    return textes.get(feature, feature)


def matrice(lignes: list[dict] | pd.DataFrame) -> pd.DataFrame:
    """Met des features au format d'entrée du modèle (ordre et types fixés)."""
    x = pd.DataFrame(lignes)[list(FEATURES)].copy()
    x["categorie"] = pd.Categorical(x["categorie"].astype(str), categories=CATEGORIES)
    for c in FEATURES:
        if c != "categorie":
            x[c] = x[c].astype(float)
    return x


def _tx_en_dict(tx) -> dict:
    """Accepte un api.schemas.Transaction (event_time en ms) ou un dict."""
    d = tx.model_dump() if hasattr(tx, "model_dump") else dict(tx)
    t = d["event_time"]
    d["event_time"] = pd.to_datetime(t, unit="ms") if isinstance(t, (int, np.integer)) else pd.Timestamp(t)
    return d


class ModeleFraudGuard:
    def __init__(self, booster, version: str):
        self.booster = booster
        self.version = version

    # ------------------------------------------------------------ chargement
    @classmethod
    def charger(cls, uri: str | None = None, tracking_uri: str | None = None) -> ModeleFraudGuard:
        """Charge depuis MLflow (par défaut models:/fraudguard@champion)."""
        import mlflow
        from mlflow import MlflowClient

        if tracking_uri or os.getenv("MLFLOW_TRACKING_URI"):
            mlflow.set_tracking_uri(tracking_uri or os.getenv("MLFLOW_TRACKING_URI"))
        uri = uri or f"models:/{NOM_MODELE}@{ALIAS_PRODUCTION}"
        booster = mlflow.lightgbm.load_model(uri)
        booster = getattr(booster, "booster_", booster)
        version = uri.split("/")[-1]
        if "@" in version:  # alias -> numéro de version
            nom, alias = version.split("@")
            version = f"{nom}@{MlflowClient().get_model_version_by_alias(nom, alias).version}"
        return cls(booster, f"lightgbm-{version}")

    @classmethod
    def depuis_fichier(cls, chemin: str | Path, version: str = "lightgbm-fichier") -> ModeleFraudGuard:
        """Charge un modèle LightGBM enregistré en texte (sans MLflow, pour les tests ou un déploiement simple)."""
        import lightgbm as lgb

        return cls(lgb.Booster(model_file=str(chemin)), version)

    # ------------------------------------------------------------ prédiction
    def predire(self, x: pd.DataFrame) -> np.ndarray:
        return self.booster.predict(matrice(x))

    def features(self, tx, profil: dict | None) -> dict:
        profil = profil or {}
        historique = [
            (pd.Timestamp(p["event_time"]), float(p["montant"]), p["categorie"], p["commercant"])
            for p in profil.get("historique", [])
        ]
        return ProfilCarte(historique).features(
            _tx_en_dict(tx),
            tranche_age=profil.get("tranche_age"),
            taux_commercant=profil.get("taux_fraude_commercant"),
            taux_categorie=profil.get("taux_fraude_categorie"),
        )

    def evaluer(self, tx, profil: dict | None) -> tuple[float, list[dict]]:
        valeurs = self.features(tx, profil)
        x = matrice([valeurs])
        score = float(self.booster.predict(x)[0])
        contributions = self.booster.predict(x, pred_contrib=True)[0][:-1]  # dernière colonne = biais
        ordre = np.argsort(-contributions)
        raisons = [
            {"feature": FEATURES[i], "impact": round(float(contributions[i]), 4),
             "libelle": _libelle(FEATURES[i], valeurs[FEATURES[i]])}
            for i in ordre[:3]
        ]
        return round(score, 4), raisons
