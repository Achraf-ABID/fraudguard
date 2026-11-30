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

## Tester le contrat Avro de bout en bout (PowerShell)
```powershell
# 1. Enregistrer le contrat (UTF-8 obligatoire : le contrat contient des accents)
$schema = [IO.File]::ReadAllText("$PWD\contracts\transaction.avsc")
$body = @{ schema = $schema } | ConvertTo-Json -Compress
$id = (Invoke-RestMethod -Method Post -Uri http://localhost:8081/subjects/transactions-value/versions -ContentType "application/vnd.schemaregistry.v1+json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))).id; $id

# 2. Créer le topic (6 partitions)
docker exec fg-kafka kafka-topics --bootstrap-server localhost:9092 --create --topic transactions --partitions 6 --replication-factor 1

# 3. Produire un message (l'option logical.type.converters est nécessaire à cause de event_time en timestamp-millis)
'{"transaction_id":"t1","card_id":"hmac_abc","tenant_id":"banque-demo","event_time":1764510000000,"amount":42.5,"category":"grocery_pos","merchant":"Rippin","merch_lat":36.0,"merch_long":-82.0,"distance_km":12.3,"city_pop":3495,"schema_version":1}' | docker exec -i fg-schema-registry kafka-avro-console-producer --bootstrap-server kafka:29092 --topic transactions --property schema.registry.url=http://localhost:8081 --property value.schema.id=$id --property avro.use.logical.type.converters=true

# 4. Relire le message
docker exec fg-schema-registry kafka-avro-console-consumer --bootstrap-server kafka:29092 --topic transactions --from-beginning --max-messages 1 --timeout-ms 30000 --property schema.registry.url=http://localhost:8081 2>$null
```

> Pièges PowerShell 5.1 : `Get-Content -Raw` + `ConvertTo-Json` envoie un objet au lieu du texte (erreur 400 « Cannot deserialize value of type String »), et sans `UTF8.GetBytes` les accents provoquent « Invalid UTF-8 middle byte ».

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
