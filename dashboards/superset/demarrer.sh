#!/usr/bin/env bash
# Démarrage du conteneur Superset (M4-11) : base interne, compte administrateur, rôles, puis serveur web.
# Le compte administrateur vient de .env (SUPERSET_ADMIN_USER, SUPERSET_ADMIN_PASSWORD).
set -euo pipefail

: "${SUPERSET_ADMIN_PASSWORD:?SUPERSET_ADMIN_PASSWORD manquant dans .env}"

superset db upgrade
# Déjà créé lors d'un démarrage précédent : ce n'est pas une erreur
superset fab create-admin \
  --username "${SUPERSET_ADMIN_USER:-admin}" --firstname Admin --lastname FraudGuard \
  --email admin@fraudguard.local --password "${SUPERSET_ADMIN_PASSWORD}" || true
superset init

exec gunicorn --bind 0.0.0.0:8088 --workers 2 --timeout 120 "superset.app:create_app()"
