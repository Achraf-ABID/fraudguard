"""Les étapes du traitement de nuit de FraudGuard (M3-07), dans l'ordre.

Une seule liste, utilisée de deux façons :
- par le DAG Airflow (dags/fraudguard_quotidien.py), qui la lance chaque nuit tout seul ;
- à la main, sans Airflow, pour la démo ou un test :  python -m dags.etapes --date-calcul 2020-07-01

    Silver -> qualité -> Gold -> entrepôt (Superset)
                              -> graphe (Neo4j)
                              -> profils et taux (Redis) ---------------------> publication
                              -> Feast (écart entraînement / production) -> entraînement + seuils -> publication
                                                                                            -> dérive (M5-08)

Une étape en échec arrête tout ce qui en dépend : un modèle n'est jamais réentraîné ni publié
sur des données qui n'ont pas passé les contrôles qualité (M3-08) ou l'écart Feast (M3-06).
Mode d'emploi : dags/README.md.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent

# Spark (Silver) : par défaut l'image Spark du docker compose de l'équipe (M3-03, M3-04)
SPARK_PAR_DEFAUT = ("docker compose -f deploy/compose/docker-compose.yml --profile datalake run --rm spark-bronze "
                    "--conf spark.jars.ivy=/tmp/.ivy2 --packages org.apache.hadoop:hadoop-aws:3.3.4")


@dataclass(frozen=True)
class Etape:
    id: str
    description: str
    commande: str           # {python}, {spark}, {jour}, {date_calcul} sont remplacés au lancement
    apres: tuple[str, ...] = ()


ETAPES: tuple[Etape, ...] = (
    Etape("silver", "Bronze -> Silver : nettoyage, sans doublon (M3-04)",
          "{spark} batch/silver.py {jour}"),
    Etape("qualite", "Contrôles Great Expectations sur Silver (M3-08) : arrêt si échec",
          "{python} -m quality.controles {jour}", ("silver",)),
    Etape("gold", "Silver -> Gold : features, taux, indicateurs (M3-05)",
          "{python} -m batch.gold --date-calcul {date_calcul} {jour}", ("qualite",)),
    Etape("entrepot", "Gold -> entrepôt PostgreSQL pour Superset (M3-10)",
          "{python} -m batch.entrepot {jour}", ("gold",)),
    Etape("graphe", "Graphe client – carte – marchand dans Neo4j (M3-09)",
          "{python} -m batch.graphe", ("gold",)),
    Etape("profils", "Taux de fraude de la nuit et fiches de cartes dans Redis (docs/redis_keys.md)",
          "{python} -m batch.gold --tables taux_fraude_commercant,taux_fraude_categorie "
          "--date-calcul {date_calcul} --redis && {python} -m api.amorcer_redis --cartes", ("gold",)),
    Etape("feast", "Feast : préparation et écart entraînement / production (M3-06) : arrêt si écart",
          "{python} -m features.preparer && {python} -m features.ecart", ("gold",)),
    Etape("entrainement", "Réentraînement du modèle (M5-03, M5-04), puis seuils choisis par le coût (M5-05)",
          "{python} -m ml.donnees --source s3 && {python} -m ml.train && {python} -m ml.seuils", ("feast",)),
    Etape("derive", "Suivi de dérive Evidently (M5-08) : données et score des 7 derniers jours, PR-AUC ; échec = alerte",
          "{python} -m ml.derive --date-calcul {date_calcul} --source gold --echec-si-alerte", ("entrainement",)),
    Etape("publication", "Vérifie et affiche ce que l'API sert : modèle champion, seuils, profils",
          "{python} -m dags.publication", ("entrainement", "profils")),
)
PAR_ID = {e.id: e for e in ETAPES}


def commande(etape: Etape, date_calcul: str, jour: str | None = None, python: str | None = None,
             spark: str | None = None, citer: bool = True) -> str:
    """La commande shell de l'étape, prête à lancer depuis la racine du dépôt.

    citer=False : valeurs laissées telles quelles (modèles Jinja du DAG Airflow, remplis au lancement).
    """
    q = shlex.quote if citer else str
    return etape.commande.format(
        python=python or os.getenv("FG_PYTHON") or shlex.quote(sys.executable),
        spark=spark or os.getenv("FG_SPARK_SUBMIT", SPARK_PAR_DEFAUT),
        jour=f"--jour {q(jour)}" if jour else "",
        date_calcul=q(date_calcul),
    ).strip()


def ordre(etapes=ETAPES) -> list[str]:
    """Ordre de lancement qui respecte les dépendances (erreur si une dépendance manque ou boucle)."""
    restantes, faites = {e.id: set(e.apres) for e in etapes}, []
    for e in etapes:
        inconnues = set(e.apres) - restantes.keys()
        if inconnues:
            raise ValueError(f"{e.id} dépend d'étapes inconnues : {sorted(inconnues)}")
    while restantes:
        pretes = [i for i, dep in restantes.items() if dep <= set(faites)]
        if not pretes:
            raise ValueError(f"dépendances en boucle : {sorted(restantes)}")
        for i in pretes:
            faites.append(i)
            del restantes[i]
    return faites


def lancer(date_calcul: str, jour: str | None = None, seulement: list[str] | None = None,
           simuler: bool = False, executer=None) -> int:
    """Lance les étapes dans l'ordre. Une étape en échec : tout ce qui en dépend est sauté.

    executer(commande) -> code de retour (par défaut : le shell, depuis la racine du dépôt).
    """
    if executer is None:
        def executer(cmd):
            return subprocess.run(cmd, shell=True, cwd=RACINE, check=False).returncode

    a_lancer = [i for i in ordre() if not seulement or i in seulement]
    etat: dict[str, str] = {}
    for i in a_lancer:
        e = PAR_ID[i]
        bloquee = [d for d in e.apres if etat.get(d) in ("echec", "sautee")]
        if bloquee:
            etat[i] = "sautee"
            print(f"-- {i} : sautée (à cause de {', '.join(bloquee)})")
            continue
        cmd = commande(e, date_calcul, jour)
        print(f"== {i} : {e.description}\n   $ {cmd}", flush=True)
        if simuler:
            etat[i] = "ok"
            continue
        debut = time.monotonic()
        code = executer(cmd)
        etat[i] = "ok" if code == 0 else "echec"
        print(f"   -> {'OK' if code == 0 else f'ÉCHEC (code {code})'} en {time.monotonic() - debut:.0f} s", flush=True)
    print("\nRésumé : " + ", ".join(f"{i} {s}" for i, s in etat.items()))
    return 0 if all(s == "ok" for s in etat.values()) else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Traitement de nuit de FraudGuard sans Airflow (M3-07)")
    p.add_argument("--date-calcul", default=time.strftime("%Y-%m-%d"),
                   help="nuit du calcul, AAAA-MM-JJ (défaut : aujourd'hui) ; pour un rejeu, le lendemain du dernier jour")
    p.add_argument("--jour", help="ne traiter que ce jour de données, AAAA-MM-JJ (défaut : tout)")
    p.add_argument("--seulement", help="étapes séparées par des virgules, ex. gold,entrepot")
    p.add_argument("--simuler", action="store_true", help="affiche les commandes sans les lancer")
    args = p.parse_args(argv)
    seulement = [s.strip() for s in args.seulement.split(",")] if args.seulement else None
    if seulement and set(seulement) - PAR_ID.keys():
        print(f"Erreur : étapes possibles : {', '.join(PAR_ID)}", file=sys.stderr)
        return 2
    return lancer(args.date_calcul, args.jour, seulement, args.simuler)


if __name__ == "__main__":
    sys.exit(main())
