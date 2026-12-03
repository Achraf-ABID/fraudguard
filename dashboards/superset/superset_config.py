"""Configuration de Superset pour FraudGuard (M4-11), lue par le conteneur (SUPERSET_CONFIG_PATH).

Les secrets viennent de l'environnement (.env), jamais de ce fichier.
"""

import os

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]  # obligatoire : Superset refuse de démarrer sans
SQLALCHEMY_DATABASE_URI = "sqlite:////app/superset_home/superset.db"  # métadonnées de Superset (volume)

BABEL_DEFAULT_LOCALE = "fr"
LANGUAGES = {"fr": {"flag": "fr", "name": "Français"}, "en": {"flag": "us", "name": "English"}}

# Superset ne fait que lire l'entrepôt : connexions jugées dangereuses refusées
PREVENT_UNSAFE_DB_CONNECTIONS = True
FEATURE_FLAGS = {"DASHBOARD_RBAC": True}

# Le site FraudGuard ouvre le tableau de bord dans un nouvel onglet (pas d'intégration en iframe)
SESSION_COOKIE_SAMESITE = "Lax"
WTF_CSRF_ENABLED = True
