"""Seuils de décision accepter / 3-D Secure / refuser, choisis par le coût (M5-05, hypothèse H4).

Deux seuils découpent le score en trois zones (comme api/decision.py) :
    score < seuil_3ds                -> accepter
    seuil_3ds ≤ score < seuil_refus  -> 3ds (le client confirme le paiement)
    score ≥ seuil_refus              -> refuser

Coût d'une décision (extension à trois zones de la formule du Livrable 1 :
« fraudes manquées + 5 € par faux positif + 3 € par alerte ») :

    | Décision  | Paiement légitime                  | Fraude                                        |
    |-----------|------------------------------------|-----------------------------------------------|
    | accepter  | 0                                  | montant perdu                                 |
    | 3ds       | 5 (gêne) + 3 (alerte)              | 3 + (1 - EFFICACITE_3DS) × montant            |
    | refuser   | COUT_REFUS_LEGITIME + 3            | 3                                             |

Les deux paramètres nouveaux sont des HYPOTHÈSES (docs/hypotheses.md) : leur effet est mesuré par une
analyse de sensibilité. Les seuils sont choisis sur `validation`, puis jugés sur `rejeu` (jamais vu).

Usage :
    python -m ml.seuils            # modèle champion de MLflow -> ml/resultats/seuils.md, seuils.png
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from ml.metrics import (  # coût à trois zones, partagé avec la page Importer (M5-07)
    COUTS,
    Couts,
)

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
# Seuils possibles : au millième sous 0,01 (le modèle sépare très bien, l'optimum peut être très bas), puis au centième
GRILLE = np.round(np.r_[np.arange(0.001, 0.01, 0.001), np.arange(0.01, 1.0001, 0.01)], 3)
SEUILS_API = (0.50, 0.85)  # réglage actuel de l'API (api/decision.py) = référence de H4




def _suffixe(v: np.ndarray) -> np.ndarray:
    """Somme de chaque position jusqu'à la fin (et 0 après la fin)."""
    return np.r_[np.cumsum(v[::-1])[::-1], 0.0]


def _cumuls(score, y, montants):
    """Pour chaque seuil g de la grille : nb de légitimes, nb de fraudes, montant des fraudes avec score ≥ g."""
    y = np.asarray(y).astype(bool)
    score = np.asarray(score, float)
    montants = np.asarray(montants, float)
    ordre = np.argsort(score)
    s, yy, mm = score[ordre], y[ordre], montants[ordre]
    debut = np.searchsorted(s, GRILLE, side="left")  # premier indice avec score ≥ g
    leg, fra, mon = _suffixe((~yy).astype(float)), _suffixe(yy.astype(float)), _suffixe(np.where(yy, mm, 0.0))
    total = (float((~y).sum()), float(y.sum()), float(montants[y].sum()))
    # ajoute « au-delà de 1 » (personne) pour permettre « jamais de refus »
    return (np.r_[leg[debut], 0.0], np.r_[fra[debut], 0.0], np.r_[mon[debut], 0.0], total)


def matrice_couts(score, y, montants, couts: Couts = COUTS) -> np.ndarray:
    """Coût total pour chaque couple (seuil_3ds = GRILLE[i], seuil_refus = GRILLE[j] ou « jamais »), j ≥ i.

    Renvoie un tableau (G, G+1) ; les couples interdits (seuil_refus < seuil_3ds) valent +inf.
    La dernière colonne = aucun refus (seuil_refus au-delà de 1).
    """
    leg, fra, mon, (_, _, mon_tot) = _cumuls(score, y, montants)
    g = len(GRILLE)
    i = np.arange(g)[:, None]
    j = np.arange(g + 1)[None, :]
    # zones : [i, j) = 3ds ; [j, fin) = refus ; avant i = accepter
    leg_3ds, fra_3ds, mon_3ds = leg[i] - leg[j], fra[i] - fra[j], mon[i] - mon[j]
    leg_ref, fra_ref = leg[j], fra[j]
    mon_accepte = mon_tot - mon[i]
    cout = (
        mon_accepte
        + leg_3ds * (couts.gene_3ds + couts.alerte)
        + fra_3ds * couts.alerte + (1 - couts.efficacite_3ds) * mon_3ds
        + leg_ref * (couts.refus_legitime + couts.alerte)
        + fra_ref * couts.alerte
    )
    return np.where(j >= i, cout, np.inf)


def optimiser(score, y, montants, couts: Couts = COUTS) -> dict:
    m = matrice_couts(score, y, montants, couts)
    i, j = np.unravel_index(np.argmin(m), m.shape)
    return {"seuil_3ds": float(GRILLE[i]), "seuil_refus": float(GRILLE[j]) if j < len(GRILLE) else 1.0,
            "jamais_de_refus": bool(j == len(GRILLE)), "cout": round(float(m[i, j]), 2)}


def simuler(score, y, montants, seuil_3ds: float, seuil_refus: float, couts: Couts = COUTS) -> dict:
    """Effet d'un réglage : nombre de décisions par zone, fraudes manquées, coût (réutilisable par M5-09)."""
    y = np.asarray(y).astype(bool)
    score = np.asarray(score, float)
    montants = np.asarray(montants, float)
    acc = score < seuil_3ds
    ref = score >= seuil_refus
    tds = ~acc & ~ref
    cout = (montants[acc & y].sum()
            + (tds & ~y).sum() * (couts.gene_3ds + couts.alerte)
            + (tds & y).sum() * couts.alerte + (1 - couts.efficacite_3ds) * montants[tds & y].sum()
            + (ref & ~y).sum() * (couts.refus_legitime + couts.alerte)
            + (ref & y).sum() * couts.alerte)
    return {
        "seuil_3ds": seuil_3ds, "seuil_refus": seuil_refus,
        "accepter": int(acc.sum()), "3ds": int(tds.sum()), "refuser": int(ref.sum()),
        "fraudes_acceptees": int((acc & y).sum()), "fraudes_en_3ds": int((tds & y).sum()),
        "fraudes_refusees": int((ref & y).sum()),
        "legitimes_en_3ds": int((tds & ~y).sum()), "legitimes_refuses": int((ref & ~y).sum()),
        "montant_fraude_accepte": round(float(montants[acc & y].sum()), 2),
        "cout": round(float(cout), 2),
    }


def sensibilite(score, y, montants, efficacites=(0.70, 0.90, 0.99), refus=(10.0, 25.0, 50.0)) -> pd.DataFrame:
    """Seuils optimaux selon les hypothèses de coût (choisis sur la même période)."""
    lignes = []
    for e in efficacites:
        for r in refus:
            o = optimiser(score, y, montants, Couts(efficacite_3ds=e, refus_legitime=r))
            lignes.append({"efficacite_3ds": e, "cout_refus_legitime": r, "seuil_3ds": o["seuil_3ds"],
                           "seuil_refus": "jamais" if o["jamais_de_refus"] else o["seuil_refus"]})
    return pd.DataFrame(lignes)


def graphique(score_va, y_va, m_va, choix: dict, chemin: Path, couts: Couts = COUTS) -> Path:
    """Coût sur la validation selon seuil_3ds (seuil_refus optimal pour chacun), avec les deux réglages."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    m = matrice_couts(score_va, y_va, m_va, couts)
    meilleur = m.min(axis=1)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.plot(GRILLE, meilleur / 1000, color="#3b6ea8", lw=2)
    ax.axvline(choix["seuil_3ds"], color="#2e8b57", ls="--", lw=1.2,
               label=f"choisi : 3DS dès {choix['seuil_3ds']:.3f}")
    ax.axvline(SEUILS_API[0], color="#c0392b", ls=":", lw=1.2, label=f"actuel : 3DS dès {SEUILS_API[0]:.2f}")
    ax.set_xlabel("seuil 3-D Secure (seuil de refus optimal pour chaque valeur)")
    ax.set_ylabel("coût total sur la validation (k€)")
    ax.set_title("Coût selon le seuil 3-D Secure")
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False)
    fig.tight_layout()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(chemin, dpi=130)
    plt.close(fig)
    return chemin


# ------------------------------------------------------------------ ligne de commande

def _scores(tracking_uri: str | None):
    """Scores du modèle champion (et du détecteur d'anomalie) sur validation et rejeu."""
    from ml.donnees import SORTIE, charger
    from ml.features import calculer_features
    from ml.modele import ModeleFraudGuard, matrice

    df = charger(SORTIE)
    x = matrice(calculer_features(df))
    modele = ModeleFraudGuard.charger(tracking_uri=tracking_uri)
    periode = df["periode"].astype(str).to_numpy()
    sortie = {"version": modele.version}
    for p in ("validation", "rejeu"):
        m = periode == p
        sortie[p] = {
            "y": df["is_fraud"].to_numpy()[m], "montants": df["amount"].to_numpy()[m],
            "score": modele.booster.predict(x[m]),
            "anomalie": modele.anomalie.score(x[m]) if modele.anomalie is not None else None,
            "seuil_anomalie": modele.anomalie.seuil if modele.anomalie is not None else None,
        }
    return modele, sortie


def avec_anomalie(score, anomalie, seuil_anomalie, seuil_3ds):
    """Score servi quand le détecteur est actif : une anomalie fait passer au moins en 3-D Secure."""
    if anomalie is None:
        return score
    return np.where(anomalie >= seuil_anomalie, np.maximum(score, seuil_3ds), score)


def rapport(res: dict) -> str:
    va, re = res["validation"], res["rejeu"]
    c, choix = res["couts"], res["choix"]
    hypotheses = (f"Hypothèses de coût : 3-D Secure = gêne de {c['gene_3ds']:.0f} € pour un client légitime et stoppe "
                  f"{c['efficacite_3ds']:.0%} des fraudes ; refus d'un client légitime = {c['refus_legitime']:.0f} € ; "
                  f"toute alerte = {c['alerte']:.0f} €.")
    sans_refus = " (aucun refus automatique)" if choix["jamais_de_refus"] else ""
    reglage = f"- **seuil_3ds = {choix['seuil_3ds']:.3f}**, **seuil_refus = {choix['seuil_refus']:.3f}**{sans_refus}"
    etat = "activé" if res["utiliser_anomalie"] else "désactivé"
    detecteur = (f"- détecteur d'anomalie : **{etat}** (gardé seulement s'il fait baisser le coût sur la validation "
                 "avec ces seuils)")
    l = [f"# Seuils de décision (M5-05) — modèle {res['version']}", "",
         "Choisis sur `validation` en minimisant le coût total, jugés sur `rejeu` (jamais vu).", "", hypotheses, "",
         "## Réglage recommandé", "", reglage, detecteur, "",
         "## Effet sur la période rejouée", "",
         "| Réglage | 3DS dès | Refus dès | Acceptés | 3DS | Refusés | Fraudes acceptées | Légitimes refusés | Coût |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for nom, s in (("actuel (API)", re["actuel"]), ("**recommandé**", re["recommande"])):
        l.append(f"| {nom} | {s['seuil_3ds']:.3f} | {s['seuil_refus']:.3f} | {s['accepter']:,} | {s['3ds']:,} | "
                 f"{s['refuser']:,} | {s['fraudes_acceptees']:,} | {s['legitimes_refuses']:,} | {s['cout']:,.0f} |")
    gain, gain_va = res["h4"]["reduction_rejeu"], res["h4"]["reduction_validation"]
    verdict = "validée" if gain >= 0.20 else "rejetée"
    l += ["", (f"**Verdict H4 (coût réduit d'au moins 20 % par rapport au réglage actuel, période rejeu) : {verdict}** "
               f"({gain:.1%} ; validation : {gain_va:.1%})."), "",
          "## Sensibilité aux hypothèses (seuils optimaux sur la validation)", "",
          pd.DataFrame(res["sensibilite"]).to_markdown(index=False), "",
          "![Coût selon le seuil 3-D Secure](seuils.png)", "",
          f"Validation : coût actuel {va['actuel']['cout']:,.0f} → recommandé {va['recommande']['cout']:,.0f}."]
    return "\n".join(l) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Choisit les seuils accepter / 3DS / refuser par le coût.")
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / "seuils.md")
    p.add_argument("--sans-mlflow", action="store_true", help="ne pas écrire les seuils dans le registre")
    args = p.parse_args(argv)
    if args.tracking_uri is None:
        from ml.train import TRACKING_LOCAL
        args.tracking_uri = TRACKING_LOCAL

    print("Scores du modèle champion ...")
    modele, d = _scores(args.tracking_uri)
    va, re = d["validation"], d["rejeu"]
    couts = Couts()

    # 1. meilleurs seuils sans, puis avec le détecteur d'anomalie (choix sur la validation)
    sans = optimiser(va["score"], va["y"], va["montants"], couts)
    utiliser, choix = False, sans
    if va["anomalie"] is not None:
        # le seuil 3ds change le score servi (une anomalie remonte au seuil 3ds) : pour chaque seuil 3ds,
        # on recalcule les scores servis puis on cherche le meilleur seuil de refus
        meilleur = None
        for k, s3 in enumerate(GRILLE):
            ligne = matrice_couts(avec_anomalie(va["score"], va["anomalie"], va["seuil_anomalie"], s3),
                                  va["y"], va["montants"], couts)[k]
            j = int(np.argmin(ligne))
            if meilleur is None or ligne[j] < meilleur["cout"]:
                meilleur = {"seuil_3ds": float(s3), "seuil_refus": float(GRILLE[j]) if j < len(GRILLE) else 1.0,
                            "jamais_de_refus": bool(j == len(GRILLE)), "cout": round(float(ligne[j]), 2)}
        if meilleur["cout"] < sans["cout"]:
            utiliser, choix = True, meilleur

    def evaluer(part, s3, sr, actif):
        sc = avec_anomalie(part["score"], part["anomalie"], part["seuil_anomalie"], s3) if actif else part["score"]
        return simuler(sc, part["y"], part["montants"], s3, sr, couts)

    sr_choisi = choix["seuil_refus"] if not choix["jamais_de_refus"] else 1.0001
    actif_actuel = modele.utiliser_anomalie
    res = {
        "version": modele.version, "couts": asdict(couts), "choix": choix, "utiliser_anomalie": utiliser,
        "validation": {"actuel": evaluer(va, *SEUILS_API, actif_actuel), "recommande": evaluer(va, choix["seuil_3ds"],
                                                                                            sr_choisi, utiliser)},
        "rejeu": {"actuel": evaluer(re, *SEUILS_API, actif_actuel), "recommande": evaluer(re, choix["seuil_3ds"],
                                                                                    sr_choisi, utiliser)},
        "sensibilite": sensibilite(va["score"], va["y"], va["montants"]).to_dict(orient="records"),
    }
    for part in ("validation", "rejeu"):
        res[part]["recommande"]["seuil_refus"] = min(res[part]["recommande"]["seuil_refus"], 1.0)
    res["h4"] = {f"reduction_{p}": round(1 - res[p]["recommande"]["cout"] / res[p]["actuel"]["cout"], 4)
                 for p in ("validation", "rejeu")}

    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    graphique(va["score"], va["y"], va["montants"], choix, args.sortie.parent / "seuils.png", couts)
    args.sortie.write_text(rapport(res), encoding="utf-8")
    args.sortie.with_suffix(".json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    if not args.sans_mlflow:
        # M5-09 : part réelle de fraudes par tranche de score, pour simuler un réglage sur la page Réglages
        from ml.simulation import Calibration

        calibration = Calibration.apprendre(va["score"], va["y"])
        publier(modele.version, choix, utiliser, args.tracking_uri, calibration)
    print(rapport(res))
    return 0


def publier(version: str, choix: dict, utiliser_anomalie: bool, tracking_uri: str, calibration=None) -> None:
    """Écrit le réglage recommandé en étiquettes de la version du modèle (lues par ModeleFraudGuard.charger).

    calibration (ml.simulation.Calibration, M5-09) : enregistrée en artefact du run du modèle.
    """
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(tracking_uri)
    nom, numero = version.removeprefix("lightgbm-").split("@")
    client = MlflowClient()
    for cle, valeur in (("seuil_3ds", choix["seuil_3ds"]), ("seuil_refus", choix["seuil_refus"]),
                        ("utiliser_anomalie", str(utiliser_anomalie).lower())):
        client.set_model_version_tag(nom, numero, cle, str(valeur))
    if calibration is not None:
        from ml.simulation import publier_calibration

        publier_calibration(version, calibration, tracking_uri)
    print(f"MLflow : seuils{' et calibration' if calibration is not None else ''} écrits sur {nom} version {numero}")


if __name__ == "__main__":
    sys.exit(main())
