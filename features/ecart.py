"""Écart entre l'entraînement et la production, mesuré avec Feast (M3-06).

Pour un échantillon de paiements, on compare :

1. hors ligne : les features que Feast reconstitue « à la date du paiement » (jointure point-in-time)
   avec celles de l'entraînement (gold/features_transactions) ;
2. en ligne : ce que Feast sert en production pour une carte (dernière valeur connue) avec la
   dernière ligne de la carte dans Gold.

Les features de carte (8 à 20) doivent être identiques : écart < 0,1 % (critère H8, docs/hypotheses.md).
Les taux 21 et 22 diffèrent un peu, et c'est attendu : l'entraînement prend le taux exact à
« paiement - 30 jours », la production celui de la dernière nuit. L'écart est mesuré et affiché.

Usage (après python -m features.preparer) :
    python -m features.ecart                    # 5 000 paiements tirés au hasard
    python -m features.ecart --n 20000 --rapport ecart.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ml.features import LISSAGE_P0

DOSSIER = Path(__file__).resolve().parent
SEUIL_H8 = 0.001  # 0,1 % de valeurs différentes au plus
TAUX = ("taux_fraude_commercant", "taux_fraude_categorie")


def magasin(dossier: Path = DOSSIER):
    """Le dépôt Feast, avec les définitions de features/definitions.py enregistrées."""
    from feast import FeatureStore

    from features import definitions as d

    store = FeatureStore(repo_path=str(dossier))
    store.apply([d.banque, d.carte, d.marchand, d.categorie, d.profil_carte, d.taux_marchand, d.taux_categorie])
    return store


def references_feast(store) -> list[str]:
    from features.definitions import FEATURES_CARTE

    return ([f"profil_carte:{f}" for f in FEATURES_CARTE] + ["taux_marchand:taux_fraude_commercant",
                                                             "taux_categorie:taux_fraude_categorie"])


def part_differente(a: pd.Series, b: pd.Series) -> float:
    a, b = a.to_numpy(float), b.to_numpy(float)
    meme = (np.isnan(a) & np.isnan(b)) | np.isclose(a, b, rtol=1e-6, atol=1e-9)
    return float(np.mean(~meme)) if len(a) else 0.0


def hors_ligne(store, reference: pd.DataFrame) -> pd.DataFrame:
    """Feast reconstitue les features à l'heure de chaque paiement ; on compare à l'entraînement."""
    from features.definitions import FEATURES_CARTE

    entites = reference[["tenant_id", "card_id", "merchant", "category", "transaction_id", "event_time"]].rename(
        columns={"event_time": "event_timestamp"})
    servi = store.get_historical_features(entity_df=entites, features=references_feast(store)).to_df()
    servi = servi.set_index("transaction_id").loc[reference["transaction_id"]]
    attendu = reference.set_index("transaction_id")
    lignes = []
    for f in (*FEATURES_CARTE, *TAUX):
        s = servi[f].astype(float)
        if f in TAUX:
            s = s.fillna(LISSAGE_P0)  # commerçant sans taux : valeur par défaut, comme l'API
        lignes.append({"feature": f, "groupe": "taux (nuit)" if f in TAUX else "carte",
                       "part_differente": part_differente(attendu[f].astype(float), s),
                       "ecart_moyen": float(np.nanmean(np.abs(attendu[f].to_numpy(float) - s.to_numpy(float))))})
    return pd.DataFrame(lignes).set_index("feature")


def en_ligne(store, profil: pd.DataFrame, n_cartes: int = 50, graine: int = 0) -> float:
    """Feast en ligne (après materialize) = dernière valeur de la carte dans Gold. Renvoie la part différente."""
    from features.definitions import FEATURES_CARTE

    store.materialize(profil["event_time"].min().to_pydatetime(),
                      (profil["event_time"].max() + pd.Timedelta(seconds=1)).to_pydatetime(),
                      feature_views=["profil_carte"])
    dernieres = profil.sort_values("event_time", kind="stable").groupby(["tenant_id", "card_id"]).tail(1)
    dernieres = dernieres.sample(min(n_cartes, len(dernieres)), random_state=graine)
    servi = store.get_online_features(
        features=[f"profil_carte:{f}" for f in FEATURES_CARTE],
        entity_rows=dernieres[["tenant_id", "card_id"]].to_dict(orient="records"),
    ).to_df()
    parts = [part_differente(dernieres[f].reset_index(drop=True).astype(float), servi[f].astype(float))
             for f in FEATURES_CARTE]
    return float(max(parts))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Écart entraînement / production mesuré avec Feast (M3-06)")
    p.add_argument("--n", type=int, default=5000, help="paiements tirés au hasard (défaut : 5 000)")
    p.add_argument("--rapport", type=Path, help="fichier JSON où écrire le résultat")
    p.add_argument("--dossier", type=Path, default=DOSSIER, help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    donnees = args.dossier / "data"
    if not (donnees / "reference.parquet").exists():
        print("features/data/ vide : lance d'abord « python -m features.preparer ».", file=sys.stderr)
        return 1
    reference = pd.read_parquet(donnees / "reference.parquet")
    reference = reference.sample(min(args.n, len(reference)), random_state=0).reset_index(drop=True)
    profil = pd.read_parquet(donnees / "profil_carte.parquet")

    store = magasin(args.dossier)
    t = hors_ligne(store, reference)
    ecart_en_ligne = en_ligne(store, profil)
    carte = t[t["groupe"] == "carte"]
    pire = float(carte["part_differente"].max())
    print(f"Hors ligne, sur {len(reference)} paiements (part de valeurs différentes de l'entraînement) :")
    print(t.assign(part_differente=lambda x: (100 * x["part_differente"]).round(3).astype(str) + " %")
           .to_string())
    print(f"\nFeatures de carte : écart max {100 * pire:.3f} % (seuil H8 : {100 * SEUIL_H8:.1f} %)")
    print(f"En ligne (Feast après materialize = dernière valeur dans Gold) : écart max {100 * ecart_en_ligne:.3f} %")
    for f in TAUX:
        print(f"{f} : {100 * t.loc[f, 'part_differente']:.2f} % de valeurs différentes, écart moyen "
              f"{t.loc[f, 'ecart_moyen']:.5f} (taux de la nuit au lieu du taux exact : attendu)")
    ok = pire < SEUIL_H8 and ecart_en_ligne < SEUIL_H8
    if args.rapport:
        args.rapport.write_text(json.dumps({
            "paiements": len(reference), "ok": ok, "ecart_max_carte": pire, "ecart_en_ligne": ecart_en_ligne,
            "detail": t.reset_index().to_dict(orient="records")}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Écart entraînement / production : OK" if ok else "Écart entraînement / production : TROP GRAND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
