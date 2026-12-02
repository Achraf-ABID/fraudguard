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
| Volume vérifié | 1 852 394 transactions · 9 651 fraudes (0,521 %) · 999 cartes · 693 commerçants · 0 doublon · 0 valeur manquante · pas de chevauchement de dates entre les fichiers |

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

Volumes mesurés sur le vrai jeu :

| Période | Transactions | Fraudes | Taux de fraude |
|---|---:|---:|---:|
| historique | 52 525 | 506 | 0,96 % |
| entrainement | 872 325 | 4 714 | 0,54 % |
| validation | 371 825 | 2 286 | 0,61 % |
| rejeu | 555 719 | 2 145 | **0,39 %** |

**Attention, dérive** : le taux de fraude baisse nettement sur la période rejouée (0,39 % contre 0,54-0,61 %, et 0,19 % en décembre 2020). À même modèle, la précision y sera mécaniquement plus faible : c'est à garder en tête pour H7 et pour le choix des seuils.

**Conséquences pour l'équipe :**

- **M1** : le simulateur doit rejouer `fraudTest.csv` pour la démo (les exemples actuels utilisent `fraudTrain.csv`). Les profils Redis de départ se calculent sur `fraudTrain.csv`.
- **M3** : le Bronze de la démo correspond à la période `rejeu` ; le réentraînement quotidien (M5 `train.py`) suit le même principe : on n'apprend que sur des étiquettes déjà connues (délai de 30 jours, topic `labels`).
- **M4** : `test_prof.csv` (M5, Sprint 3) sera tiré de la période `rejeu`.

## 5. Conventions et points ouverts

- **Heure** : l'EDA tranche, l'heure de Sparkov est une **heure locale du porteur** : 85 % des fraudes tombent entre 22 h et 3 h 59 (taux de 1,3 à 2,6 %), contre 0,1 % le reste de la journée, et l'activité légitime suit un rythme de journée (volume qui monte à partir de midi). L'équipe stocke cette heure telle quelle dans `event_time` en la nommant UTC : **c'est sans conséquence tant que personne ne la convertit** (la règle « nuit » de `api/regles.py` lit bien 22 h – 3 h du fichier). Règle à respecter : ne jamais appliquer de conversion de fuseau sur `event_time`.
- **Monnaie** : montants en dollars ; les coûts du seuil (5 € par faux positif, 3 € par alerte) leur sont additionnés tels quels (1 $ ≈ 1 €).
- **Étiquette différée** : dans le jeu, `is_fraud` est connu tout de suite ; en réalité il arrive ~30 jours plus tard. Le découpage hors ligne n'en est pas affecté ; le réentraînement en production si.

## 6. Ce que dit l'EDA (vrai jeu, détails dans `ml/resultats/eda.md`)

| Signal | Constat | Conséquence pour M5-02 (features) |
|---|---|---|
| Heure | fraude concentrée de 22 h à 3 h 59 (85 % des fraudes) | feature `nuit` (22 h – 3 h) et heure en entrée |
| Montant | deux familles de fraudes : petits montants (< 50 $, 21 % des fraudes) et gros montants (200-1 400 $, 76 %) ; aucune fraude au-dessus de 2 000 $ | montant brut **et** écart au profil de la carte, pas un simple seuil |
| Catégorie | `shopping_net` (1,6 %), `misc_net` (1,3 %), `grocery_pos` (1,3 %) concentrent 58 % des fraudes | catégorie en entrée + « catégorie inhabituelle pour cette carte » |
| Épisodes | 976 cartes sur 999 subissent **un** épisode : ~10 fraudes en ~40-47 h ; 82 min entre deux fraudes (médiane) contre 262 min en temps normal | fenêtres de vélocité **1 h, 24 h et 48 h** ; la fenêtre 10 min ne sert à rien |
| Distance client-commerçant | aucun signal (0,49 à 0,54 % partout) | `distance_km` gardée mais attendue peu utile ; vitesse implicite à abandonner |
| Taille de ville | aucun signal | utile seulement pour l'analyse d'équité |
| Âge | fraude plus fréquente chez les 50 ans et plus (0,60-0,70 %) que chez les 30-49 ans (0,39-0,43 %) | surveiller les faux positifs par tranche d'âge (équité, Sprint 3) |

## 7. Commandes

```bash
pip install -r ml/requirements.txt
python -m ml.donnees                 # ou --source s3
python -m ml.eda                     # chiffres de l'EDA -> ml/resultats/eda.md
python -m ml.baseline                # baseline 5 règles -> ml/resultats/baseline.json
jupyter notebook ml/notebooks/01_eda.ipynb
```
