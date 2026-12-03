# Entrepôt PostgreSQL pour Superset (M3-10)

`batch/entrepot.py` copie chaque jour les **3 tables d'indicateurs** de Gold dans le schéma `entrepot` de PostgreSQL.
Superset (M4-11) lit ces tables pour ses tableaux de bord.

| Gold (S3) | PostgreSQL | Une ligne par |
|---|---|---|
| `gold/indicateurs_jour/` | `entrepot.indicateurs_jour` | banque × jour |
| `gold/indicateurs_categorie_jour/` | `entrepot.indicateurs_categorie_jour` | banque × jour × catégorie |
| `gold/performance_modele_jour/` | `entrepot.performance_modele_jour` | banque × jour × version du modèle |
| — | `entrepot.chargements` | chaque chargement (table, jours, lignes, heure) |

Les colonnes sont exactement celles de [`docs/datalake.md`](../docs/datalake.md) § 3.4 à 3.6. `event_date` est une
vraie date (`DATE`) : Superset peut l'utiliser comme axe de temps. Une valeur vide dans Gold devient `NULL`.

## Sécurité (RGPD)

- Ces tables ne contiennent **que des agrégats** : aucun nom, aucun numéro de carte, aucun `card_id`.
- Superset se connecte avec le rôle **`superset_lecture`** : il peut **lire** le schéma `entrepot` et **rien d'autre**.
  Il ne voit pas la base clients (`clients`, `cartes`, `audit`…) et ne peut rien modifier (vérifié par les tests).
- Le rôle est créé par le script si la variable `SUPERSET_DB_PASSWORD` est remplie dans `.env` :

```bash
# à ajouter dans .env (jamais dans Git)
SUPERSET_DB_PASSWORD=un-mot-de-passe-solide
```

Connexion à déclarer dans Superset (M4-11) :
`postgresql://superset_lecture:<SUPERSET_DB_PASSWORD>@postgres:5432/fraudguard`, schéma `entrepot`.

## Lancer (depuis la racine du dépôt)

Prérequis : Gold calculé ([`batch/GOLD.md`](GOLD.md)) et PostgreSQL lancé (`deploy/compose`).

```bash
pip install -r api/requirements.txt -r ml/requirements.txt
python -m batch.entrepot                     # charge tout Gold
python -m batch.entrepot --jour 2020-12-31   # ne recharge que ce jour (ce que fera le DAG chaque nuit)
```

Compte rendu affiché, par exemple :

```
indicateurs_jour : 193 lignes chargées dans entrepot.indicateurs_jour
indicateurs_categorie_jour : 2702 lignes chargées dans entrepot.indicateurs_categorie_jour
performance_modele_jour : 193 lignes chargées dans entrepot.performance_modele_jour
```

Le script crée le schéma et les tables s'ils n'existent pas. Chaque jour chargé **remplace** ce jour, pour chaque
banque, dans une seule transaction : relancer ne crée jamais de doublon, et une panne au milieu ne laisse pas
de jour à moitié chargé. Options : `--tables`, `--racine dossier/` (Data Lake local), `--dsn` (autre base).

Le DAG Airflow quotidien (M3-07) enchaînera : Silver → contrôles qualité → Gold → **entrepôt** → Redis.

## Tests

`tests/test_batch_entrepot.py` : colonnes conformes au contrat Gold, noms refusés (injection SQL), chargement
complet et relance sans doublon, valeurs identiques à Gold, vide → `NULL`, un seul jour remplacé, rôle Superset en
lecture seule. Les tests de chargement utilisent un vrai PostgreSQL (`FG_TEST_PG_DSN`, fourni par la CI).
