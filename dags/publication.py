"""Dernière étape de la nuit (M3-07) : vérifie ce que l'API sert après le traitement.

- modèle : la version « champion » du registre MLflow `fraudguard` (ml.train ne la remplace que si le
  nouveau modèle fait au moins aussi bien) ;
- seuils de décision : ceux recommandés par ml.seuils (M5-05), écrits en étiquettes de la version
  « champion », et ceux que l'API applique par défaut avec ce modèle (api/decision.py, #47) ;
- profils : taux de fraude de la nuit et fiches de cartes présents dans Redis, pour chaque banque.

Code de sortie 1 s'il manque le modèle ou les taux : l'échec est alors visible dans Airflow.

Usage :
    python -m dags.publication                      # banques : FG_BANQUES (défaut : banque-demo)
    python -m dags.publication --rapport publication.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def modele_champion(client) -> dict | None:
    """Version « champion » du registre MLflow, ou None s'il n'y en a pas."""
    from ml.modele import ALIAS_PRODUCTION, NOM_MODELE

    try:
        v = client.get_model_version_by_alias(NOM_MODELE, ALIAS_PRODUCTION)
    except Exception:  # noqa: BLE001 (MLflow lève des erreurs variées si le modèle ou l'alias n'existe pas)
        return None
    etiquettes = getattr(v, "tags", None) or {}
    recommandes = {k: float(etiquettes[k]) for k in ("seuil_3ds", "seuil_refus") if k in etiquettes}
    return {"nom": NOM_MODELE, "alias": ALIAS_PRODUCTION, "version": str(v.version), "run_id": v.run_id,
            "seuils_recommandes": recommandes or None}


def profils(r, banque: str, limite: int = 100_000) -> dict:
    """Taux et fiches de cartes présents dans Redis pour une banque (docs/redis_keys.md)."""
    from api.redis_etat import cle_taux

    fiches = 0
    for cle in r.scan_iter(match=f"{banque}:carte:*", count=1000):
        cle = cle.decode() if isinstance(cle, bytes) else cle
        if not cle.endswith(":tx"):
            fiches += 1
            if fiches >= limite:
                break
    return {"banque": banque, "taux_commercants": int(r.hlen(cle_taux(banque, "commercant"))),
            "taux_categories": int(r.hlen(cle_taux(banque, "categorie"))), "fiches_cartes": fiches}


def verifier(client, r, banques: list[str]) -> tuple[dict, list[str]]:
    from types import SimpleNamespace

    from api.decision import seuils_par_defaut

    modele = modele_champion(client)
    # Mêmes règles que l'API (#47) : SEUIL_3DS / SEUIL_REFUS, sinon les seuils publiés avec le modèle, sinon 0,50 / 0,85
    publie = SimpleNamespace(seuils_recommandes=(modele or {}).get("seuils_recommandes"))
    resultat = {"modele": modele, "seuils": seuils_par_defaut(publie if modele else None),
                "profils": [profils(r, b) for b in banques]}
    problemes = []
    if resultat["modele"] is None:
        problemes.append("aucun modèle « champion » dans MLflow : l'API utilisera les règles de secours")
    for p in resultat["profils"]:
        if not p["taux_commercants"]:
            problemes.append(f"{p['banque']} : aucun taux de fraude dans Redis (étape profils)")
    return resultat, problemes


def main(argv=None) -> int:
    from ingestion.simulator import charger_env

    p = argparse.ArgumentParser(description="Vérifie ce que l'API sert après le traitement de nuit (M3-07)")
    p.add_argument("--banques", default=None, help="banques séparées par des virgules (défaut : FG_BANQUES)")
    p.add_argument("--rapport", type=Path, help="fichier JSON où écrire le résultat")
    args = p.parse_args(argv)
    charger_env()
    banques = [b.strip() for b in (args.banques or os.getenv("FG_BANQUES", "banque-demo")).split(",") if b.strip()]

    from mlflow.tracking import MlflowClient

    from api.redis_etat import EtatCartesRedis
    from ml.train import TRACKING_LOCAL

    client = MlflowClient(tracking_uri=os.getenv("MLFLOW_TRACKING_URI", TRACKING_LOCAL))
    resultat, problemes = verifier(client, EtatCartesRedis.depuis_url().r, banques)

    m = resultat["modele"]
    print(f"Modèle servi : {m['nom']}@{m['alias']} version {m['version']}" if m else "Modèle servi : aucun")
    s = resultat["seuils"]
    print(f"Seuils par défaut de l'API : 3-D Secure à partir de {s['seuil_3ds']}, refus à partir de {s['seuil_refus']}"
          " (une banque peut les changer avec PUT /config/thresholds)")
    rec = (m or {}).get("seuils_recommandes")
    if rec:
        print(f"Seuils recommandés par le coût (M5-05) : 3-D Secure {rec.get('seuil_3ds')}, refus {rec.get('seuil_refus')}"
              + ("" if rec == {k: s[k] for k in rec} else "  (SEUIL_3DS / SEUIL_REFUS les remplacent dans l'API)"))
    for pr in resultat["profils"]:
        print(f"Redis {pr['banque']} : {pr['taux_commercants']} taux commerçants, {pr['taux_categories']} "
              f"taux catégories, {pr['fiches_cartes']} fiches de cartes")
    for x in problemes:
        print(f"PROBLÈME : {x}", file=sys.stderr)
    if args.rapport:
        resultat["problemes"] = problemes
        args.rapport.write_text(json.dumps(resultat, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Publication : OK" if not problemes else "Publication : INCOMPLÈTE")
    return 0 if not problemes else 1


if __name__ == "__main__":
    sys.exit(main())
