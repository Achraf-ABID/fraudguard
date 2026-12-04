"""Suivi de dérive du modèle avec Evidently (M5-08, hypothèse H7).

Trois questions, de la plus précoce à la plus sûre :

1. **Les données changent-elles ?** Evidently compare les 22 features des paiements récents à celles de
   l'entraînement du modèle servi. Distance de Wasserstein normalisée (numériques) ou de Jensen-Shannon
   (catégorielles) ; une feature dérive si sa distance dépasse 0,1, le jeu de données dérive si la moitié
   des features dérivent (réglages par défaut d'Evidently).
2. **Le score change-t-il ?** Même mesure sur le score du modèle : c'est ce que voient les seuils de décision.
3. **La performance baisse-t-elle ?** PR-AUC sur les paiements dont la vérité est connue (30 jours de retard),
   comparée à celle de la période de validation. Critère de H7 : baisse de moins de 5 points.

Statut : `alerte` si la performance baisse de plus de 5 points, `a_surveiller` si les données ou le score
dérivent, `ok` sinon. Une dérive des données seule ne déclenche pas d'alerte : le modèle est réentraîné chaque nuit,
ce qui compte est qu'il reste bon.

Usage :
    python -m ml.derive --historique               # mois par mois sur la période rejouée -> resultats/derive.md (H7)
    python -m ml.derive --date-calcul 2020-09-01   # une nuit : 7 derniers jours, base préparée
    python -m ml.derive --date-calcul 2020-09-01 --source gold --echec-si-alerte   # DAG de nuit (M3-07)

Rapports Evidently (HTML) dans data/ml/derive/ ; chaque nuit est aussi enregistrée dans MLflow
(expérience « fraudguard-derive »), pour suivre la dérive dans le temps.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import FEATURES
from ml.metrics import pr_auc

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
DOSSIER_RAPPORTS = Path(__file__).resolve().parent.parent / "data" / "ml" / "derive"
EXPERIENCE = "fraudguard-derive"

SEUIL_DISTANCE = 0.1  # au-delà, une colonne dérive (défaut d'Evidently pour ces distances)
PART_DERIVE = 0.5  # le jeu de données dérive si la moitié des features dérivent (défaut d'Evidently)
BAISSE_PR_AUC_MAX = 0.05  # H7 : écart de PR-AUC < 5 points
FENETRE_JOURS = 7  # paiements récents comparés à l'entraînement
DELAI_ETIQUETTES = 30  # jours avant de connaître la vérité (docs/features.md)
FENETRE_PERFORMANCE = 30  # jours de paiements étiquetés pour la PR-AUC
TAILLE_REFERENCE = 30_000  # échantillon de l'entraînement (tiré une fois, graine fixe)
CATEGORIELLES = ("categorie", "nuit", "jour_semaine", "tranche_age", "commercant_deja_vu_30j")
COLONNES = (*FEATURES, "score")
METHODES = {"wasserstein": "Wasserstein", "jensenshannon": "Jensen-Shannon"}


# ---------------------------------------------------------------- mesures

def mesurer_derive(reference: pd.DataFrame, courant: pd.DataFrame, html: Path | None = None) -> dict:
    """Dérive de chaque feature et du score (Evidently). Écrit le rapport HTML si `html` est donné."""
    from evidently import DataDefinition, Dataset, Report
    from evidently.presets import DataDriftPreset

    cat = [c for c in COLONNES if c in CATEGORIELLES]
    num = [c for c in COLONNES if c not in CATEGORIELLES]

    def jeu(df):
        d = df[list(COLONNES)].copy()
        for c in cat:
            d[c] = d[c].astype(str)
        return Dataset.from_pandas(d, data_definition=DataDefinition(numerical_columns=num, categorical_columns=cat))

    rapport = Report([DataDriftPreset(num_method="wasserstein", cat_method="jensenshannon",
                                      threshold=SEUIL_DISTANCE, drift_share=PART_DERIVE)])
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")  # Evidently prévient sur les colonnes constantes : sans effet ici
        resultat = rapport.run(jeu(courant), jeu(reference))
    if html is not None:
        html.parent.mkdir(parents=True, exist_ok=True)
        resultat.save_html(str(html))

    colonnes = {}
    for m in resultat.dict()["metrics"]:
        config = m.get("config", {})
        if config.get("type", "").endswith("ValueDrift"):
            v = float(m["value"])
            colonnes[config["column"]] = {"distance": round(v, 4), "methode": config.get("method", ""),
                                          "derive": bool(v >= SEUIL_DISTANCE)}
    features = [c for c in FEATURES if c in colonnes]
    derivees = [c for c in features if colonnes[c]["derive"]]
    part = len(derivees) / len(features) if features else 0.0
    return {
        "colonnes": colonnes,
        "features_derivees": derivees,
        "part_features_derivees": round(part, 4),
        "derive_donnees": bool(part >= PART_DERIVE),
        "distance_score": colonnes.get("score", {}).get("distance"),
        "derive_score": bool(colonnes.get("score", {}).get("derive", False)),
        "lignes_reference": len(reference), "lignes_courant": len(courant),
    }


def mesurer_performance(y, score, pr_auc_reference: float) -> dict:
    y = np.asarray(y).astype(bool)
    if len(y) == 0 or not y.any():
        return {"lignes": len(y), "fraudes": int(y.sum()), "pr_auc": None, "pr_auc_reference": pr_auc_reference,
                "ecart": None, "baisse": False}
    p = pr_auc(y, score)
    ecart = round(p - pr_auc_reference, 4)
    return {"lignes": len(y), "fraudes": int(y.sum()), "pr_auc": p, "pr_auc_reference": pr_auc_reference,
            "ecart": ecart, "baisse": bool(ecart < -BAISSE_PR_AUC_MAX)}


def statut(derive: dict, perf: dict) -> str:
    if perf.get("baisse"):
        return "alerte"
    if derive["derive_donnees"] or derive["derive_score"]:
        return "a_surveiller"
    return "ok"


def entre(df: pd.DataFrame, debut: pd.Timestamp, fin: pd.Timestamp) -> pd.DataFrame:
    t = pd.to_datetime(df["event_time"])
    return df[(t >= debut) & (t < fin)]


def analyser_nuit(reference: pd.DataFrame, pr_auc_reference: float, courant: pd.DataFrame,
                  date_calcul: pd.Timestamp, html: Path | None = None) -> dict:
    """Ce que fait le DAG chaque nuit : 7 derniers jours pour les données, 30 jours étiquetés pour la performance."""
    recents = entre(courant, date_calcul - pd.Timedelta(days=FENETRE_JOURS), date_calcul)
    fin_etiq = date_calcul - pd.Timedelta(days=DELAI_ETIQUETTES)
    etiquetes = entre(courant, fin_etiq - pd.Timedelta(days=FENETRE_PERFORMANCE), fin_etiq)
    etiquetes = etiquetes[etiquetes["is_fraud"].notna()]
    if recents.empty:
        raise ValueError(f"aucun paiement dans les {FENETRE_JOURS} jours avant le {date_calcul.date()}")
    derive = mesurer_derive(reference, recents, html)
    perf = mesurer_performance(etiquetes["is_fraud"].astype(int), etiquetes["score"], pr_auc_reference)
    return {"date_calcul": str(date_calcul.date()), "derive": derive, "performance": perf,
            "statut": statut(derive, perf)}


def analyser_historique(reference: pd.DataFrame, pr_auc_reference: float, rejeu: pd.DataFrame,
                        html: Path | None = None) -> dict:
    """Mois par mois sur la période rejouée, vérité comprise (on regarde après coup), et verdict de H7."""
    mois = pd.to_datetime(rejeu["event_time"]).dt.to_period("M")
    lignes = []
    for m in sorted(mois.unique()):
        part = rejeu[mois == m]
        d = mesurer_derive(reference, part)
        p = mesurer_performance(part["is_fraud"].astype(int), part["score"], pr_auc_reference)
        lignes.append({"mois": str(m), "lignes": len(part), "fraudes": p["fraudes"],
                       "taux_fraude": round(p["fraudes"] / len(part), 5) if len(part) else 0.0,
                       "part_features_derivees": d["part_features_derivees"],
                       "features_derivees": d["features_derivees"], "distance_score": d["distance_score"],
                       "pr_auc": p["pr_auc"], "ecart": p["ecart"], "statut": statut(d, p)})
    tout = mesurer_derive(reference, rejeu, html)
    perf = mesurer_performance(rejeu["is_fraud"].astype(int), rejeu["score"], pr_auc_reference)
    return {"mois": lignes, "rejeu": {"derive": tout, "performance": perf, "statut": statut(tout, perf)},
            "h7": {"pr_auc_validation": pr_auc_reference, "pr_auc_rejeu": perf["pr_auc"], "ecart": perf["ecart"],
                   "validee": bool(perf["ecart"] is not None and perf["ecart"] >= -BAISSE_PR_AUC_MAX)}}


# ---------------------------------------------------------------- données

def scorer(modele, df: pd.DataFrame) -> np.ndarray:
    from ml.modele import matrice

    return modele.booster.predict(matrice(df[list(FEATURES)])) if len(df) else np.zeros(0)


def depuis_base(modele) -> tuple[pd.DataFrame, pd.DataFrame, float, pd.DataFrame]:
    """Base Sparkov préparée : (référence, validation, PR-AUC de validation, tous les paiements notés)."""
    from ml.donnees import SORTIE, charger
    from ml.features import calculer_features

    if not Path(SORTIE).exists():
        raise FileNotFoundError(f"{SORTIE} absent : lance d'abord « python -m ml.donnees »")
    df = charger(SORTIE)
    f = calculer_features(df)
    tout = pd.concat([df[["transaction_id", "event_time", "periode"]].reset_index(drop=True),
                      f[list(FEATURES)].reset_index(drop=True)], axis=1)
    tout["is_fraud"] = df["is_fraud"].to_numpy()
    tout["score"] = scorer(modele, tout)
    periode = tout["periode"].astype(str)
    entrainement = tout[periode == "entrainement"]
    reference = entrainement.sample(min(TAILLE_REFERENCE, len(entrainement)), random_state=0)
    validation = tout[periode == "validation"]
    return reference, validation, pr_auc(validation["is_fraud"], validation["score"]), tout


def depuis_gold(modele, racine: str | None = None) -> pd.DataFrame:
    """Les paiements récents tels que les écrit Gold (M3-05), notés par le modèle servi."""
    from quality.controles import charger

    filesystem = None
    if not racine:
        from batch.s3 import config
        from quality.controles import systeme_fichiers

        cfg = config()
        filesystem, racine = systeme_fichiers(cfg), cfg["bucket"]
    g = charger(f"{racine}/gold/features_transactions", filesystem)
    if g is None or g.empty:
        raise FileNotFoundError("gold/features_transactions vide : lance d'abord « python -m batch.gold »")
    g = g.copy()
    g["score"] = scorer(modele, g)
    return g


# ---------------------------------------------------------------- sorties

def _pct(v) -> str:
    return "—" if v is None else f"{v:.1%}"


def _nb(v, fmt=".3f") -> str:
    return "—" if v is None else format(v, fmt)


def graphique(hist: dict, chemin: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    mois = [m["mois"] for m in hist["mois"]]
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
    a1.bar(mois, [m["part_features_derivees"] for m in hist["mois"]], color="#8e7cc3", label="features qui dérivent")
    a1.plot(mois, [m["distance_score"] for m in hist["mois"]], "o-", color="#e06666", label="distance du score")
    a1.axhline(PART_DERIVE, ls="--", color="grey", lw=1)
    a1.axhline(SEUIL_DISTANCE, ls=":", color="#e06666", lw=1)
    a1.set_ylabel("part / distance")
    a1.legend(loc="upper left", fontsize=8)
    a1.set_title("Dérive des données et du score par rapport à l'entraînement")
    a2.plot(mois, [m["pr_auc"] for m in hist["mois"]], "o-", color="#3d85c6", label="PR-AUC du mois")
    ref = hist["h7"]["pr_auc_validation"]
    a2.axhline(ref, color="grey", lw=1, label=f"validation ({ref:.3f})")
    a2.axhline(ref - BAISSE_PR_AUC_MAX, ls="--", color="#cc0000", lw=1, label="seuil d'alerte (−5 points)")
    a2.set_ylabel("PR-AUC")
    a2.legend(loc="lower left", fontsize=8)
    a2.set_title("Performance mois par mois (vérité connue après coup)")
    fig.tight_layout()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(chemin, dpi=110)
    plt.close(fig)
    return chemin


def rapport_historique(hist: dict, version: str) -> str:
    h7 = hist["h7"]
    r = hist["rejeu"]
    d = r["derive"]
    lignes = [
        f"# Suivi de dérive (M5-08) — modèle {version}",
        "",
        (f"Référence : {d['lignes_reference']:,} paiements tirés de la période d'entraînement. Distance de "
         f"Wasserstein (numériques) ou de Jensen-Shannon (catégorielles) ; une colonne dérive au-delà de "
         f"{SEUIL_DISTANCE}, les données dérivent si {PART_DERIVE:.0%} des features dérivent. Alerte si la "
         "PR-AUC baisse de plus de 5 points (H7)."),
        "",
        "## Mois par mois sur la période rejouée (fraudTest)",
        "",
        "| Mois | Paiements | Taux de fraude | Features qui dérivent | Distance du score | PR-AUC | Écart | Statut |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
        *(f"| {m['mois']} | {m['lignes']:,} | {m['taux_fraude']:.2%} | {m['part_features_derivees']:.0%} "
          f"({', '.join(m['features_derivees']) or 'aucune'}) | {_nb(m['distance_score'])} | {_nb(m['pr_auc'])} "
          f"| {_nb(m['ecart'], '+.3f')} | {m['statut']} |" for m in hist["mois"]),
        "",
        "![Dérive mois par mois](derive.png)",
        "",
        "## Toute la période rejouée",
        "",
        (f"- Features qui dérivent : {len(d['features_derivees'])} sur {len(FEATURES)} "
         f"({', '.join(d['features_derivees']) or 'aucune'})."),
        f"- Distance du score : {_nb(d['distance_score'])} ({'dérive' if d['derive_score'] else 'stable'}).",
        "",
        "| Feature | Distance | Méthode | Dérive |",
        "|---|---:|---|---|",
        *(f"| {c} | {v['distance']:.3f} | {METHODES.get(v['methode'], v['methode'])} "
          f"| {'oui' if v['derive'] else 'non'} |" for c, v in sorted(d["colonnes"].items(), key=lambda kv: -kv[1]["distance"])),
        "",
        "## H7 : le modèle reste-t-il stable dans le temps ?",
        "",
        (f"PR-AUC en validation : **{h7['pr_auc_validation']:.3f}** ; sur toute la période rejouée : "
         f"**{_nb(h7['pr_auc_rejeu'])}** (écart {_nb(h7['ecart'], '+.3f')}). Critère : baisse de moins de 5 points. "
         f"**H7 {'validée' if h7['validee'] else 'non validée'}.**"),
        "",
    ]
    return "\n".join(lignes)


def enregistrer_mlflow(res: dict, html: Path | None, tracking_uri: str, version: str) -> str:
    import mlflow

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIENCE)
    d, p = res["derive"], res["performance"]
    with mlflow.start_run(run_name=f"derive-{res['date_calcul']}") as run:
        mlflow.set_tags({"statut": res["statut"], "date_calcul": res["date_calcul"], "model_version": version})
        metriques = {"part_features_derivees": d["part_features_derivees"],
                     "nb_features_derivees": len(d["features_derivees"]),
                     "distance_score": d["distance_score"], "pr_auc": p["pr_auc"], "ecart_pr_auc": p["ecart"]}
        mlflow.log_metrics({k: float(v) for k, v in metriques.items() if v is not None})
        mlflow.log_dict(res, "derive.json")
        if html is not None and html.exists():
            mlflow.log_artifact(str(html))
        return run.info.run_id


def resume_nuit(res: dict) -> str:
    d, p = res["derive"], res["performance"]
    return (f"Dérive du {res['date_calcul']} : statut {res['statut'].upper()}\n"
            f"- données : {len(d['features_derivees'])} feature(s) sur {len(FEATURES)} dérivent "
            f"({', '.join(d['features_derivees']) or 'aucune'})\n"
            f"- score : distance {_nb(d['distance_score'])} ({'dérive' if d['derive_score'] else 'stable'})\n"
            f"- performance ({p['fraudes']} fraudes étiquetées) : PR-AUC {_nb(p['pr_auc'])} "
            f"contre {p['pr_auc_reference']:.3f} en validation (écart {_nb(p['ecart'], '+.3f')})")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Suivi de dérive du modèle avec Evidently (M5-08).")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--historique", action="store_true", help="mois par mois sur la période rejouée (H7)")
    mode.add_argument("--date-calcul", help="une nuit, AAAA-MM-JJ : 7 derniers jours et 30 jours étiquetés")
    p.add_argument("--source", choices=("base", "gold"), default="base",
                   help="paiements récents : base Sparkov préparée, ou Gold (Data Lake, DAG de nuit)")
    p.add_argument("--racine", help="Data Lake local pour --source gold (défaut : S3)")
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    p.add_argument("--sans-mlflow", action="store_true", help="ne pas enregistrer la nuit dans MLflow")
    p.add_argument("--echec-si-alerte", action="store_true", help="code de sortie 1 si statut alerte (Airflow)")
    p.add_argument("--rapports", type=Path, default=DOSSIER_RAPPORTS, help="dossier des rapports HTML")
    args = p.parse_args(argv)
    if args.tracking_uri is None:
        from ml.train import TRACKING_LOCAL
        args.tracking_uri = TRACKING_LOCAL

    from ml.modele import ModeleFraudGuard

    modele = ModeleFraudGuard.charger(tracking_uri=args.tracking_uri)
    print(f"Modèle {modele.version} : features et scores de la base préparée ...", flush=True)
    try:
        reference, _, pr_auc_reference, tout = depuis_base(modele)
    except FileNotFoundError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1

    if args.historique:
        rejeu = tout[tout["periode"].astype(str) == "rejeu"]
        hist = analyser_historique(reference, pr_auc_reference, rejeu, args.rapports / "derive_rejeu.html")
        hist["version"] = modele.version
        DOSSIER_RESULTATS.mkdir(parents=True, exist_ok=True)
        graphique(hist, DOSSIER_RESULTATS / "derive.png")
        texte = rapport_historique(hist, modele.version)
        (DOSSIER_RESULTATS / "derive.md").write_text(texte, encoding="utf-8")
        (DOSSIER_RESULTATS / "derive.json").write_text(json.dumps(hist, indent=2, ensure_ascii=False),
                                                         encoding="utf-8")
        print(texte)
        return 0

    date_calcul = pd.Timestamp(args.date_calcul)
    try:
        courant = depuis_gold(modele, args.racine) if args.source == "gold" else tout
    except (FileNotFoundError, ValueError) as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    html = args.rapports / f"derive_{date_calcul.date()}.html"
    try:
        res = analyser_nuit(reference, pr_auc_reference, courant, date_calcul, html)
    except ValueError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    res["model_version"] = modele.version
    html.with_suffix(".json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    if not args.sans_mlflow:
        enregistrer_mlflow(res, html, args.tracking_uri, modele.version)
    print(resume_nuit(res))
    print(f"Rapport Evidently : {html}")
    return 1 if args.echec_si_alerte and res["statut"] == "alerte" else 0


if __name__ == "__main__":
    sys.exit(main())
