# Simulateur Sparkov → Kafka (M1-04)

Une vraie banque reçoit les paiements en direct. Ici, le simulateur **rejoue le fichier Sparkov**
ligne par ligne dans le topic Kafka `transactions`, comme si les paiements arrivaient en temps réel.

## Ce qu'il fait pour chaque ligne

1. **Cache la carte** : `cc_num` devient `card_id = HMAC-SHA256(cc_num, CARD_SALT)`.
2. **Supprime l'identité** : nom, prénom, sexe, adresse, ville, date de naissance, métier.
3. **Remplace la position du client** par `distance_km` (distance client–commerçant).
4. **Retire `is_fraud`** : au moment du paiement, la banque ne le connaît pas.
5. **Envoie le message** en Avro dans `transactions`, avec `card_id` comme clé
   (toutes les transactions d'une carte arrivent dans l'ordre, sur la même partition).
   Le Schema Registry refuse tout message qui ne respecte pas `contracts/transaction.avsc`.

Le code de transformation est dans `transform.py` (sans dépendance, testé en CI) ;
l'envoi dans Kafka est dans `simulator.py`.

## Prérequis

- Les services lancés : `docker compose -f deploy/compose/docker-compose.yml up -d`
- `CARD_SALT` renseigné dans `.env` (copié depuis `.env.example`)
- Le fichier Sparkov dans `data/` (jamais dans Git). Pour la démo, on rejoue **`data/fraudTest.csv`** :
  c'est la période « rejeu » de `docs/donnees.md` (les profils des cartes sont appris sur `fraudTrain.csv`)
- Les bibliothèques : `pip install -r ingestion/requirements.txt`

## Utilisation (depuis la racine du dépôt)

```bash
# 1. Vérifier sans Kafka : affiche les 5 premiers messages
python -m ingestion.simulator data/fraudTest.csv --dry-run --limit 5

# 2. Démo : 10 paiements par seconde, 1 000 paiements
python -m ingestion.simulator data/fraudTest.csv --rate 10 --limit 1000

# 3. Rejeu rapide (tests) : au plus vite
python -m ingestion.simulator data/fraudTest.csv --rate 0 --limit 100000
```

| Option | Rôle | Défaut |
|---|---|---|
| `--rate` | paiements par seconde (`0` = au plus vite) | 10 |
| `--limit` | nombre maximum de paiements (`0` = tout le fichier) | 0 |
| `--tenant` | identifiant de la banque | `banque-demo` |
| `--topic` | topic Kafka | `transactions` |
| `--partitions` | partitions si le topic est créé | 6 |
| `--bootstrap` | adresse Kafka | `localhost:9092` |
| `--registry` | adresse du Schema Registry | `http://localhost:8081` |
| `--dry-run` | affiche les messages sans les envoyer | non |

## Vérifier que les messages arrivent

```bash
docker exec -it fg-kafka kafka-console-consumer --bootstrap-server localhost:9092 \
  --topic transactions --from-beginning --max-messages 5
```
Les messages s'affichent en binaire (Avro) : c'est normal. Le contrat enregistré est visible ici :
`curl http://localhost:8081/subjects` → `["transactions-value"]`.

## Important

Le même `CARD_SALT` doit servir partout (simulateur, base clients M1-05), sinon l'API ne
retrouve pas le client d'une transaction. Il ne va **jamais** dans Git.

## Valider un CSV importé (M1-06)

La page « Importer un fichier » accepte un CSV au format Sparkov. Avant de calculer les décisions,
l'API appelle `valider_csv` (`ingestion/validation.py`) : un fichier invalide est refusé avec des
messages clairs qui donnent la ligne et la colonne en cause.

```python
from ingestion.validation import valider_csv

rapport = valider_csv(contenu_du_fichier)   # bytes ou texte
if not rapport.valide:
    return {"erreurs": rapport.erreurs}     # ex. « Ligne 3 : montant « abc » invalide (nombre positif attendu). »
rapport.a_etiquette                         # True si la colonne is_fraud est présente (métriques possibles)
```

Ce qui est vérifié : encodage UTF-8, fichier non vide, colonnes Sparkov présentes, format de la date,
numéro de carte (11 à 19 chiffres, Sparkov a des cartes Maestro à 11 chiffres), montant positif, latitudes et longitudes plausibles, `city_pop` entier,
`is_fraud` égal à 0 ou 1 s'il est présent, 100 000 lignes au maximum. Une catégorie inconnue de Sparkov
donne un avertissement, pas une erreur. La vérification s'arrête après 20 erreurs.

En ligne de commande : `python -m ingestion.validation mon_fichier.csv`

## Blocage de carte en temps réel : Debezium (M1-07)

Quand une carte est bloquée (ou débloquée, créée, effacée) dans la base clients, le changement arrive
**dans Redis en quelques secondes**, et `/score` refuse aussitôt ses paiements :

```
PostgreSQL (table cartes) -> Debezium -> Kafka « oltp.banque.cartes » -> cartes_redis.py -> Redis {banque}:carte:{card_id}
```

- `debezium.py` : configuration du connecteur (seules `card_id`, `tenant_id`, `statut`, `modifie_le` partent dans
  Kafka) et enregistrement auprès de Debezium.
- `cartes_redis.py` : recopie `statut` et `modifie_le` dans la fiche de carte (`docs/redis_keys.md`, clé 1) ;
  une carte effacée (RGPD) disparaît de Redis.

Mode d'emploi et test de bout en bout : [`deploy/debezium/README.md`](../deploy/debezium/README.md).

