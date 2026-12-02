# Données — jeu Sparkov et découpage (M5-01)

Responsable : M5 (Karim). Relecteurs : M1 (Elyes), M3 (Manel).
Code : [`ml/donnees.py`](../ml/donnees.py). Toute modification du découpage passe par une pull request annoncée à toute l'équipe.

## 1. Source

| | |
|---|---|
| Jeu | *Credit Card Transactions Fraud Detection* (générateur **Sparkov**), Kaggle `kartik2112/fraud-detection` |
| Licence | CC0 — 100 % synthétique, aucun vrai porteur de carte |
| Fichiers | `fraudTrain.csv` (1 296 675 lignes, 01/2019 → 21/06/2020) · `fraudTest.csv` (555 719 lignes, 21/06/2020 → 31/12/2020) |
| Où les trouver | S3 `raw/sparkov/` (déposés par `python -m batch.deposer_sparkov`, M3-01) ou `data/` en local — **jamais dans Git** |
| Taux de fraude | ≈ 0,5 % (7 506 fraudes dans `fraudTrain`) — chiffres exacts : sortie de `python -m ml.donnees` |

## 2. Colonnes et usage

| Colonne Sparkov | Message Kafka (M1) | Base préparée M5 | Modèle | Remarque |
|---|---|---|---|---|
| `Unnamed: 0` | — | supprimée | — | index du CSV, se répète entre les deux fichiers |
| `trans_num` | `transaction_id` | `transaction_id` | — | identifiant, unique sur les deux fichiers (vérifié) |
| `trans_date_trans_time` | `event_time` | `event_time` | heure, jour, vélocité | traitée comme UTC (convention de l'équipe) — voir § 5 |
| `cc_num` | `card_id` (HMAC) | `card_id` (même HMAC, même `CARD_SALT`) | clé des profils | jamais en clair après l'ingestion |
| `amt` | `amount` | `amount` | oui | en dollars |
| `category` | `category` | `category` | oui | 14 catégories |
| `merchant` | `merchant` | `merchant` | taux de fraude lissé, nouveauté | |
| `merch_lat`, `merch_long` | idem | idem | vitesse implicite | |
| `lat`, `long` (client) | — | — | — | remplacées par `distance_km` |
| — | `distance_km` | `distance_km` | oui | haversine client → commerçant, même formule que `ingestion/transform.py` |
| `city_pop` | `city_pop` | `city_pop`, `taille_ville` | taille de ville | 4 classes : <10k, 10k-100k, 100k-1M, >1M |
| `dob` | — | `tranche_age` | tranche d'âge | même calcul que la base clients (`oltp/clients.py`) |
| `state` | — | `state` | **non** (EDA seulement) | pas de colonne pays : analyse « par État » |
| `first`, `last`, `gender`, `street`, `city`, `zip`, `job` | — | — | **interdit** | minimisation RGPD, risque de discrimination |
| `unix_time` | — | — | — | redondant avec la date |
| `is_fraud` | **jamais** | `is_fraud` | cible | uniquement pour l'entraînement et l'évaluation |

## 3. Préparation (`python -m ml.donnees`)

1. Lecture de `fraudTrain.csv` et `fraudTest.csv` (depuis `data/`, ou `--source s3` pour les copier depuis `raw/sparkov/` — nécessite `batch/s3.py`, branche M3-01 fusionnée).
2. **Réunion des deux fichiers** avec une colonne `fichier_origine` (`train` / `test`).
   Raison : les features d'une carte ont besoin de son passé ; les premières transactions de `fraudTest` ont leur historique dans `fraudTrain`.
3. Contrôles : colonnes attendues, valeurs manquantes, doublons de `trans_num` (supprimés et comptés), chevauchement de dates entre les fichiers.
4. Minimisation : on calcule `card_id`, `distance_km`, `tranche_age`, `taille_ville`, puis on supprime toutes les colonnes d'identité.
5. **Tri chronologique**, puis découpage (§ 4).
6. Écriture de `data/ml/sparkov_prepare.parquet` (dans `data/`, donc hors Git).

Les fichiers bruts de `raw/sparkov/` ne sont jamais modifiés.

## 4. Découpage temporel

Jamais de tirage aléatoire : le modèle est toujours évalué sur des transactions **postérieures** à celles de l'entraînement.

| Période | Dates | Rôle |
|---|---|---|
| `historique` | 01/01/2019 → 31/01/2019 | amorce les profils de carte (moyenne 30 j…) ; pas d'apprentissage |
| `entrainement` | 01/02/2019 → 31/12/2019 | apprentissage des modèles |
| `validation` | 01/01/2020 → fin de `fraudTrain` (21/06/2020) | choix des hyperparamètres et des seuils |
| `rejeu` | `fraudTest.csv` entier (21/06/2020 → 31/12/2020) | test final **et** période rejouée par le simulateur comme « production » |

Les features sont toujours calculées sur **toute** la base, avec le seul passé de chaque transaction, puis on évalue période par période.

**Conséquences pour l'équipe :**

- **M1** : le simulateur doit rejouer `fraudTest.csv` pour la démo (les exemples actuels utilisent `fraudTrain.csv`). Les profils Redis de départ se calculent sur `fraudTrain.csv`.
- **M3** : le Bronze de la démo correspond à la période `rejeu` ; le réentraînement quotidien (M5 `train.py`) suit le même principe : on n'apprend que sur des étiquettes déjà connues (délai de 30 jours, topic `labels`).
- **M4** : `test_prof.csv` (M5, Sprint 3) sera tiré de la période `rejeu`.

## 5. Conventions et points ouverts

- **Heure** : l'équipe traite l'heure du fichier comme de l'UTC (`ingestion/transform.py`). Sparkov génère vraisemblablement des heures **locales** ; l'EDA (`ml/notebooks/01_eda.ipynb`, § 3) tranche. Si c'est le cas, la règle « nuit 22 h – 4 h UTC » de `api/regles.py` est à revoir avec M2.
- **Monnaie** : montants en dollars ; les coûts du seuil (5 € par faux positif, 3 € par alerte) leur sont additionnés tels quels (1 $ ≈ 1 €).
- **Étiquette différée** : dans le jeu, `is_fraud` est connu tout de suite ; en réalité il arrive ~30 jours plus tard. Le découpage hors ligne n'en est pas affecté ; le réentraînement en production si.

## 6. Commandes

```bash
pip install -r ml/requirements.txt
python -m ml.donnees                 # ou --source s3
python -m ml.eda                     # chiffres de l'EDA -> ml/resultats/eda.md
python -m ml.baseline                # baseline 5 règles -> ml/resultats/baseline.json
jupyter notebook ml/notebooks/01_eda.ipynb
```
