# Base clients — `schema.sql` (M1)

Seule base du projet qui contient des **identités**. Elle ne parle qu'à l'API (Achraf, M2) et à Redis via Debezium.

## Les 5 tables

| Table | Contenu |
|---|---|
| `tenants` | les banques |
| `clients` | les clients ; identité **chiffrée** (`*_chiffre`), ville et tranche d'âge en clair |
| `cartes` | les cartes : `card_id` (même hachage que Kafka), 4 derniers chiffres, statut `active` / `bloquee` ; liées à un client **de la même banque** (clé `(client_id, tenant_id)`) |
| `audit_log` | qui a fait quoi, sur quel objet, quand, d'où (IP), avec quel motif ; **en ajout seul** (UPDATE, DELETE et TRUNCATE refusés) |
| `rgpd_demandes` | demandes d'accès ou d'effacement et leur suivi |

## Chiffrement
Les colonnes `prenom_chiffre`, `nom_chiffre`, `adresse_chiffre`, `date_naissance_chiffre`, `metier_chiffre`
sont stockées avec `pgp_sym_encrypt(texte, clé)` (extension pgcrypto). Sans la clé (`PGCRYPTO_KEY`, dans `.env`), elles sont illisibles.

```sql
-- écrire
INSERT INTO clients (tenant_id, prenom_chiffre, nom_chiffre)
VALUES ('banque-demo', pgp_sym_encrypt('Jean', 'cle'), pgp_sym_encrypt('Dupont', 'cle'));
-- lire (côté API uniquement, selon le rôle)
SELECT pgp_sym_decrypt(nom_chiffre, 'cle') FROM clients;
```

## Droit à l'effacement
Supprimer un client supprime aussi ses cartes (`ON DELETE CASCADE`). Le lien `card_id → client` disparaît :
tout ce qui est stocké ailleurs (S3, MongoDB, Neo4j) devient anonyme. L'audit et les demandes RGPD sont conservés.

## Lancement
Au premier `docker compose up`, PostgreSQL exécute ce fichier automatiquement et crée les tables vides.
PostgreSQL tourne avec `wal_level=logical` (dans `docker-compose.yml`) : Debezium (M1-07) peut lire les changements.

**Base créée avant les corrections de décembre** (audit, clé de banque des cartes) : soit la recréer
(`docker compose -f deploy/compose/docker-compose.yml down -v` puis `up -d`, puis recharger les clients),
soit garder ses données et appliquer la migration, rejouable sans risque :
```bash
docker exec -i fg-postgres psql -U fraudguard -d fraudguard < oltp/migrations/001_corrections_audit_cartes.sql
```

## Charger les clients fictifs (M1-05)

`seed_clients.py` lit Sparkov, garde **une fiche par carte** (environ 1 000 clients) et les insère
avec leur identité chiffrée. Le `card_id` est calculé avec la même fonction et le même `CARD_SALT`
que le simulateur : l'API peut donc relier chaque transaction à son client.

```bash
pip install -r oltp/requirements.txt
python -m oltp.seed_clients data/fraudTrain.csv --dry-run              # résumé, sans toucher à la base
python -m oltp.seed_clients data/fraudTrain.csv data/fraudTest.csv     # chargement réel
```

- Banque par défaut : `banque-demo` (option `--tenant`), le format imposé par le contrat de l'API (§ 1.4) : minuscules et tirets.
- `ville` et `tranche_age` restent en clair (l'analyste voit la ville, le modèle utilise la tranche d'âge).
- Relancer le script ne crée pas de doublons : une carte déjà présente est ignorée.
- Variables lues dans `.env` : `CARD_SALT`, `PGCRYPTO_KEY`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`.
