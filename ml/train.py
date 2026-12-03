"""Entraînement du modèle et enregistrement dans MLflow (M5-03, M5-04).

    python -m ml.train                         # MLflow local : data/ml/mlflow.db
    MLFLOW_TRACKING_URI=http://localhost:5000 python -m ml.train   # serveur MLflow de l'équipe

Étapes :
1. features de toute la base (ml.features, point-in-time) ;
2. LightGBM appris sur la période `entrainement`, arrêt anticipé sur `validation` ;
3. évaluation sur `validation` et `rejeu` : PR-AUC, rappel à 1 % d'alertes, comparaison à la
   baseline 5 règles À TAUX D'ALERTES ÉGAL (aperçu de H2), décisions aux seuils de l'API ;
4. Isolation Forest appris sur les paiements légitimes de `entrainement` ; H3 mesurée sur `validation` et
   `rejeu` ; le détecteur n'est ACTIVÉ que s'il fait baisser le coût sur la validation ;
5. explications SHAP globales (graphiques) sur la période `rejeu` ;
6. tout est enregistré dans MLflow (paramètres, métriques, liste des features, modèle) et le modèle est
   inscrit au registre `fraudguard`. Il ne devient `champion` (celui que charge l'API) que s'il n'y en a
   pas encore ou s'il fait au moins aussi bien que l'actuel en PR-AUC sur `validation`.

La période `historique` (janvier 2019) ne sert pas à l'apprentissage : les profils de carte s'y remplissent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ml import explication, metrics
from ml.anomalie import DetecteurAnomalie, evaluer_h3
from ml.baseline import appliquer_regles
from ml.donnees import DOSSIER_DATA, SORTIE, charger
from ml.features import FEATURES, FEATURES_CATEGORIELLES, calculer_features
from ml.modele import ALIAS_PRODUCTION, CHEMIN_ANOMALIE, NOM_MODELE, matrice

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
TRACKING_LOCAL = f"sqlite:///{(DOSSIER_DATA / 'ml' / 'mlflow.db').as_posix()}"
EXPERIENCE = "fraudguard-m5"
VERSION_RAPPORT = "v1"  # v0 : LightGBM seul (M5-03) ; v1 : + Isolation Forest + SHAP (M5-04)
GRAINE = 42

PARAMS = {
    "objective": "binary",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_child_samples": 100,
    "feature_fraction": 0.9,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "seed": GRAINE,
    "deterministic": True,
    "verbose": -1,
}
NB_ARBRES_MAX = 1000
ARRET_ANTICIPE = 50
SEUILS_API = {"seuil_3ds": 0.50, "seuil_refus": 0.85}  # api/decision.py (réglés au Sprint 2)


def entrainer(x_train, y_train, x_valid, y_valid):
    import lightgbm as lgb

    dtrain = lgb.Dataset(x_train, y_train, categorical_feature=list(FEATURES_CATEGORIELLES), free_raw_data=False)
    dvalid = lgb.Dataset(x_valid, y_valid, reference=dtrain)
    return lgb.train(
        PARAMS | {"metric": "average_precision"},
        dtrain,
        num_boost_round=NB_ARBRES_MAX,
        valid_sets=[dvalid],
        callbacks=[lgb.early_stopping(ARRET_ANTICIPE, verbose=False), lgb.log_evaluation(0)],
    )


def alertes_au_taux(score: np.ndarray, taux: float) -> np.ndarray:
    """Alerte les `taux` × 100 % de paiements au score le plus élevé."""
    k = round(taux * len(score))
    alerte = np.zeros(len(score), bool)
    if k:
        alerte[np.argsort(-score, kind="stable")[:k]] = True
    return alerte


def evaluer(y, score, montants, alerte_baseline) -> dict:
    taux_baseline = float(alerte_baseline.mean())
    modele_meme_taux = alertes_au_taux(score, taux_baseline)
    seuil = score >= SEUILS_API["seuil_3ds"]
    return {
        "transactions": len(y),
        "fraudes": int(y.sum()),
        "pr_auc": metrics.pr_auc(y, score),
        "rappel_a_1pct_alertes": metrics.rappel_a_taux_alertes(y, score, 0.01),
        "comparaison_baseline": {
            "taux_alertes": round(taux_baseline, 5),
            "baseline": metrics.metriques(y, alerte_baseline, montants),
            "modele": metrics.metriques(y, modele_meme_taux, montants),
        },
        "seuil_api_0_50": metrics.metriques(y, seuil, montants),
    }


def importance(booster) -> pd.DataFrame:
    gain = booster.feature_importance(importance_type="gain")
    t = pd.DataFrame({"feature": booster.feature_name(), "gain": gain})
    t["part_pct"] = (100 * t["gain"] / t["gain"].sum()).round(2)
    return t.sort_values("gain", ascending=False).set_index("feature")[["part_pct"]]


def rapport_markdown(resultats: dict, imp: pd.DataFrame, version: str, champion: bool,
                     shap_imp: pd.DataFrame | None = None) -> str:
    lignes = [f"# Modèle {VERSION_RAPPORT} — LightGBM + Isolation Forest ({version})", "",
              f"Inscrit au registre MLflow `{NOM_MODELE}` ; alias `{ALIAS_PRODUCTION}` : {'oui' if champion else 'non'}.",
              f"Arbres : {resultats['nb_arbres']} (arrêt anticipé sur la validation).", ""]
    lignes += [("| Période | PR-AUC | Rappel à 1 % d'alertes | Taux d'alertes de la baseline | Rappel baseline | "
                "Rappel modèle | Précision baseline | Précision modèle | Coût baseline | Coût modèle |"),
               "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for p in ("validation", "rejeu"):
        r = resultats[p]
        c = r["comparaison_baseline"]
        b, m = c["baseline"], c["modele"]
        lignes.append(
            f"| {p} | {r['pr_auc']:.4f} | {r['rappel_a_1pct_alertes']:.1%} | {c['taux_alertes']:.2%} | "
            f"{b['rappel']:.1%} | **{m['rappel']:.1%}** | {b['precision']:.1%} | **{m['precision']:.1%}** | "
            f"{b['cout_total']:,.0f} | **{m['cout_total']:,.0f}** |"
        )
    lignes += ["", "Comparaison à **taux d'alertes égal** (celui de la baseline 5 règles) : c'est le critère de H2.", "",
               "## Aux seuils actuels de l'API (score ≥ 0,50 → alerte)", "",
               "| Période | Précision | Rappel | Taux d'alertes | Montant intercepté | Coût |", "|---|---:|---:|---:|---:|---:|"]
    for p in ("validation", "rejeu"):
        s = resultats[p]["seuil_api_0_50"]
        lignes.append(f"| {p} | {s['precision']:.1%} | {s['rappel']:.1%} | {s['taux_alertes']:.2%} | "
                      f"{s['part_montant_intercepte']:.1%} | {s['cout_total']:,.0f} |")
    lignes += ["", "Les seuils seront optimisés par le coût au Sprint 2 (H4).", ""]
    if "h3" in resultats:
        intro = ("Isolation Forest appris sur les seuls paiements légitimes de `entrainement`. Alerte d'anomalie : "
                 "paiement plus étrange que 99 % des paiements normaux. Fraudes manquées = score LightGBM < 0,50.")
        entete = ("| Période | Fraudes manquées | Récupérées | Part | Alertes en plus | Coût LightGBM seul | "
                  "Coût LightGBM + anomalie |")
        lignes += ["## H3 — Isolation Forest sur les fraudes manquées par LightGBM", "", intro, "",
                   entete, "|---|---:|---:|---:|---:|---:|---:|"]
        for p in ("validation", "rejeu"):
            h = resultats["h3"][p]
            lignes.append(
                f"| {p} | {h['fraudes_manquees_par_lightgbm']:,} | {h['recuperees_par_isolation_forest']:,} | "
                f"**{h['part_recuperee']:.1%}** | {h['alertes_en_plus']:,} | {h['lightgbm_seul']['cout_total']:,.0f} | "
                f"{h['lightgbm_plus_anomalie']['cout_total']:,.0f} |")
        part = resultats["h3"]["rejeu"]["part_recuperee"]
        verdict = "validée" if part >= 0.15 else "rejetée"
        etat = "activé" if resultats["utiliser_anomalie"] else "désactivé"
        lignes += ["", f"**Verdict H3 (critère ≥ 15 %, période rejeu) : {verdict}** ({part:.1%}).",
                   (f"Détecteur d'anomalie **{etat}** dans le modèle servi par l'API "
                    "(activé seulement s'il fait baisser le coût sur la validation)."), ""]
    if shap_imp is not None:
        lignes += ["## Explications SHAP (période rejeu)", "",
                   "![Importance SHAP](shap_importance.png)", "", "![Effet des features](shap_nuage.png)", "",
                   shap_imp.head(12).to_markdown(), ""]
    lignes += ["## Importance des features (gain LightGBM)", "", imp.head(22).to_markdown()]
    return "\n".join(lignes) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Entraîne le modèle v0 et l'enregistre dans MLflow.")
    p.add_argument("--base", type=Path, default=SORTIE)
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI", TRACKING_LOCAL))
    p.add_argument("--sans-mlflow", action="store_true", help="entraîne et évalue sans rien enregistrer")
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / f"modele_{VERSION_RAPPORT}.md")
    args = p.parse_args(argv)
    if not args.base.exists():
        print(f"{args.base} introuvable : lance d'abord « python -m ml.donnees ».", file=sys.stderr)
        return 1

    print("Chargement et features ...")
    df = charger(args.base)
    x_tout = matrice(calculer_features(df))
    y_tout = df["is_fraud"].to_numpy()
    regles = appliquer_regles(df)
    periode = df["periode"].astype(str).to_numpy()

    def part(nom):
        m = periode == nom
        return x_tout[m], y_tout[m], df["amount"].to_numpy()[m], regles["alerte"].to_numpy()[m]

    x_tr, y_tr, _, _ = part("entrainement")
    x_va, y_va, m_va, b_va = part("validation")
    x_re, y_re, m_re, b_re = part("rejeu")

    print(f"Entraînement LightGBM sur {len(y_tr):,} paiements ({int(y_tr.sum()):,} fraudes) ...")
    booster = entrainer(x_tr, y_tr, x_va, y_va)
    s_va, s_re = booster.predict(x_va), booster.predict(x_re)
    resultats = {
        "nb_arbres": int(booster.best_iteration or booster.current_iteration()),
        "validation": evaluer(y_va, s_va, m_va, b_va),
        "rejeu": evaluer(y_re, s_re, m_re, b_re),
    }
    imp = importance(booster)

    print("Isolation Forest sur les paiements légitimes (H3) ...")
    anomalie = DetecteurAnomalie.entrainer(x_tr[y_tr == 0])
    resultats["h3"] = {
        "validation": evaluer_h3(y_va, s_va, anomalie.score(x_va), m_va),
        "rejeu": evaluer_h3(y_re, s_re, anomalie.score(x_re), m_re),
    }
    resultats["utiliser_anomalie"] = bool(resultats["h3"]["validation"]["anomalie_rentable"])

    print("Explications SHAP ...")
    ech = explication.echantillon(y_re)
    shap = explication.contributions(booster, x_re.iloc[ech])
    shap_imp = explication.importance_shap(shap)
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    images = explication.graphiques(shap, x_re.iloc[ech], args.sortie.parent)

    version, champion = "non-enregistre", False
    if not args.sans_mlflow:
        version, champion = enregistrer(booster, resultats, imp, x_va.head(5), args.tracking_uri,
                                        anomalie=anomalie, images=images, shap_imp=shap_imp)

    texte = rapport_markdown(resultats, imp, version, champion, shap_imp)
    args.sortie.write_text(texte, encoding="utf-8")
    args.sortie.with_suffix(".json").write_text(json.dumps(resultats, indent=2, ensure_ascii=False), encoding="utf-8")
    print(texte)
    print(f"Rapport : {args.sortie}")
    return 0


def enregistrer(booster, resultats: dict, imp: pd.DataFrame, exemple: pd.DataFrame, tracking_uri: str,
                anomalie: DetecteurAnomalie | None = None, images=(), shap_imp: pd.DataFrame | None = None):
    """Enregistre le run et le modèle ; renvoie (« fraudguard@N », devenu champion ?)."""
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient()
    if client.get_experiment_by_name(EXPERIENCE) is None:
        artefacts = None
        if tracking_uri.startswith("sqlite:///"):  # MLflow local : base et modèles dans data/ml/ (hors Git)
            dossier = Path(tracking_uri.removeprefix("sqlite:///")).parent
            dossier.mkdir(parents=True, exist_ok=True)
            artefacts = (dossier / "mlartifacts").resolve().as_uri()
        client.create_experiment(EXPERIENCE, artifact_location=artefacts)
    mlflow.set_experiment(EXPERIENCE)

    with mlflow.start_run(run_name=f"lightgbm-{VERSION_RAPPORT}") as run:
        mlflow.log_params(PARAMS | {"nb_arbres": resultats["nb_arbres"], "nb_features": len(FEATURES),
                                    "periode_apprentissage": "entrainement", "periode_arret": "validation"})
        for p in ("validation", "rejeu"):
            r = resultats[p]
            mlflow.log_metrics({
                f"{p}_pr_auc": r["pr_auc"],
                f"{p}_rappel_a_1pct": r["rappel_a_1pct_alertes"],
                f"{p}_rappel_meme_taux_que_baseline": r["comparaison_baseline"]["modele"]["rappel"],
                f"{p}_rappel_baseline": r["comparaison_baseline"]["baseline"]["rappel"],
                f"{p}_cout_meme_taux": r["comparaison_baseline"]["modele"]["cout_total"],
                f"{p}_cout_baseline": r["comparaison_baseline"]["baseline"]["cout_total"],
            })
        mlflow.log_dict({"features": list(FEATURES), "categorielles": list(FEATURES_CATEGORIELLES)}, "features.json")
        mlflow.log_dict(resultats, "resultats.json")
        mlflow.log_text(imp.to_markdown(), "importance.md")
        if "h3" in resultats:
            for p in ("validation", "rejeu"):
                h = resultats["h3"][p]
                mlflow.log_metrics({f"{p}_h3_part_recuperee": h["part_recuperee"],
                                    f"{p}_cout_avec_anomalie": h["lightgbm_plus_anomalie"]["cout_total"]})
        if anomalie is not None:
            import tempfile

            import joblib

            with tempfile.TemporaryDirectory() as tmp:
                chemin = Path(tmp) / Path(CHEMIN_ANOMALIE).name
                joblib.dump(anomalie, chemin)
                mlflow.log_artifact(str(chemin), artifact_path=str(Path(CHEMIN_ANOMALIE).parent))
            mlflow.log_dict({"utiliser_anomalie": bool(resultats.get("utiliser_anomalie")),
                             "seuil": anomalie.seuil}, "anomalie/config.json")
        for image in images:
            mlflow.log_artifact(str(image), artifact_path="shap")
        if shap_imp is not None:
            mlflow.log_text(shap_imp.to_markdown(), "shap/importance_shap.md")
        # Pas d'input_example : MLflow le resérialise en JSON et perd le type « category » de LightGBM.
        # L'entrée attendue est décrite par features.json et ml.modele.matrice().
        mlflow.log_dict(exemple.astype(str).to_dict(orient="records"), "exemple_entree.json")
        info = mlflow.lightgbm.log_model(booster, name="modele", registered_model_name=NOM_MODELE)

    version = str(info.registered_model_version)
    # Devient champion s'il n'y en a pas, ou s'il bat l'actuel sur la validation
    from mlflow.exceptions import MlflowException

    champion = True
    try:
        actuel = client.get_model_version_by_alias(NOM_MODELE, ALIAS_PRODUCTION)
    except MlflowException:  # pas encore de champion
        actuel = None
    if actuel is not None:
        ancien = client.get_run(actuel.run_id).data.metrics.get("validation_pr_auc", 0.0)
        champion = resultats["validation"]["pr_auc"] >= ancien
    if champion:
        client.set_registered_model_alias(NOM_MODELE, ALIAS_PRODUCTION, version)
    client.set_model_version_tag(NOM_MODELE, version, "run_id", run.info.run_id)
    print(f"MLflow : {tracking_uri} · modèle {NOM_MODELE} version {version}"
          f"{' → alias ' + ALIAS_PRODUCTION if champion else ' (champion inchangé)'}")
    return f"{NOM_MODELE}@{version}", champion


if __name__ == "__main__":
    sys.exit(main())
