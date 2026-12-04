"""DAG Airflow quotidien de FraudGuard (M3-07).

Chaque nuit à 2 h (heure de Paris) : Silver -> qualité -> Gold -> entrepôt, graphe, profils Redis,
Feast -> réentraînement -> publication. Les étapes et leurs commandes sont dans dags/etapes.py
(les mêmes qu'à la main avec « python -m dags.etapes ») ; mode d'emploi : dags/README.md.

Paramètres d'un lancement manuel (Airflow > Trigger DAG w/ config) :
- date_calcul : nuit du calcul (défaut : la date du lancement) ; pour un rejeu de Sparkov, le jour rejoué ;
- jour : ne traiter que ce jour de données (défaut : tout, ce qui ne crée jamais de doublon).
"""

from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow import DAG
from airflow.models.param import Param

try:  # Airflow 3
    from airflow.providers.standard.operators.bash import BashOperator
except ImportError:  # Airflow 2
    from airflow.operators.bash import BashOperator

# Airflow ajoute le dossier dags/ au chemin de Python ; le code du projet est à la racine du dépôt
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dags.etapes import ETAPES, RACINE, commande

PYTHON = os.getenv("FG_PYTHON", "python")  # le Python qui a les bibliothèques du projet

# Dates calculées par Airflow au lancement (modèles Jinja)
DATE_CALCUL = "{{ params.date_calcul or data_interval_end.in_timezone('Europe/Paris').strftime('%Y-%m-%d') }}"
JOUR = "{{ '--jour ' ~ params.jour if params.jour else '' }}"

with DAG(
    dag_id="fraudguard_quotidien",
    description="Traitement de nuit : Silver, qualité, Gold, entrepôt, graphe, Feast, entraînement, publication",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 12, 1, tz="Europe/Paris"),
    catchup=False,        # pas de rattrapage des nuits passées au premier démarrage
    max_active_runs=1,    # deux nuits ne tournent jamais en même temps
    default_args={"retries": 1, "retry_delay": timedelta(minutes=5), "owner": "M3"},
    params={
        "date_calcul": Param("", type="string", description="AAAA-MM-JJ ; vide = date du lancement"),
        "jour": Param("", type="string", description="AAAA-MM-JJ ; vide = toutes les données"),
    },
    tags=["fraudguard", "M3"],
) as dag:
    taches = {}
    for etape in ETAPES:
        # le jour n'est passé que s'il est rempli : « --jour » est ajouté par le modèle Jinja
        cmd = commande(etape, DATE_CALCUL, jour="__JOUR__", python=PYTHON, citer=False)
        cmd = cmd.replace("--jour __JOUR__", JOUR)
        taches[etape.id] = BashOperator(
            task_id=etape.id,
            doc_md=etape.description,
            bash_command=f"cd {RACINE} && {cmd}",
            execution_timeout=timedelta(hours=2),
        )
    for etape in ETAPES:
        for avant in etape.apres:
            taches[avant] >> taches[etape.id]

