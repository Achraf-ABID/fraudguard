"""Le modèle de M5 tel que l'API l'utilise (M5-03).

Même interface que le modèle provisoire de M2 (`api/regles.py`) :

    modele = ModeleFraudGuard.charger()          # dernier modèle « champion » de MLflow
    score, raisons = modele.evaluer(tx, profil)  # score dans [0, 1], 3 raisons triées par impact
    modele.version                               # ex. « lightgbm-fraudguard@1 »

Les raisons viennent des contributions SHAP calculées par LightGBM lui-même (TreeSHAP,
`pred_contrib=True`) : pas de dépendance supplémentaire.

Isolation Forest (M5-04, H3) : si le modèle a un détecteur d'anomalie ACTIVÉ (décidé à l'entraînement :
seulement s'il fait baisser le coût sur la validation), un paiement plus étrange que 99 % des paiements
normaux voit son score relevé à SCORE_ANOMALIE (au moins un contrôle 3-D Secure), avec la raison
« Comportement très inhabituel » en tête.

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
SCORE_ANOMALIE = 0.5  # seuil 3-D Secure par défaut de l'API ; remplacé par le seuil recommandé (M5-05) s'il existe
CHEMIN_ANOMALIE = "anomalie/detecteur.joblib"


def _n(x, fmt: str = ".0f") -> str:
    """Nombre formaté, « ? » si vide."""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "?"
    return format(x, fmt) if isinstance(x, (int, float, np.integer, np.floating)) else str(x)


# Libellé lisible de chaque feature (affiché dans le site et les alertes). Des fonctions, pas des textes :
# seul le libellé de LA feature demandée est construit (la catégorie est un texte, les autres des nombres).
_LIBELLES = {
    "montant": lambda v: f"Montant de {_n(v)} $",
    "categorie": lambda v: f"Catégorie {v}",
    "heure": lambda v: f"Paiement à {_n(v)} h",
    "nuit": lambda v: "Paiement de nuit (22 h – 4 h)" if v == 1 else "Paiement en journée",
    "jour_semaine": lambda v: "Jour de la semaine",
    "distance_km": lambda v: f"À {_n(v)} km du domicile",
    "city_pop": lambda v: f"Ville de {_n(v)} habitants",
    "tranche_age": lambda v: "Tranche d'âge du porteur",
    "nb_tx_1h": lambda v: f"{_n(v)} paiement(s) dans la dernière heure",
    "nb_tx_24h": lambda v: f"{_n(v)} paiement(s) dans les dernières 24 h",
    "montant_24h": lambda v: f"{_n(v)} $ dépensés sur la carte en 24 h",
    "nb_tx_30j": lambda v: f"{_n(v)} paiement(s) en 30 jours",
    "montant_moyen_30j": lambda v: f"Montant moyen habituel : {_n(v)} $",
    "montant_ecart_type_30j": lambda v: "Variabilité habituelle des montants",
    "ratio_montant_moyenne_30j": lambda v: f"Montant {_n(v, '.1f')}× la moyenne de la carte",
    "ecart_montant_30j": lambda v: f"Montant inhabituel ({_n(v, '.1f')} écarts-types)",
    "activite_24h_vs_30j": lambda v: f"Activité du jour {_n(v, '.1f')}× l'habitude",
    "minutes_depuis_derniere_tx": lambda v: f"{_n(v)} min depuis le paiement précédent",
    "part_categorie_30j": lambda v: "Catégorie inhabituelle pour cette carte" if v == 0 else "Catégorie habituelle",
    "commercant_deja_vu_30j": lambda v: ("Commerçant déjà utilisé" if v == 1
                                         else "Nouveau commerçant pour cette carte"),
    "taux_fraude_commercant": lambda v: f"Commerçant à risque ({_n(100 * v, '.1f')} % de fraude)",
    "taux_fraude_categorie": lambda v: f"Catégorie à risque ({_n(100 * v, '.1f')} % de fraude)",
}


def _libelle(feature: str, v) -> str:
    fonction = _LIBELLES.get(feature)
    return fonction(v) if fonction else feature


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
    def __init__(self, booster, version: str, anomalie=None, utiliser_anomalie: bool = False,
                 seuils_recommandes: dict | None = None, calibration=None):
        self.booster = booster
        self.version = version
        self.anomalie = anomalie  # ml.anomalie.DetecteurAnomalie ou None
        self.utiliser_anomalie = bool(utiliser_anomalie and anomalie is not None)
        # Réglage choisi par le coût (M5-05, ml.seuils) : l'API peut s'en servir comme seuils par défaut
        self.seuils_recommandes = seuils_recommandes
        self.score_anomalie = (seuils_recommandes or {}).get("seuil_3ds", SCORE_ANOMALIE)
        # Part réelle de fraudes par tranche de score (ml.simulation.Calibration, M5-09) : simulation des seuils
        self.calibration = calibration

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
        version, run_id, etiquettes = uri.split("/")[-1], None, {}
        if "@" in version:  # alias -> numéro de version
            nom, alias = version.split("@")
            mv = MlflowClient().get_model_version_by_alias(nom, alias)
            version, run_id, etiquettes = f"{nom}@{mv.version}", mv.run_id, dict(mv.tags or {})
        anomalie, utiliser = cls._charger_anomalie(run_id)
        seuils = None
        if "seuil_3ds" in etiquettes and "seuil_refus" in etiquettes:  # écrits par python -m ml.seuils (M5-05)
            seuils = {"seuil_3ds": float(etiquettes["seuil_3ds"]), "seuil_refus": float(etiquettes["seuil_refus"])}
        if "utiliser_anomalie" in etiquettes:  # M5-05 peut désactiver le détecteur après le choix des seuils
            utiliser = etiquettes["utiliser_anomalie"] == "true"
        return cls(booster, f"lightgbm-{version}", anomalie, utiliser, seuils, cls._charger_calibration(run_id))

    @staticmethod
    def _charger_calibration(run_id: str | None):
        """Calibration du score écrite par python -m ml.seuils (M5-09) ; None si absente."""
        if run_id is None:
            return None
        import mlflow
        from mlflow.exceptions import MlflowException

        from ml.simulation import CHEMIN_CALIBRATION, Calibration

        try:
            return Calibration.depuis_dict(mlflow.artifacts.load_dict(f"runs:/{run_id}/{CHEMIN_CALIBRATION}"))
        except (MlflowException, OSError, KeyError, ValueError):
            return None

    @staticmethod
    def _charger_anomalie(run_id: str | None):
        """Détecteur d'anomalie enregistré avec le run (M5-04) ; (None, False) pour un modèle v0."""
        if run_id is None:
            return None, False
        import joblib
        import mlflow
        from mlflow.exceptions import MlflowException

        try:
            chemin = mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path=CHEMIN_ANOMALIE)
            config = mlflow.artifacts.load_dict(f"runs:/{run_id}/anomalie/config.json")
        except (MlflowException, OSError):
            return None, False
        return joblib.load(chemin), bool(config.get("utiliser_anomalie", False))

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
        # L'API (M2-05) fournit déjà les 22 valeurs, calculées par le même code : pas de second calcul
        if isinstance(profil.get("features"), dict) and set(FEATURES) <= set(profil["features"]):
            return {k: profil["features"][k] for k in FEATURES}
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

    def scores_lot(self, valeurs: list[dict]) -> np.ndarray:
        """Scores de plusieurs paiements d'un coup, identiques à ceux d'`evaluer()` (sans les raisons).

        Pour POST /upload (M5-07) : une seule conversion pandas pour tout le fichier au lieu d'une par paiement.
        """
        if not valeurs:
            return np.zeros(0)
        x = matrice(valeurs)
        score = self.booster.predict(x)
        if self.utiliser_anomalie:
            anomalie = self.anomalie.score(x)
            score = np.where(anomalie >= self.anomalie.seuil, np.maximum(score, self.score_anomalie), score)
        return np.round(score, 4)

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
        if self.utiliser_anomalie:
            anomalie = float(self.anomalie.score(x)[0])
            if anomalie >= self.anomalie.seuil:
                score = max(score, self.score_anomalie)
                raisons = [{"feature": "anomalie", "impact": round(anomalie, 4),
                            "libelle": f"Comportement très inhabituel (plus étrange que {anomalie:.0%} "
                                       "des paiements normaux)"}, *raisons[:2]]
        return round(score, 4), raisons
