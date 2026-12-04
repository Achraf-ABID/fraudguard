"""Vérifie la page Importer (POST /upload, M5-07) sur un vrai fichier Sparkov.

Un fichier importé arrive sans l'historique des cartes : chaque carte part de zéro au début du fichier,
alors que dans le flux réel le modèle connaît ses 30 derniers jours. On mesure l'effet de ce démarrage à froid
en comparant, sur les mêmes paiements et avec les mêmes seuils :

    hors ligne    scores du modèle avec tout l'historique (ml.features.calculer_features), la référence
    import        api.import_csv.importer(), le code de POST /upload, avec les taux du batch Gold
    import brut   le même, sans les taux (Redis vide ou indisponible : le modèle prend son a priori)

Les taux du batch Gold sont recalculés comme le ferait M3 la veille du fichier : étiquettes vieilles
d'au moins 30 jours, lissées comme à l'entraînement (ml.features.taux_lisse).

Usage :
    python -m ml.verifier_import                 # 100 000 premières lignes de fraudTest.csv (le maximum de /upload)
    python -m ml.verifier_import --lignes 20000  # plus rapide
    -> ml/resultats/import.md et import.json
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ml.metrics import metriques_decisions

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
DELAI_ETIQUETTES = pd.Timedelta(days=30)  # docs/features.md § 2 : une étiquette n'est connue qu'après 30 jours
TENANT = "banque-demo"


def extrait_csv(chemin: Path, lignes: int) -> bytes:
    """Les `lignes` premières lignes du fichier (en-tête compris), telles quelles."""
    morceaux = []
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        for i, texte in enumerate(f):
            if i > lignes:
                break
            morceaux.append(texte)
    return "".join(morceaux).encode("utf-8")


def taux_batch(df: pd.DataFrame, debut: pd.Timestamp) -> dict:
    """Tables de taux que le batch Gold aurait exportées dans Redis la veille de `debut`."""
    from ml.features import taux_lisse

    connues = df[df["event_time"] < debut - DELAI_ETIQUETTES]
    sortie = {}
    for type_, col in (("commercant", "merchant"), ("categorie", "category")):
        g = connues.groupby(col, observed=True)["is_fraud"].agg(["sum", "count"])
        sortie[type_] = dict(zip(g.index.astype(str), taux_lisse(g["sum"], g["count"]).round(6).tolist(),
                                 strict=True))
    return sortie


def decisions_depuis_scores(score: np.ndarray, seuils: dict) -> np.ndarray:
    return np.where(score < seuils["seuil_3ds"], "accepter",
                    np.where(score < seuils["seuil_refus"], "3ds", "refuser"))


def comparer(ids, y, montants, decisions_ref, decisions_imp, jours, fenetre_jours: int = 30) -> dict:
    """Métriques par variante, sur tout le fichier puis avant / après `fenetre_jours` jours d'historique."""
    sortie = {}
    for nom, masque in (("tout le fichier", np.ones(len(ids), bool)),
                        (f"{fenetre_jours} premiers jours", jours < fenetre_jours),
                        (f"après {fenetre_jours} jours", jours >= fenetre_jours)):
        if not masque.any():
            continue
        sortie[nom] = {
            "lignes": int(masque.sum()), "fraudes": int(y[masque].sum()),
            **{v: metriques_decisions(y[masque], d[masque], montants[masque]) for v, d in
               (("hors ligne", decisions_ref), *decisions_imp.items())},
            "accord": {v: round(float((d[masque] == decisions_ref[masque]).mean()), 4)
                       for v, d in decisions_imp.items()},
        }
    return sortie


def _ligne(nom: str, m: dict) -> str:
    pd_ = m["par_decision"]
    return (f"| {nom} | {m['precision']:.1%} | {m['rappel']:.1%} | {m['part_montant_intercepte']:.1%} "
            f"| {m['taux_alertes']:.2%} | {pd_['3ds']['legitimes']:,} | {pd_['refuser']['legitimes']:,} "
            f"| {pd_['accepter']['fraudes']:,} | {m['cout_trois_zones']:,.0f} |")


def rapport(res: dict) -> str:
    s = res["seuils"]
    lignes = [
        f"# Page Importer : POST /upload sur un vrai fichier (M5-07) — modèle {res['version']}",
        "",
        (f"Fichier : les {res['lignes']:,} premières lignes de `fraudTest.csv` (du {res['debut']} au {res['fin']}), "
         f"{res['fraudes']:,} fraudes. Seuils : 3-D Secure dès {s['seuil_3ds']}, refus dès {s['seuil_refus']} (M5-05)."),
        "",
        "- **hors ligne** : le modèle connaît tout l'historique des cartes (comme le flux réel) ; c'est la référence.",
        ("- **import** : le code de `POST /upload` ; les cartes n'ont pas d'historique avant le fichier, "
         "les taux des commerçants et catégories viennent du batch Gold."),
        "- **import sans taux** : idem quand Redis n'a pas les taux (le modèle prend son a priori).",
        "",
        f"Durée de l'import : {res['duree_s']:.0f} s, soit {res['lignes_par_s']:,.0f} paiements/s.",
        "",
    ]
    for periode, r in res["comparaison"].items():
        lignes += [
            f"## {periode.capitalize()} ({r['lignes']:,} paiements, {r['fraudes']:,} fraudes)",
            "",
            ("| Variante | Précision | Rappel | Part du montant fraudé arrêtée | Taux d'alertes "
             "| Légitimes en 3DS | Légitimes refusés | Fraudes acceptées | Coût (3 zones) |"),
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            *(_ligne(v, r[v]) for v in ("hors ligne", *r["accord"])),
            "",
            "Même décision que hors ligne : " + ", ".join(f"{v} {a:.1%}" for v, a in r["accord"].items()) + ".",
            "",
        ]
    lignes += ["## Conclusion", "", res["conclusion"], ""]
    return "\n".join(lignes)


def conclusion(res: dict) -> str:
    tout = res["comparaison"]["tout le fichier"]
    ref, imp = tout["hors ligne"], tout["import"]
    texte = [
        (f"Sur tout le fichier, l'import trouve {imp['rappel']:.1%} des fraudes (hors ligne : {ref['rappel']:.1%}) "
         f"avec une précision de {imp['precision']:.1%} (hors ligne : {ref['precision']:.1%}) ; "
         f"coût {imp['cout_trois_zones']:,.0f} contre {ref['cout_trois_zones']:,.0f}.")
    ]
    apres = next((v for k, v in res["comparaison"].items() if k.startswith("après")), None)
    if apres:
        texte.append(
            f"Une fois que les cartes ont 30 jours d'historique dans le fichier, l'import prend la même décision "
            f"que hors ligne pour {apres['accord']['import']:.1%} des paiements : l'écart vient du démarrage à froid "
            "des cartes au début du fichier, pas du calcul."
        )
    sans = tout["import sans taux"]
    texte.append(
        f"Sans les taux du batch Gold, le coût passe à {sans['cout_trois_zones']:,.0f} : la page Importer doit lire "
        "les taux de Redis, ce que fait maintenant `POST /upload`."
    )
    return " ".join(texte)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Compare POST /upload au calcul hors ligne sur fraudTest.csv.")
    p.add_argument("--lignes", type=int, default=100_000)
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    p.add_argument("--sortie", type=Path, default=DOSSIER_RESULTATS / "import.md")
    args = p.parse_args(argv)
    if args.tracking_uri is None:
        from ml.train import TRACKING_LOCAL
        args.tracking_uri = TRACKING_LOCAL

    from api.import_csv import importer
    from ml.donnees import DOSSIER_DATA, FICHIERS, SORTIE, charger
    from ml.features import calculer_features
    from ml.modele import ModeleFraudGuard, matrice
    from ml.seuils import SEUILS_API

    modele = ModeleFraudGuard.charger(tracking_uri=args.tracking_uri)
    rec = modele.seuils_recommandes or {}
    seuils = {"seuil_3ds": float(rec.get("seuil_3ds", SEUILS_API[0])),
              "seuil_refus": float(rec.get("seuil_refus", SEUILS_API[1]))}
    print(f"Modèle {modele.version}, seuils {seuils}")

    contenu = extrait_csv(DOSSIER_DATA / FICHIERS["test"], args.lignes)

    print("Référence hors ligne (features avec tout l'historique) ...")
    df = charger(SORTIE)
    ids_fichier = set(pd.read_csv(io.BytesIO(contenu), usecols=["trans_num"])["trans_num"])
    dans_fichier = df["transaction_id"].isin(ids_fichier).to_numpy()
    debut = df.loc[dans_fichier, "event_time"].min()
    x = matrice(calculer_features(df)[dans_fichier])
    ref = pd.DataFrame({"transaction_id": df["transaction_id"][dans_fichier].to_numpy(),
                        "event_time": df["event_time"][dans_fichier].to_numpy(),
                        "y": df["is_fraud"][dans_fichier].to_numpy().astype(bool),
                        "montant": df["amount"][dans_fichier].to_numpy(),
                        "score": modele.booster.predict(x)})

    variantes = {}
    duree = None
    for nom, taux in (("import", taux_batch(df, debut)), ("import sans taux", None)):
        print(f"{nom} : POST /upload sur {args.lignes:,} lignes ...")
        journal = []
        t0 = time.perf_counter()
        r = importer(contenu, TENANT, modele, seuils, taux=taux, journal=journal)
        if nom == "import":
            duree = time.perf_counter() - t0
            reponse = r
        variantes[nom] = pd.DataFrame(journal, columns=["transaction_id", "score", "decision"])

    ref = ref.set_index("transaction_id").loc[variantes["import"]["transaction_id"]].reset_index()
    jours = ((ref["event_time"] - ref["event_time"].min()) / pd.Timedelta(days=1)).to_numpy()
    y, montants = ref["y"].to_numpy(), ref["montant"].to_numpy()
    decisions_ref = decisions_depuis_scores(ref["score"].to_numpy(), seuils)
    decisions_imp = {}
    for nom, v in variantes.items():
        v = v.set_index("transaction_id").loc[ref["transaction_id"]]
        decisions_imp[nom] = v["decision"].to_numpy()

    # Cohérence : les métriques renvoyées par /upload sont celles recalculées sur ses propres décisions
    recalcul = metriques_decisions(y, decisions_imp["import"], montants)
    if recalcul != reponse["metriques"]:
        print("ERREUR : les métriques de /upload ne correspondent pas à ses décisions", file=sys.stderr)
        return 1

    res = {
        "version": modele.version, "seuils": seuils, "lignes": len(ref), "fraudes": int(y.sum()),
        "debut": str(ref["event_time"].min()), "fin": str(ref["event_time"].max()),
        "duree_s": round(duree, 1), "lignes_par_s": round(len(ref) / duree, 1),
        "comparaison": comparer(ref["transaction_id"].to_numpy(), y, montants, decisions_ref, decisions_imp, jours),
        "reponse_upload": reponse,
    }
    res["conclusion"] = conclusion(res)

    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(rapport(res), encoding="utf-8")
    args.sortie.with_suffix(".json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str),
                                                encoding="utf-8")
    print(rapport(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
