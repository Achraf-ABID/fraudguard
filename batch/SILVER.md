# Couche Silver : nettoyage (M3-04)

`batch/silver.py` lit Bronze et écrit deux choses dans le Data Lake :

| Dossier S3 | Contenu |
|---|---|
| `silver/transactions/`, `silver/decisions/` | les lignes valides, **sans doublon**, découpées par jour (`event_date=…`) |
| `silver/_rejets/<table>/` | les lignes écartées, avec la colonne `motif_rejet` (rien n'est perdu) |

## Les doublons

Kafka garantit « au moins une fois » : un paiement peut arriver deux fois dans Bronze
(simulateur relancé, reprise après panne). Silver garde **un seul** exemplaire par
`(tenant_id, transaction_id)` : le premier arrivé dans Kafka.

## Les règles de rejet

La première règle qui s'applique donne le motif.

| Motif | `transactions` | `decisions` |
|---|---|---|
| `message_illisible` | message Avro non décodé (`valeur_brute` remplie) ou sans `transaction_id` | sans `transaction_id` |
| `champ_manquant` | un champ du contrat vide | carte, banque, date ou décision vide |
| `banque_invalide` | `tenant_id` pas au format `banque-demo` (minuscules et tirets) | idem |
| `montant_invalide` | montant négatif ou non numérique | — |
| `coordonnees_invalides` | latitude hors [-90, 90] ou longitude hors [-180, 180] | — |
| `distance_invalide` | distance négative ou non numérique | — |
| `city_pop_invalide` | population négative | — |
| `decision_invalide` | — | autre chose que `accepter`, `3ds`, `refuser` |
| `score_invalide` | — | score absent ou hors [0, 1] |

## Lancer (depuis la racine du dépôt)

Avec Docker, en réutilisant l'image Spark du streaming (M3-03) :

```bash
docker compose -f deploy/compose/docker-compose.yml --profile datalake run --rm spark-bronze \
  --conf spark.jars.ivy=/tmp/.ivy2 --packages org.apache.hadoop:hadoop-aws:3.3.4 batch/silver.py
```

Compte rendu affiché, par exemple :

```
transactions : 36 lues, 30 gardées, 5 doublons retirés, rejets : message_illisible : 1
decisions : pas encore de données dans Bronze, rien à faire
```

Options : `--tables transactions` (une seule table), `--jour 2019-01-02` (un seul jour :
seul ce jour est remplacé dans Silver, les autres ne bougent pas). Relancer le traitement
ne crée jamais de doublon. Le DAG Airflow quotidien (M3-07) lancera ce script chaque nuit.

## Tests

`tests/test_batch_silver.py` : doublons (le premier arrivé est gardé), chaque règle de rejet,
relance sans doublon, traitement d'un seul jour sans effacer les autres, table `decisions`.
Les tests Spark sont ignorés si PySpark n'est pas installé (cas de la CI).
