# Tableaux de bord (M4-11)

Le tableau de bord **Superset « FraudGuard · Indicateurs »** et la page **Indicateurs** du site.

```
Gold (S3, M3-05) → entrepôt PostgreSQL, schéma entrepot (M3-10) → Superset (lecture seule) → tableau de bord
```

Superset ne voit que les 3 tables d'agrégats de l'entrepôt, avec le rôle `superset_lecture` créé par M3-10 :
aucune donnée client, aucun numéro de carte.

## Les indicateurs

Définis une seule fois dans [`superset/indicateurs.py`](superset/indicateurs.py) :

- Paiements analysés, taux de fraude, coût total estimé, latence p95 (chiffres clés)
- Paiements et décisions par jour (acceptés, 3D Secure, refusés)
- Taux de 3DS et de refus
- Où se trouve la fraude (par catégorie de commerçant)
- Précision et rappel du modèle, par version
- Montants de fraude bloqués et manqués

Les colonnes utilisées sont celles de [`docs/datalake.md`](../docs/datalake.md) § 3.4 à 3.6 ; un test vérifie
qu'aucun indicateur n'utilise une colonne absente de l'entrepôt ou une donnée personnelle.

## Lancer

Prérequis : les services de `deploy/compose`, Gold calculé et l'entrepôt chargé (`python -m batch.entrepot`,
voir [`batch/ENTREPOT.md`](../batch/ENTREPOT.md)), et dans `.env` :

```bash
SUPERSET_ADMIN_PASSWORD=...      # compte administrateur de Superset
SUPERSET_SECRET_KEY=...          # longue chaîne aléatoire
SUPERSET_DB_PASSWORD=...         # rôle superset_lecture de l'entrepôt (M3-10)
```

1. Démarrer Superset (en plus des autres services) :
   ```bash
   docker compose -f deploy/compose/docker-compose.yml -f dashboards/superset/docker-compose.yml up -d superset
   ```
2. Créer la connexion, les jeux de données, les graphiques et le tableau de bord, en une commande :
   ```bash
   pip install -r api/requirements.txt
   python -m dashboards.superset.installer
   ```
   Relancer ne crée pas de doublon : ce qui existe est mis à jour.
3. Ouvrir http://localhost:8088/superset/dashboard/fraudguard-indicateurs/

Sur le site, la page **Indicateurs** ouvre ce tableau de bord (réglage `SUPERSET_URL`). En mode démo et dans la
version de secours, elle affiche les mêmes indicateurs calculés sur les données fictives.

## Fichiers

```
dashboards/superset/
├── indicateurs.py       la liste des indicateurs (testée en CI)
├── installer.py         crée ou met à jour le tableau de bord par l'API de Superset (testé avec une fausse API)
├── docker-compose.yml   le service superset, à ajouter à deploy/compose
├── demarrer.sh          premier démarrage : base interne, compte admin, puis serveur web
└── superset_config.py   configuration (secrets lus dans .env)
```

Tests : `pytest tests/test_dashboards_superset.py`.
