# Spark Streaming : Kafka → S3 Bronze (M3-03)

`bronze.py` écoute en continu les topics Kafka et les archive dans le Data Lake, en Parquet :

| Topic | Dossier S3 | Colonnes |
|---|---|---|
| `transactions` | `bronze/transactions/` | les 12 champs du contrat Avro + infos Kafka |
| `decisions` | `bronze/decisions/` | `transaction_id`, `card_id`, `tenant_id`, `event_time`, `decision`, `score`, `model_version`, `valeur_json` (le message complet) + infos Kafka |

Infos Kafka ajoutées à chaque ligne : `kafka_partition`, `kafka_offset`, `kafka_timestamp`, `ingere_le`.
Chaque dossier est découpé par jour du paiement : `event_date=2019-01-01/`, `event_date=2019-01-02/`…

- **Deuxième lecteur indépendant** : Spark lit Kafka à son rythme, sans jamais ralentir l'API.
- **Reprise sans doublon** : le point de reprise est dans `s3://<bucket>/_checkpoints/bronze/<topic>/`.
  Après un arrêt, Spark repart exactement où il s'était arrêté.
- **Rien n'est perdu** : un message `transactions` illisible est gardé, avec ses champs vides et
  son contenu d'origine dans `valeur_brute`.
- Toujours aucune identité : Bronze ne contient que ce que Kafka contient (`card_id` caché).

## Lancer (depuis la racine du dépôt)

```bash
docker compose -f deploy/compose/docker-compose.yml --profile datalake up -d
docker logs -f fg-spark-bronze        # doit afficher « Archivage de « transactions » … »
```

Au premier démarrage, Spark télécharge ses connecteurs (Kafka, Avro, S3) : compter quelques minutes.
Ensuite, remplir Kafka avec le simulateur d'Elyas :

```bash
python -m ingestion.simulator data/fraudTrain.csv --rate 50 --limit 2000
```

Après 30 secondes, les fichiers Parquet apparaissent dans `s3://fraudguard/bronze/transactions/`.

## Vérifier

```python
from batch.s3 import client, config

cfg = config()
s3 = client(cfg)
for objet in s3.list_objects_v2(Bucket=cfg["bucket"], Prefix="bronze/transactions/").get("Contents", []):
    print(objet["Key"])
```

## Options

| Option | Rôle | Défaut |
|---|---|---|
| `--topics` | topics à archiver, séparés par des virgules | `transactions,decisions` |
| `--intervalle` | fréquence d'écriture dans S3 | `30 seconds` |
| `--max-par-lot` | messages Kafka maximum par écriture | 50 000 |
| `--une-fois` | archive ce qui est déjà dans Kafka puis s'arrête | non |

Le topic `decisions` est rempli par le consommateur de l'API (M2-04). Tant qu'il n'existe pas,
Spark attend sans erreur.

## Tests

`tests/test_streaming_bronze.py` imite Kafka avec un flux de fichiers et de vrais messages Avro
(avec l'en-tête du Schema Registry) : colonnes, découpage par jour, message illisible, reprise sans
doublon, topic `decisions`. Les tests Spark sont ignorés si PySpark n'est pas installé (cas de la CI) :
`pip install -r streaming/requirements.txt fastavro` pour les lancer.
