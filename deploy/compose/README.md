# Environnement local — Kafka, Schema Registry, PostgreSQL, S3 (M1 + M3)

## Prérequis
- **Docker Desktop** installé et lancé.

## Démarrer (depuis la racine du dépôt)
```bash
cp .env.example .env            # puis change les mots de passe dans .env
docker compose -f deploy/compose/docker-compose.yml up -d
```

## Vérifier que tout tourne
```bash
docker compose -f deploy/compose/docker-compose.yml ps          # 4 services "running" / "healthy"
curl http://localhost:8081/subjects                              # Schema Registry répond : []
docker exec -it fg-postgres psql -U fraudguard -d fraudguard -c "\dt"   # 5 tables listées
```

## Adresses
| Service | Adresse |
|---|---|
| Kafka | `localhost:9092` |
| Schema Registry | `http://localhost:8081` |
| PostgreSQL | `localhost:5432` |
| S3 du Data Lake (SeaweedFS) | `http://localhost:8333` |
| Alertes (MongoDB) | `mongodb://localhost:27017` |
| État des cartes (Redis) | `redis://:REDIS_PASSWORD@localhost:6379/0` |
| Registre des modèles (MLflow) | http://localhost:5000 |

## Arrêter
```bash
docker compose -f deploy/compose/docker-compose.yml down        # garde les données
docker compose -f deploy/compose/docker-compose.yml down -v     # efface aussi la base et le S3 (repart de zéro)
```

> Si tu modifies `oltp/schema.sql`, lance `down -v` puis `up` : le schéma n'est exécuté qu'au **premier** démarrage.

> Le S3 local est **SeaweedFS** et non MinIO : depuis septembre 2026, MinIO ne publie plus d'images Docker gratuites.
> Les clés S3 sont celles du `.env` (`S3_ACCESS_KEY`, `S3_SECRET_KEY`). Dépôt de Sparkov dans `raw/` : voir `batch/README.md`.

## Data Lake : Spark Streaming (M3)

`docker compose -f deploy/compose/docker-compose.yml --profile datalake up -d` démarre aussi
`fg-spark-bronze`, qui archive Kafka dans `s3://fraudguard/bronze/`. Voir `streaming/README.md`.
