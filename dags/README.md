# Traitement de nuit : DAG Airflow quotidien (M3-07)

Chaque nuit à **2 h (heure de Paris)**, le DAG `fraudguard_quotidien` enchaîne tout le travail du Data Lake, puis
réentraîne et publie le modèle. Il tourne seul : personne n'a besoin de lancer les scripts.

```
silver -> qualite -> gold -> entrepot      (Superset, M3-10)
                         -> graphe        (Neo4j, M3-09)
                         -> profils       (taux de fraude + fiches de cartes dans Redis) -----------> publication
                         -> feast         (écart entraînement / production, M3-06) -> entrainement + seuils -> publication
                                                                                            -> derive (M5-08)
```

| Étape | Commande | S'arrête si… |
|---|---|---|
| `silver` | Spark : `batch/silver.py` | Bronze illisible |
| `qualite` | `python -m quality.controles` | un contrôle Great Expectations échoue |
| `gold` | `python -m batch.gold --date-calcul <nuit>` | — |
| `entrepot` | `python -m batch.entrepot` | PostgreSQL injoignable |
| `graphe` | `python -m batch.graphe` | Neo4j injoignable |
| `profils` | taux de la nuit dans Redis (`batch.gold … --redis`) + fiches de cartes (`api.amorcer_redis --cartes`) | Redis injoignable |
| `feast` | `python -m features.preparer` puis `features.ecart` | écart > 0,1 % sur les features de carte |
| `entrainement` | `python -m ml.donnees --source s3`, `ml.train`, puis `ml.seuils` (seuils choisis par le coût, M5-05) | — |
| `derive` | `python -m ml.derive --date-calcul <nuit> --source gold --echec-si-alerte` (M5-08) | la PR-AUC des 30 derniers jours étiquetés baisse de plus de 5 points (alerte) |
| `publication` | `python -m dags.publication` | pas de modèle « champion » ou pas de taux dans Redis |

**Sécurité des données** : une étape en échec arrête tout ce qui en dépend. Un modèle n'est donc **jamais réentraîné
ni publié** sur des données qui n'ont pas passé les contrôles qualité ou l'écart Feast. Les autres branches
continuent (une panne de Neo4j n'empêche pas l'entrepôt de Superset d'être à jour).

**Ce que le DAG « pousse » chaque nuit** (condition de fin de M3-07) :

- **modèle** : `ml.train` inscrit le nouveau modèle dans MLflow ; il ne devient `champion` (celui que charge l'API)
  que s'il fait au moins aussi bien que l'actuel. `publication` vérifie et affiche la version servie ;
- **profils** : taux de fraude de la nuit et fiches de cartes dans Redis (`docs/redis_keys.md`) ;
- **seuils** : après chaque entraînement, `ml.seuils` (M5-05) recalcule les seuils qui minimisent le coût et les
  écrit en étiquettes de la version « champion » dans MLflow. L'API les applique d'elle-même avec ce modèle
  (PR n°47), sauf si `SEUIL_3DS` / `SEUIL_REFUS` sont définis ou si la banque a réglé les siens
  (`PUT /config/thresholds`). `publication` affiche les seuils recommandés et ceux que l'API applique par défaut.

**Suivi de dérive (M5-08)** : après l'entraînement, `derive` compare avec Evidently les 7 derniers jours de Gold à
l'entraînement du modèle servi (22 features et score), puis mesure la PR-AUC des paiements dont la vérité est connue
(30 à 60 jours avant la nuit). Rapport HTML dans `data/ml/derive/`, et chaque nuit dans MLflow (expérience
`fraudguard-derive` : statut, part de features qui dérivent, PR-AUC). Une dérive des données seule est notée
`a_surveiller` ; seule une **baisse de performance** met la tâche en échec (rouge dans Airflow). Rien n'en dépend :
le modèle est publié quand même, l'échec sert d'alerte.

Réglages : retries 1 (après 5 min), 2 h maximum par étape, deux nuits ne tournent jamais en même temps, pas de
rattrapage des nuits passées au premier démarrage.

## Lancer sans Airflow (démo, test)

Les étapes sont dans `dags/etapes.py`, utilisables à la main :

```bash
python -m dags.etapes --simuler --date-calcul 2020-07-01         # affiche les commandes sans rien lancer
python -m dags.etapes --date-calcul 2020-07-01                    # toute la nuit
python -m dags.etapes --date-calcul 2020-07-01 --seulement gold,entrepot
```

Pour un rejeu de Sparkov, `--date-calcul` = le lendemain du dernier jour rejoué (voir `batch/GOLD.md`).
Le résumé final donne l'état de chaque étape : `ok`, `echec` ou `sautee`.

## Lancer avec Airflow (depuis la racine du dépôt)

Airflow demande **Python 3.11** et s'installe avec le fichier de contraintes officiel :

```bash
pip install -r dags/requirements.txt \
  --constraint https://raw.githubusercontent.com/apache/airflow/constraints-2.10.5/constraints-3.11.txt
pip install -r api/requirements.txt -r ml/requirements.txt -r batch/requirements.txt \
            -r quality/requirements.txt -r features/requirements.txt

export AIRFLOW_HOME=~/airflow
export AIRFLOW__CORE__DAGS_FOLDER=$(pwd)/dags
export AIRFLOW__CORE__LOAD_EXAMPLES=False
airflow standalone            # interface sur http://localhost:8080 (identifiants affichés au démarrage)
```

Dans l'interface : activer `fraudguard_quotidien`. Pour un lancement à la main, **Trigger DAG w/ config** :
`{"date_calcul": "2020-07-01", "jour": ""}`. `jour` vide = toutes les données (sans doublon, chaque étape remplace
les jours qu'elle réécrit).

Variables utiles : `FG_PYTHON` (le Python qui a les bibliothèques du projet, défaut `python`), `FG_SPARK_SUBMIT`
(commande Spark de l'étape `silver`, défaut : l'image Spark du docker compose), `FG_BANQUES` (banques vérifiées par
`publication`, défaut `banque-demo`). Les services (`deploy/compose`, Neo4j, MLflow) doivent tourner.

À savoir : l'API charge le modèle `champion` à son démarrage. Après une nuit où le champion change, il faut
redémarrer l'API et son consommateur Kafka (ou leur ajouter un rechargement, à voir avec M2).

## Tests

`tests/test_dags.py` : étapes et dépendances, commandes (et protection contre l'injection), modules appelés
existants, arrêt de ce qui dépend d'une étape en échec, publication (avec et sans modèle). Avec Airflow installé :
structure du DAG et commandes rendues pour une nuit donnée. Vérifié en local avec Airflow 2.10.5 : `dag.test()`
enchaîne les 10 étapes ; une étape `feast` en échec passe `entrainement` et `publication` en `upstream_failed`.
