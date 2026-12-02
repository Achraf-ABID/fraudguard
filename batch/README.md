# Data Lake (M3)

Le Data Lake range les données dans un stockage S3, en couches :

| Couche | Dossier S3 | Contenu | Tâche |
|---|---|---|---|
| raw | `raw/sparkov/` | Les CSV Sparkov tels quels | M3-01 |
| Bronze | `bronze/transactions/`, `bronze/decisions/` | Le flux Kafka archivé en Parquet, par jour (`streaming/`) | M3-03 |
| Silver | `silver/transactions/`, `silver/decisions/` | Les données nettoyées, sans doublon (`batch/SILVER.md`) | M3-04 |
| Gold | `gold/` | Les features et indicateurs | M3-05 |

En local, le S3 est **SeaweedFS**, lancé par `deploy/compose` (adresse `http://localhost:8333`).
Le code parle le langage S3 standard : pour un autre S3 (AWS, cluster), seul `S3_ENDPOINT` change dans `.env`.

## Déposer Sparkov dans `raw/` (M3-01)

Les données ne vont **jamais** dans Git : chaque membre de l'équipe les dépose dans son S3 local.

1. Télécharger Sparkov sur Kaggle (jeu `kartik2112/fraud-detection`), dézipper, et placer
   `fraudTrain.csv` et `fraudTest.csv` dans le dossier `data/` à la racine du dépôt.
2. Remplir les variables S3 dans `.env` (copié depuis `.env.example`).
3. Lancer les services, installer la bibliothèque, déposer, vérifier :

```bash
docker compose -f deploy/compose/docker-compose.yml up -d
pip install -r batch/requirements.txt
python -m batch.deposer_sparkov            # dépose data/fraudTrain.csv et data/fraudTest.csv
python -m batch.deposer_sparkov --verifier # relit ce qui est dans S3
```

Résultat attendu de la vérification :

```
OK fraudTest.csv : 555719 transactions, … octets
OK fraudTrain.csv : 1296675 transactions, … octets
```

Ce que fait le script :

- il refuse un fichier qui n'a pas les colonnes Sparkov (dont `is_fraud`) ;
- il crée le bucket `S3_BUCKET` s'il n'existe pas ;
- il dépose chaque CSV dans `raw/sparkov/<nom du fichier>`, avec son empreinte SHA-256 ;
- il tient à jour `raw/sparkov/_manifest.json` : taille, empreinte, nombre de transactions, date de dépôt ;
- relancé, il ne redépose pas un fichier identique.

## Lire les fichiers depuis S3 (pour l'équipe)

```python
from batch.s3 import client, config

cfg = config()
s3 = client(cfg)
s3.download_file(cfg["bucket"], "raw/sparkov/fraudTrain.csv", "fraudTrain.csv")
```

Spark (M3-03) lit le même S3 avec l'adresse `S3_ENDPOINT` et le chemin `s3a://fraudguard/raw/sparkov/`.
