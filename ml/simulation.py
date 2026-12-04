"""Simulation de l'effet des seuils sur le coût (M5-09) : page Réglages, PUT /config/thresholds?simuler=true.

Le problème : sur les dernières 24 h, on ne connaît presque jamais la vérité. Une fraude n'est signalée que des
semaines plus tard, et seules les alertes déjà traitées par un analyste disent « fraude » ou « fausse alerte ».
Compter seulement ces alertes (méthode provisoire de l'API) ne voit pas les fraudes parmi les paiements acceptés :
baisser un seuil n'y montre jamais de fraude rattrapée, seulement des alertes en plus.

La méthode de M5-09 : pour chaque paiement des 24 h,
- la vérité si on la connaît (alerte confirmée = fraude, fausse alerte = légitime) ;
- sinon la **probabilité de fraude** donnée par le score, **calibrée** sur la période de validation (le score du
  modèle n'est pas exactement une probabilité : on mesure, par tranche de score, la part réelle de fraudes).

Le coût simulé est alors l'**espérance** du coût à trois zones de M5-05 (ml.metrics.Couts) :

    accepter : p × montant
    3ds      : (1 - p) × (gêne + alerte) + p × (alerte + (1 - efficacité) × montant)
    refuser  : (1 - p) × (refus à tort + alerte) + p × alerte

Avec la vérité de tous les paiements (p = 0 ou 1), c'est exactement le coût de ml.seuils.simuler.

La calibration est apprise chaque nuit par ml.seuils (DAG, M3-07) et enregistrée avec le modèle champion
(artefact `calibration.json`, lu par ModeleFraudGuard.charger). Sans calibration, le score brut sert de probabilité.

Contrôle sur les vraies données :
    python -m ml.simulation             # chaque jour de la période rejouée, coût simulé contre coût réel -> resultats/simulation.md
    python -m ml.simulation --publier   # idem, et enregistre la calibration avec le modèle champion
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ml.metrics import COUTS, Couts

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
CHEMIN_CALIBRATION = "calibration.json"  # artefact du run du modèle dans MLflow
# Tranches de score : fines vers zéro, là où se trouvent les seuils choisis par le coût (0,004 / 0,13)
BORNES = (0.0, 1e-4, 3e-4, 1e-3, 2e-3, 4e-3, 7e-3, 0.01, 0.02, 0.05, 0.1, 0.13, 0.2, 0.3, 0.5, 0.7, 0.85, 0.95,
          0.99, 1.0)
LISSAGE = 20.0  # une tranche peu remplie reste proche du score brut
STATUT_VERITE = {"confirmee": 1.0, "fausse_alerte": 0.0}


# ---------------------------------------------------------------- calibration

@dataclass(frozen=True)
class Calibration:
    """Part réelle de fraudes par tranche de score (croissante avec le score)."""

    bornes: tuple[float, ...]
    taux: tuple[float, ...]

    def probabilite(self, score) -> np.ndarray:
        s = np.clip(np.asarray(score, dtype=float), 0.0, 1.0)
        i = np.clip(np.searchsorted(self.bornes, s, side="right") - 1, 0, len(self.taux) - 1)
        return np.asarray(self.taux)[i]

    @classmethod
    def apprendre(cls, score, y, bornes=BORNES, lissage: float = LISSAGE) -> Calibration:
        s = np.clip(np.asarray(score, dtype=float), 0.0, 1.0)
        y = np.asarray(y).astype(float)
        b = np.asarray(bornes, dtype=float)
        i = np.clip(np.searchsorted(b, s, side="right") - 1, 0, len(b) - 2)
        n = np.bincount(i, minlength=len(b) - 1).astype(float)
        fraudes = np.bincount(i, weights=y, minlength=len(b) - 1)
        somme_scores = np.bincount(i, weights=s, minlength=len(b) - 1)
        milieu = (b[:-1] + b[1:]) / 2
        a_priori = np.where(n > 0, somme_scores / np.maximum(n, 1), milieu)
        taux = (fraudes + lissage * a_priori) / (n + lissage)
        return cls(tuple(float(x) for x in b), tuple(round(float(t), 6) for t in _croissante(taux, n + lissage)))

    def to_dict(self) -> dict:
        return {"bornes": list(self.bornes), "taux": list(self.taux)}

    @classmethod
    def depuis_dict(cls, d: dict) -> Calibration:
        if len(d["bornes"]) != len(d["taux"]) + 1:
            raise ValueError("calibration : il faut une borne de plus que de taux")
        return cls(tuple(float(x) for x in d["bornes"]), tuple(float(x) for x in d["taux"]))


def _croissante(valeurs: np.ndarray, poids: np.ndarray) -> np.ndarray:
    """Régression isotone (pool adjacent violators) : un score plus haut ne peut pas être moins risqué."""
    blocs = []  # [valeur, poids, nombre de tranches]
    for v, w in zip(valeurs, poids, strict=True):
        blocs.append([float(v), float(w), 1])
        while len(blocs) > 1 and blocs[-2][0] > blocs[-1][0]:
            v2, w2, n2 = blocs.pop()
            v1, w1, n1 = blocs.pop()
            blocs.append([(v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    return np.repeat([b[0] for b in blocs], [b[2] for b in blocs])


def probabilites(score, verite=None, calibration: Calibration | None = None) -> np.ndarray:
    """Vérité quand on la connaît (0 ou 1), sinon probabilité de fraude estimée à partir du score."""
    s = np.clip(np.asarray(score, dtype=float), 0.0, 1.0)
    p = calibration.probabilite(s) if calibration is not None else s
    if verite is None:
        return p
    v = np.asarray(verite, dtype=float)
    return np.where(np.isnan(v), p, v)


def publier_calibration(version: str, calibration: Calibration, tracking_uri: str) -> None:
    """Enregistre la calibration en artefact du run de la version du modèle (lue par ModeleFraudGuard.charger)."""
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(tracking_uri)
    nom, numero = version.removeprefix("lightgbm-").split("@")
    client = MlflowClient()
    client.log_dict(client.get_model_version(nom, numero).run_id, calibration.to_dict(), CHEMIN_CALIBRATION)


# ---------------------------------------------------------------- simulation

def simuler(score, montants, seuil_3ds: float, seuil_refus: float, p, couts: Couts = COUTS) -> dict:
    """Décisions et coût attendu d'un réglage, `p` = probabilité de fraude de chaque paiement."""
    s = np.asarray(score, dtype=float)
    m = np.asarray(montants, dtype=float)
    p = np.asarray(p, dtype=float)
    acc = s < seuil_3ds
    ref = s >= seuil_refus
    tds = ~acc & ~ref
    cout = (
        (p * m)[acc].sum()
        + ((1 - p) * (couts.gene_3ds + couts.alerte) + p * (couts.alerte + (1 - couts.efficacite_3ds) * m))[tds].sum()
        + ((1 - p) * (couts.refus_legitime + couts.alerte) + p * couts.alerte)[ref].sum()
    )
    return {
        "accepter": int(acc.sum()), "3ds": int(tds.sum()), "refus": int(ref.sum()),
        "fraudes_attendues": round(float(p.sum()), 2),
        "fraudes_manquees": round(float(p[acc].sum()), 2),
        "legitimes_derangees": round(float((1 - p)[tds | ref].sum()), 2),
        "cout": round(float(cout), 2),
    }


def simuler_journal(decisions: list[dict], statuts: dict[str, str], avant: dict, apres: dict,
                    calibration: Calibration | None = None, couts: Couts = COUTS) -> dict:
    """Réponse de PUT /config/thresholds?simuler=true (docs/api.md § 17) à partir du journal des décisions.

    decisions : [{transaction_id, score, amount}, …] des dernières 24 h ;
    statuts : {transaction_id: statut de l'alerte} (confirmee, fausse_alerte, ouverte).
    """
    lignes = [d for d in decisions if d.get("score") is not None]
    score = np.array([float(d["score"]) for d in lignes])
    montants = np.array([float(d.get("amount") or 0.0) for d in lignes])
    verite = np.array([STATUT_VERITE.get(statuts.get(d.get("transaction_id")), np.nan) for d in lignes])
    p = probabilites(score, verite, calibration)
    resultats = {nom: simuler(score, montants, s["seuil_3ds"], s["seuil_refus"], p, couts)
                 for nom, s in (("avant", avant), ("apres", apres))}

    def vue(r):
        return {"refus": r["refus"], "3ds": r["3ds"], "fraudes_manquees": round(r["fraudes_manquees"], 1)}

    return {
        "simulation": True, "transactions": len(lignes),
        "avant": vue(resultats["avant"]), "apres": vue(resultats["apres"]),
        "cout_estime": {"avant": resultats["avant"]["cout"], "apres": resultats["apres"]["cout"]},
        "verite_connue": int((~np.isnan(verite)).sum()),
        "methode": "score calibré" if calibration is not None else "score brut",
    }


# ---------------------------------------------------------------- contrôle sur les vraies données

PAIRES = {  # réglages comparés au réglage recommandé, comme on les essaierait sur la page Réglages
    "ancien réglage de l'API (0,50 / 0,85)": (0.50, 0.85),
    "plus strict (0,002 / 0,10)": (0.002, 0.10),
    "plus souple (0,01 / 0,20)": (0.01, 0.20),
    "beaucoup plus souple (0,05 / 0,50)": (0.05, 0.50),
}


REEL = "réel"
M509 = "M5-09 : vérité connue + score calibré"
BRUT = "vérité connue + score brut"
PROVISOIRE = "provisoire : vérité connue, aucune fraude ailleurs"
TRAITEES = {"aucune alerte traitée": 0.0, "la moitié traitée": 0.5, "toutes traitées": 1.0}


def methodes(score, y, avant: tuple, calibration: Calibration, traitees) -> dict:
    """Probabilités de fraude selon chaque méthode pour une journée.

    traitees : alertes du réglage actuel déjà traitées par un analyste (leur vérité est connue).
    """
    y = np.asarray(y, dtype=float)
    verite = np.where(traitees, y, np.nan)
    return {
        REEL: y,
        M509: probabilites(score, verite, calibration),
        BRUT: probabilites(score, verite, None),
        PROVISOIRE: np.where(traitees, y, 0.0),  # calcul provisoire de l'API avant M5-09
    }


def controler(jours: list[tuple], avant: tuple, calibration: Calibration, paires=PAIRES, traitees=TRAITEES,
              graine: int = 0) -> dict:
    """jours : [(date, score, y, montants)] dans l'ordre. Écart de coût simulé contre réel, pour chaque réglage.

    Une estimation se juge sur la durée : un jour donné, une seule fraude de plus ou de moins change le signe de
    l'écart réel. On compare donc le total sur la période et le sens de l'écart semaine par semaine.
    """
    rng = np.random.default_rng(graine)
    ecarts = {}  # (cas, méthode, réglage) -> écart par jour
    for jour, score, y, montants in jours:
        tirage = rng.random(len(score))
        for cas, part in traitees.items():
            traite = (np.asarray(score) >= avant[0]) & (tirage < part)
            probas = methodes(score, y, avant, calibration, traite)
            for nom, p in probas.items():
                ca = simuler(score, montants, *avant, p)["cout"]
                for reglage, apres in paires.items():
                    ecarts.setdefault((cas, nom, reglage), []).append(simuler(score, montants, *apres, p)["cout"] - ca)
    semaine = np.arange(len(jours)) // 7

    def par_semaine(v):
        return np.bincount(semaine, weights=np.asarray(v))

    resultats = {}
    for cas in traitees:
        resultats[cas] = {}
        for nom in (M509, BRUT, PROVISOIRE):
            lignes = {}
            for reglage in paires:
                reel = np.asarray(ecarts[(cas, REEL, reglage)])
                est = np.asarray(ecarts[(cas, nom, reglage)])
                rs, es = par_semaine(reel), par_semaine(est)
                lignes[reglage] = {
                    "simule": round(float(est.sum()), 2), "reel": round(float(reel.sum()), 2),
                    "bon_sens_total": bool(np.sign(est.sum()) == np.sign(reel.sum())),
                    "erreur_relative": round(float(abs(est.sum() - reel.sum()) / max(abs(reel.sum()), 1.0)), 4),
                    "bon_sens_semaines": round(float((np.sign(rs) == np.sign(es)).mean()), 4) if len(rs) else None,
                }
            resultats[cas][nom] = {"reglages": lignes,
                                   "bons_totaux": sum(v["bon_sens_total"] for v in lignes.values())}
    reels = {r: round(float(np.sum(ecarts[(next(iter(traitees)), REEL, r)])), 2) for r in paires}
    return {"jours": len(jours), "semaines": int(semaine.max()) + 1 if len(jours) else 0, "reel": reels,
            "cas": resultats}


def _k(v: float) -> str:
    return f"{v:+,.0f}".replace(",", " ")


def rapport(res: dict) -> str:
    av = res["avant"]
    c = res["calibration_rejeu"]
    ctl = res["controle"]
    paires = list(ctl["reel"])
    lignes = [
        f"# Simulation de l'effet des seuils sur le coût (M5-09) — modèle {res['version']}",
        "",
        (f"Contrôle sur les {ctl['jours']} jours de la période rejouée (fraudTest). Chaque jour joue le rôle des "
         "« dernières 24 h » de la page Réglages : on simule le passage du réglage recommandé "
         f"({av[0]} / {av[1]}) à un autre, puis on compare au coût **réel** (vérité complète, connue après coup). "
         "Coût à trois zones de M5-05."),
        "",
        ("Sur les dernières 24 h, la vérité n'est connue que pour les alertes déjà traitées par un analyste. Trois "
         "cas : aucune alerte encore traitée, la moitié, toutes. Méthodes :"),
        "- **M5-09** : vérité des alertes traitées, sinon probabilité de fraude par tranche de score (calibrée sur la validation) ;",
        "- **score brut** : idem, mais le score du modèle pris tel quel comme probabilité ;",
        "- **provisoire** : calcul de l'API avant M5-09, vérité des alertes traitées et aucune fraude ailleurs.",
        "",
        "Écart de coût sur toute la période si l'on passait au réglage essayé (positif = plus cher) :",
        "",
        "| Vérité disponible | Méthode | " + " | ".join(paires) + " | Bon sens sur le total |",
        "|---|---|" + "---:|" * len(paires) + "---:|",
        "| — | **réel** | " + " | ".join(f"**{_k(ctl['reel'][r])}**" for r in paires) + " | — |",
    ]
    for cas, meth in ctl["cas"].items():
        for i, (nom, m) in enumerate(meth.items()):
            debut = f"| {cas}" if i == 0 else "|"
            cellules = " | ".join(
                f"{_k(v['simule'])}{'' if v['bon_sens_total'] else ' ✗'} ({v['bon_sens_semaines']:.0%})"
                for v in (m["reglages"][r] for r in paires))
            lignes.append(f"{debut} | {nom} | {cellules} | {m['bons_totaux']} / {len(paires)} |")
    lignes += [
        "",
        ("Chaque case : écart simulé sur la période (✗ = sens contraire à la réalité), et entre parenthèses la part des "
         f"{ctl['semaines']} semaines où la simulation annonce le bon sens. Pour les réglages proches de l'optimum, "
         "l'effet réel est minime (quelques dollars par jour) et change de signe d'une semaine à l'autre : seul le "
         "total a du sens."),
        "",
        "## Calibration : fraudes attendues contre fraudes réelles sur la période rejouée",
        "",
        "| Mois | Paiements | Fraudes réelles | Attendues (score calibré) | Attendues (score brut) |",
        "|---|---:|---:|---:|---:|",
        *(f"| {m['mois']} | {m['paiements']:,} | {m['fraudes']:,} | {m['calibre']:,.0f} | {m['brut']:,.0f} |" for m in c),
        "",
        "## Conclusion",
        "",
        res["conclusion"],
        "",
    ]
    return "\n".join(lignes)


def conclusion(res: dict) -> str:
    cas = res["controle"]["cas"]
    aucune = cas["aucune alerte traitée"]
    n = len(res["controle"]["reel"])
    ancien = next(iter(res["controle"]["reel"]))
    m, prov = aucune[M509]["reglages"][ancien], aucune[PROVISOIRE]["reglages"][ancien]
    tot = res["calibration_rejeu"]
    reel, attendu, brut = (sum(x["fraudes"] for x in tot), sum(x["calibre"] for x in tot),
                           sum(x["brut"] for x in tot))
    erreur_prov = ("" if prov["bon_sens_total"] else " (il ne voit pas les fraudes parmi les paiements acceptés et "
                   "conseillerait donc ce retour)")
    biais = "sous-estime" if brut < reel else "surestime"
    return (f"Sans aucune alerte traitée (le cas normal pour des paiements de moins de 24 h), la simulation M5-09 "
            f"annonce le bon sens de l'écart de coût pour {aucune[M509]['bons_totaux']} réglages sur {n}, le score "
            f"brut pour {aucune[BRUT]['bons_totaux']}, le calcul provisoire pour {aucune[PROVISOIRE]['bons_totaux']}. "
            f"Exemple : revenir à « {ancien} » coûterait en réalité {_k(m['reel'])} $ sur la période ; M5-09 "
            f"l'estime à {_k(m['simule'])} $, le calcul provisoire à {_k(prov['simule'])} ${erreur_prov}. "
            f"Le score brut {biais} le nombre de fraudes ({brut:,.0f} pour {reel:,} réelles) ; la calibration "
            f"en attend {attendu:,.0f}. Plus les alertes sont traitées, plus toutes les méthodes se rapprochent "
            "de la réalité.")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Contrôle de la simulation des seuils sur la période rejouée (M5-09).")
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / "simulation.md")
    p.add_argument("--publier", action="store_true",
                   help="enregistre aussi la calibration avec le modèle champion (sinon : nuit suivante, ml.seuils)")
    args = p.parse_args(argv)
    if args.tracking_uri is None:
        from ml.train import TRACKING_LOCAL
        args.tracking_uri = TRACKING_LOCAL

    import pandas as pd

    from ml.donnees import SORTIE, charger
    from ml.features import calculer_features
    from ml.modele import ModeleFraudGuard, matrice
    from ml.seuils import SEUILS_API

    modele = ModeleFraudGuard.charger(tracking_uri=args.tracking_uri)
    rec = modele.seuils_recommandes or {}
    avant = (float(rec.get("seuil_3ds", SEUILS_API[0])), float(rec.get("seuil_refus", SEUILS_API[1])))
    print(f"Modèle {modele.version}, réglage actuel {avant} : scores de la base préparée ...", flush=True)
    df = charger(SORTIE)
    score = modele.booster.predict(matrice(calculer_features(df)))
    periode = df["periode"].astype(str).to_numpy()
    y = df["is_fraud"].to_numpy().astype(int)
    montants = df["amount"].to_numpy()
    va, re = periode == "validation", periode == "rejeu"
    calibration = Calibration.apprendre(score[va], y[va])

    t = pd.to_datetime(df["event_time"])[re]
    dates = t.dt.strftime("%Y-%m-%d").to_numpy()
    s_re, y_re, m_re = score[re], y[re], montants[re]
    jours = [(j, s_re[dates == j], y_re[dates == j], m_re[dates == j]) for j in sorted(set(dates))]
    mois = t.dt.to_period("M").astype(str).to_numpy()
    calib_rejeu = [{"mois": mo, "paiements": int((mois == mo).sum()), "fraudes": int(y_re[mois == mo].sum()),
                    "calibre": float(calibration.probabilite(s_re[mois == mo]).sum()),
                    "brut": float(s_re[mois == mo].sum())} for mo in sorted(set(mois))]

    res = {"version": modele.version, "avant": avant, "calibration": calibration.to_dict(),
           "calibration_rejeu": calib_rejeu, "controle": controler(jours, avant, calibration)}
    res["conclusion"] = conclusion(res)
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(rapport(res), encoding="utf-8")
    detail = {k: v for k, v in res.items() if k != "controle"} | {
        "controle": {k: v for k, v in res["controle"].items() if k != "detail"}}
    args.sortie.with_suffix(".json").write_text(json.dumps(detail, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.publier:
        publier_calibration(modele.version, calibration, args.tracking_uri)
        print(f"MLflow : calibration écrite sur {modele.version}")
    print(rapport(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
