# Base clients — `schema.sql` (M1)

Seule base du projet qui contient des **identités**. Elle ne parle qu'à l'API (Achraf, M2) et à Redis via Debezium.

## Les 5 tables

| Table | Contenu |
|---|---|
| `tenants` | les banques |
| `clients` | les clients ; identité **chiffrée** (`*_chiffre`), ville et tranche d'âge en clair |
| `cartes` | les cartes : `card_id` (même hachage que Kafka), 4 derniers chiffres, statut `active` / `bloquee` |
| `audit_log` | qui a consulté quelle fiche, quand, avec quel motif |
| `rgpd_demandes` | demandes d'accès ou d'effacement et leur suivi |

## Chiffrement
Les colonnes `prenom_chiffre`, `nom_chiffre`, `adresse_chiffre`, `date_naissance_chiffre`, `metier_chiffre`
sont stockées avec `pgp_sym_encrypt(texte, clé)` (extension pgcrypto). Sans la clé (`PGCRYPTO_KEY`, dans `.env`), elles sont illisibles.

```sql
-- écrire
INSERT INTO clients (tenant_id, prenom_chiffre, nom_chiffre)
VALUES ('banque_a', pgp_sym_encrypt('Jean', 'cle'), pgp_sym_encrypt('Dupont', 'cle'));
-- lire (côté API uniquement, selon le rôle)
SELECT pgp_sym_decrypt(nom_chiffre, 'cle') FROM clients;
```

## Droit à l'effacement
Supprimer un client supprime aussi ses cartes (`ON DELETE CASCADE`). Le lien `card_id → client` disparaît :
tout ce qui est stocké ailleurs (S3, MongoDB, Neo4j) devient anonyme. L'audit et les demandes RGPD sont conservés.

## Lancement
Au premier `docker compose up`, PostgreSQL exécute ce fichier automatiquement et crée les tables vides.
