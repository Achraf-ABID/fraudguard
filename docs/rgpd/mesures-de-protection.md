# Mesures de protection (articles 25 et 32)

Pour chaque mesure : ce qu'elle fait, et où elle est dans le dépôt.

## Minimisation : on ne transporte que ce qui sert

- Les paiements dans Kafka n'ont ni nom, ni adresse, ni date de naissance, ni métier, ni numéro de carte.
  Où : `contracts/transaction.avsc`, `ingestion/transform.py` ; vérifié par `tests/test_contract_transaction.py`.
- La position du client est remplacée par une distance au commerçant.
  Où : `ingestion/transform.py`.
- Une alerte ne contient aucune identité : le schéma refuse tout champ en plus.
  Où : `contracts/alert.schema.json` (`additionalProperties: false`) ; vérifié par `tests/test_contract_alert.py`.
- Un fichier importé est lu sans garder ses colonnes d'identité.
  Où : `docs/api.md` § 3 (endpoint 11, `/upload`), page Importer.
- Les journaux techniques n'écrivent pas de donnée client (seulement l'identifiant du paiement).
  Où : `alerts/consumer.py` ; vérifié par `tests/test_alerts.py` (PR #14, M4-04).

## Pseudonymisation

- Le numéro de carte devient `card_id = HMAC-SHA256(numéro, CARD_SALT)`. Le sel est secret,
  hors de Git (`.env`).
  Où : `ingestion/transform.py`, `oltp/seed_clients.py`.
- Attention : le `card_id` reste une donnée personnelle (pseudonymisée, pas anonyme) tant que le sel
  existe, car la banque peut recalculer le lien. Voir l'analyse d'impact.

## Chiffrement

- Identité des clients chiffrée dans PostgreSQL avec pgcrypto ; la clé (`PGCRYPTO_KEY`) est hors de Git.
  Où : `oltp/schema.sql`, `oltp/README.md`.
- En production : TLS partout (site, API, Kafka) et secrets Kubernetes (M2-13).

## Contrôle d'accès

- Connexion par Keycloak, sans mot de passe sur le site (PKCE).
  Où : `app/auth.py`, `deploy/keycloak/`.
- Quatre rôles : testeur, analyste, superviseur, admin. L'admin ne voit aucune donnée client.
  Où : `api/auth.py`, `docs/api.md` § 1.3.
- Masquage selon le rôle fait par l'API : une donnée non autorisée ne quitte pas le serveur.
  Où : `docs/api.md` § 1.5. Le site n'affiche que ce qu'il reçoit (`app/`).
- Isolation entre banques : le `tenant_id` vient du jeton ; une donnée d'une autre banque renvoie 404.
  Où : `api/auth.py`, `docs/api.md` § 1.4.
- Déconnexion après 15 minutes sans activité, jeton valable 5 minutes.
  Où : `app/session.py`, `deploy/keycloak/realm-fraudguard.json`.

## Traçabilité

- Chaque consultation de fiche demande un motif (obligatoire pour l'analyste) et crée une ligne d'audit.
  Où : `docs/api.md` § 1.6 et § 3 (endpoint 4, `/clients/{id}`), page Clients.
- Le journal d'audit est en ajout seul.
  Où : `oltp/schema.sql` (`audit_log`).

## Secrets

- Aucun secret dans Git : `.env` est ignoré, seul `.env.example` (valeurs factices) est versionné.
  Où : `.gitignore`, `README.md` (règles Git).

## Violation de données (articles 33 et 34)

En cas de fuite :
1. Prévenir tout de suite le responsable (la banque) et son DPO.
2. La banque notifie la CNIL dans les 72 heures si la fuite présente un risque pour les personnes.
3. Si le risque est élevé, la banque informe les personnes concernées.
4. Changer les secrets exposés (`CARD_SALT`, `PGCRYPTO_KEY`, clés Keycloak) et noter l'incident.

Le journal d'audit sert à savoir quelles fiches ont été consultées et par qui.
