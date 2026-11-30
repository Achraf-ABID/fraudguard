# Environnement local — Kafka, Schema Registry, PostgreSQL (M1)

## Prérequis
- **Docker Desktop** installé et lancé.

## Démarrer (depuis la racine du dépôt)
```bash
cp .env.example .env            # puis change les mots de passe dans .env
docker compose -f deploy/compose/docker-compose.yml up -d
```

## Vérifier que tout tourne
```bash
docker compose -f deploy/compose/docker-compose.yml ps          # 3 services "running" / "healthy"
curl http://localhost:8081/subjects                              # Schema Registry répond : []
docker exec -it fg-postgres psql -U fraudguard -d fraudguard -c "\dt"   # 5 tables listées
```

## Adresses
| Service | Adresse |
|---|---|
| Kafka | `localhost:9092` |
| Schema Registry | `http://localhost:8081` |
| PostgreSQL | `localhost:5432` |

## Arrêter
```bash
docker compose -f deploy/compose/docker-compose.yml down        # garde les données
docker compose -f deploy/compose/docker-compose.yml down -v     # efface aussi la base (repart de zéro)
```

> Si tu modifies `oltp/schema.sql`, lance `down -v` puis `up` : le schéma n'est exécuté qu'au **premier** démarrage.
