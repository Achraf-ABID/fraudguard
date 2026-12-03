# Debezium : un blocage de carte arrive dans Redis en quelques secondes (M1-07)

```
PostgreSQL (table cartes)  ->  Debezium  ->  Kafka « oltp.banque.cartes »  ->  ingestion/cartes_redis.py  ->  Redis
```

Debezium lit le journal de PostgreSQL (`wal_level=logical`, déjà réglé dans `deploy/compose`) et publie chaque
changement de la table `cartes`. Le programme `ingestion/cartes_redis.py` recopie le statut dans la fiche de la
carte, `{banque}:carte:{card_id}` (`docs/redis_keys.md`, clé 1). `/score` refuse alors aussitôt une carte bloquée.

| Changement dans `cartes` | Effet dans Redis |
|---|---|
| carte créée, bloquée, débloquée | `statut` et `modifie_le` mis à jour (les autres champs, comme `tranche_age`, ne bougent pas) |
| carte supprimée (effacement RGPD) | la fiche de la carte est supprimée |
| premier démarrage de Debezium | l'état de **toutes** les cartes est envoyé : Redis est aligné |

**RGPD** : seules 4 colonnes partent dans Kafka : `card_id` (code caché), `tenant_id`, `statut`, `modifie_le`.
Ni `client_id`, ni les 4 derniers chiffres.

**Fiabilité** : l'offset Kafka n'est validé qu'après l'écriture dans Redis (aucun changement perdu si Redis tombe),
et rejouer un message réécrit la même valeur. Un message invalide (banque ou statut inconnus) est ignoré sans
arrêter le programme.

## Lancer (depuis la racine du dépôt)

1. Les services de l'équipe, plus Debezium (fichier à part, qui ne modifie pas `deploy/compose`) :

```bash
docker compose -f deploy/compose/docker-compose.yml -f deploy/debezium/docker-compose.debezium.yml up -d
pip install -r ingestion/requirements.txt -r api/requirements.txt
```

2. Enregistrer le connecteur (une fois ; relancer ne crée pas de doublon). Le script passe d'abord la table `cartes`
   en `REPLICA IDENTITY FULL`, pour qu'une suppression envoie aussi la banque.

```bash
python -m ingestion.debezium
# Connecteur fraudguard-cartes enregistré : table cartes -> topic oltp.banque.cartes
# État : RUNNING (tâches : RUNNING)
```

3. Lancer la recopie vers Redis (à laisser tourner) :

```bash
python -m ingestion.cartes_redis
```

## Vérifier : « un blocage de carte arrive dans Redis en quelques secondes »

Prérequis : la base clients chargée (`oltp/README.md`) et `REDIS_PASSWORD` / `REDIS_URL` remplis dans `.env`.

Dans un autre terminal, bloquer une carte directement dans PostgreSQL :

```bash
docker exec -it fg-postgres psql -U fraudguard -d fraudguard -c \
  "UPDATE cartes SET statut = 'bloquee', modifie_le = now() WHERE card_id = (SELECT card_id FROM cartes LIMIT 1) RETURNING card_id;"
```

Le terminal de `cartes_redis` affiche aussitôt, par exemple :

```
carte …3f9a2c (banque-demo) : bloquee en 0.8 s
```

Et dans Redis (remplacer `<card_id>` par celui affiché par la commande précédente) :

```bash
docker exec -it fg-redis redis-cli -a "$REDIS_PASSWORD" --no-auth-warning HGETALL "banque-demo:carte:<card_id>"
# statut  bloquee   modifie_le  …
```

Pour débloquer : même commande avec `statut = 'active'`. État du connecteur : `python -m ingestion.debezium --etat`.

## Tests

`tests/test_ingestion_debezium.py` (lancés par la CI) : configuration du connecteur (colonnes minimales, nom du
topic), enregistrement idempotent, blocage, déblocage, effacement RGPD, relance sans effet, banques séparées,
messages invalides ignorés, offset validé après l'écriture, et fiche bien lue par l'API (`EtatCartesRedis`).
Le test de bout en bout avec un vrai Debezium est la vérification ci-dessus.
