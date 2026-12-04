"""Cœur de /score : un seul calcul, utilisé par l'endpoint HTTP, le consommateur Kafka et /upload.

Règles (docs/api.md § 3.1) :
- carte bloquée -> refuser, score 1.0, raison unique « carte_bloquee », sans appel au modèle ;
- sinon les 22 features (ml.features.ProfilCarte, M5-02) puis le score du modèle,
  puis accepter (< seuil_3ds), 3ds (< seuil_refus) ou refuser ;
- exactement 3 raisons, la 3e étant « carte_sans_historique » si la carte n'a aucun paiement connu ;
- dans tous les cas, le paiement est ensuite ajouté à l'historique de la carte (docs/redis_keys.md § 4).
"""

from __future__ import annotations

import math
import os
import time

from api.cartes import EtatCartes, tx_pour_features
from api.schemas import Transaction
from ml.features import ProfilCarte

SEUILS_DU_CODE = {"seuil_3ds": 0.50, "seuil_refus": 0.85}  # ceux des règles provisoires (M2-04)


def seuils_par_defaut(modele=None) -> dict:
    """Seuils appliqués quand la banque n'en a pas réglé (PUT /config/thresholds prime toujours).

    Ordre : variables SEUIL_3DS / SEUIL_REFUS si elles sont définies, sinon le réglage choisi par
    le coût et publié avec le modèle dans MLflow (M5-05, `modele.seuils_recommandes`), sinon
    0,50 / 0,85. Les seuils du modèle n'ont de sens qu'avec CE modèle : jamais avec les règles.
    """
    seuils = dict(SEUILS_DU_CODE)
    recommandes = getattr(modele, "seuils_recommandes", None) or {}
    if {"seuil_3ds", "seuil_refus"} <= set(recommandes):
        candidat = {k: float(recommandes[k]) for k in seuils}
        if 0 < candidat["seuil_3ds"] < candidat["seuil_refus"] <= 1:
            seuils = candidat
    for cle, variable in (("seuil_3ds", "SEUIL_3DS"), ("seuil_refus", "SEUIL_REFUS")):
        if os.getenv(variable):
            seuils[cle] = float(os.environ[variable])
    return seuils


def appliquer_seuils(score: float, seuils: dict) -> str:
    if score < seuils["seuil_3ds"]:
        return "accepter"
    if score < seuils["seuil_refus"]:
        return "3ds"
    return "refuser"


def _nombre(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def contexte_carte(fiche: dict | None, valeurs: dict) -> dict:
    """Résumé de la carte pour le modèle à règles et pour les alertes (M4-04)."""
    moyenne = _nombre(valeurs["montant_moyen_30j"])
    return {
        "statut": (fiche or {}).get("statut", "active"),
        "nb_tx_1h": int(valeurs["nb_tx_1h"]),
        "nb_tx_24h": int(valeurs["nb_tx_24h"]),
        "montant_moyen_30j": round(moyenne, 2) if moyenne is not None else None,
    }


def profil_modele(fiche: dict | None, ctx: dict, resume: dict | None, valeurs: dict) -> dict:
    """Ce que reçoit `modele.evaluer(tx, profil)` : de quoi servir les règles (M2-04) ET le modèle de M5.

    - `features` : les 22 valeurs déjà calculées (même code qu'hors ligne, test H8) ;
    - `tranche_age`, `historique`, `taux_fraude_*` : le format de docs/features.md § 4 attendu par
      ml.modele.ModeleFraudGuard, qui recalcule alors exactement les mêmes features.
    """
    return {
        **(resume or {}),
        "tranche_age": (fiche or {}).get("tranche_age"),
        "historique": [{"event_time": t, "montant": m, "categorie": c, "commercant": k}
                       for t, m, c, k in ctx["historique"]],
        "taux_fraude_commercant": ctx["taux_commercant"],
        "taux_fraude_categorie": ctx["taux_categorie"],
        "features": valeurs,
    }


def features_en_ligne(tx: Transaction, ctx: dict) -> dict:
    """Les 22 features d'un paiement, à partir du contexte lu dans l'état des cartes (même code qu'hors ligne)."""
    return ProfilCarte(ctx["historique"]).features(
        tx_pour_features(tx), tranche_age=(ctx["fiche"] or {}).get("tranche_age"),
        taux_commercant=ctx["taux_commercant"], taux_categorie=ctx["taux_categorie"],
    )


def decider(tx: Transaction, tenant_id: str, cartes: EtatCartes, modele, seuils: dict) -> dict:
    """`seuils` : valeurs par défaut ; celles réglées par la banque (PUT /config/thresholds) priment."""
    debut = time.perf_counter()
    ctx = cartes.contexte(tenant_id, tx)
    if ctx.get("seuils"):
        seuils = {k: ctx["seuils"][k] for k in ("seuil_3ds", "seuil_refus")}
    fiche, historique = ctx["fiche"], ctx["historique"]
    valeurs = features_en_ligne(tx, ctx)
    resume = contexte_carte(fiche, valeurs) if (fiche or historique) else None

    if fiche and fiche.get("statut") == "bloquee":
        score = 1.0
        raisons = [{"feature": "carte_bloquee", "impact": 1.0, "libelle": "Carte bloquée : paiement refusé"}]
    else:
        score, raisons = modele.evaluer(tx, profil_modele(fiche, ctx, resume, valeurs))
        raisons = raisons[:3]
        if not historique:
            raisons = raisons[:2] + [
                {"feature": "carte_sans_historique", "impact": 0.0, "libelle": "Carte sans paiement connu"}
            ]

    cartes.enregistrer(tenant_id, tx)
    sortie = {
        "transaction_id": tx.transaction_id,
        "decision": appliquer_seuils(score, seuils),
        "score": score,
        "seuils": dict(seuils),
        "raisons": raisons,
        "model_version": modele.version,
        "latence_ms": round((time.perf_counter() - debut) * 1000, 2),
    }
    if resume:
        sortie["contexte_carte"] = resume
    return sortie
