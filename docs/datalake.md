# Data Lake : contrat des tables Gold (M3-02)

Responsable : M3 (Manel). Relecture : M4 (Maroua, tableaux de bord) et M5 (Karim, features).
Ce document fixe **ce que contient Gold** avant d'écrire le code (M3-05). Toute colonne ajoutée,
retirée ou renommée passe par une pull request qui modifie ce document.

## 1. Les couches

| Couche | Dossier S3 | Contenu | Tâche |
|---|---|---|---|
| raw | `raw/sparkov/` | les CSV Sparkov tels quels | M3-01 |
| Bronze | `bronze/<topic>/` | le flux Kafka archivé en Parquet | M3-03 |
| Silver | `silver/<table>/`, `silver/_rejets/` | données nettoyées, sans doublon ([`batch/SILVER.md`](../batch/SILVER.md)) | M3-04 |
| **Gold** | `gold/<table>/` | features pour le modèle, taux de fraude, indicateurs pour les tableaux de bord | **M3-02** (contrat), M3-05 (code) |

Chaque nuit, le DAG Airflow (M3-07) enchaîne : Silver → contrôles qualité (M3-08, arrêt si échec) → Gold → Redis.

## 2. Règles communes à toutes les tables Gold

1. **Parquet**, découpé par jour : `event_date=AAAA-MM-JJ` (ou `date_calcul=` pour les taux).
2. **`tenant_id` dans chaque table** : une banque ne voit jamais les chiffres d'une autre.
3. **Aucune donnée personnelle** : ni nom, ni adresse, ni numéro de carte. La carte n'apparaît que par `card_id` (HMAC), et seulement dans `features_transactions`.
4. **Relancer ne crée pas de doublon** : un jour recalculé remplace ce jour, les autres ne bougent pas (comme Silver).
5. **Heure** : `event_time` est l'heure locale du porteur. On ne la convertit **jamais** ([`docs/donnees.md`](donnees.md) § 5).
6. **Point-in-time** : une étiquette de fraude n'est utilisée que **30 jours** après le paiement (délai réel de confirmation), comme dans [`docs/features.md`](features.md).
7. Chaque table a une colonne `calcule_le` (date et heure du calcul) pour savoir de quand datent les chiffres.
8. **Le « jour » de Gold n'est pas celui de l'Accueil** : `event_date` est le jour en heure locale du porteur,
   alors que `/stats/today` (page Accueil) compte en UTC à partir de l'heure de décision. Autour de minuit, les chiffres
   « du jour » de Superset et de l'Accueil peuvent donc différer un peu : ce n'est pas un bug.

## 3. Les 7 tables

| Table | Une ligne par | Lue par |
|---|---|---|
| `etiquettes` | paiement dont on connaît la vérité (fraude ou non) | Gold lui-même, M5 |
| `features_transactions` | paiement de Silver | M5-03 (entraînement), M3-06 (Feast), contrôle H8 |
| `taux_fraude_commercant` | banque × commerçant × nuit de calcul | Redis (API), M5 |
| `taux_fraude_categorie` | banque × catégorie × nuit de calcul | Redis (API), M5 |
| `indicateurs_jour` | banque × jour | M4 (Superset, Accueil), M3-10 |
| `indicateurs_categorie_jour` | banque × jour × catégorie | M4 (Superset) |
| `performance_modele_jour` | banque × jour × version du modèle | M4 (Superset), M5-08 (dérive) |

### 3.1 `gold/etiquettes`

La vérité sur chaque paiement. Pour la démo, elle vient de `raw/sparkov/` (colonne `is_fraud`, liée par
`trans_num = transaction_id`). Plus tard, elle viendra d'un topic Kafka `labels` (fraudes confirmées par la banque).

| Colonne | Type | Définition |
|---|---|---|
| `tenant_id` | string | banque |
| `transaction_id` | string | identifiant du paiement |
| `event_time` | timestamp | heure du paiement |
| `is_fraud` | int (0/1) | vérité |
| `connue_le` | timestamp | `event_time + 30 jours` : date à partir de laquelle on a le droit de s'en servir |
| `source` | string | `sparkov` ou `labels` |
| `event_date`, `calcule_le` | | partition, date du calcul |

### 3.2 `gold/features_transactions`

Les 22 features de [`docs/features.md`](features.md) § 2, **dans le même ordre et avec les mêmes noms**
(`ml.features.FEATURES`). Calcul : `ml.features.calculer_features`, ou une version Spark qui donne
les mêmes valeurs (test H8 sur 10 000 paiements, écart toléré 0,1 %).

| Colonne | Type | Définition |
|---|---|---|
| `tenant_id`, `transaction_id`, `card_id`, `event_time` | | clés, venues de Silver |
| `montant` … `taux_fraude_categorie` | double (`categorie` : string) | les 22 features, sans exception |
| `is_fraud` | int, vide si inconnue | cible, venue d'`etiquettes` (jamais utilisée comme feature) |
| `periode` | string | `historique`, `entrainement`, `validation` ou `rejeu` (découpage de `ml/donnees.py`) |
| `version_features` | string | version de la liste (`v1` = M5-02) |
| `event_date`, `calcule_le` | | partition, date du calcul |

Deux points d'attention :

- **Amorçage** : les features de carte regardent les 30 jours précédents. Pour les premiers jours rejoués
  (fraudTest, à partir du 21/06/2020), ce passé est dans fraudTrain : le calcul lit donc aussi
  `raw/sparkov/fraudTrain.csv` pour les 30 jours d'avant. Sinon les cartes sembleraient toutes neuves.
- **`tranche_age`** : n'est pas dans Silver (minimisation). Elle vient de la base clients (M1) par `card_id`
  ; pour la démo, même calcul que `ml/donnees.py` à partir de `raw/sparkov/`.

### 3.3 `gold/taux_fraude_commercant` et `gold/taux_fraude_categorie`

Features 21 et 22, recalculées chaque nuit. Formule lissée de [`docs/features.md`](features.md) :
`(fraudes + 50 × 0,005) / (paiements + 50)`, sur les seuls paiements dont l'étiquette est connue
(`connue_le ≤ date du calcul`).

| Colonne | Type | Définition |
|---|---|---|
| `tenant_id` | string | banque |
| `merchant` (ou `category`) | string | commerçant (ou catégorie) |
| `paiements` | long | paiements à étiquette connue |
| `fraudes` | long | dont fraudes |
| `taux_fraude` | double | taux lissé, entre 0 et 1 |
| `date_calcul` | date | partition : nuit du calcul |
| `calcule_le` | timestamp | heure du calcul |

Après le calcul, la dernière nuit est poussée dans Redis : hash `{tenant}:taux:commercant` et
`{tenant}:taux:categorie` (clés fixées par M2-03). Un commerçant absent prend la valeur par défaut 0,005.

### 3.4 `gold/indicateurs_jour` (tableaux de bord)

Une ligne par banque et par jour. Source : `silver/transactions`, `silver/decisions`, `gold/etiquettes`.

| Colonne | Type | Définition |
|---|---|---|
| `tenant_id`, `event_date` | | banque, jour (heure locale du porteur) |
| `transactions` | long | paiements reçus |
| `montant_total` | double | somme des montants |
| `decisions_accepter`, `decisions_3ds`, `decisions_refuser` | long | décisions de l'API |
| `taux_3ds`, `taux_refus` | double | part des décisions |
| `score_moyen` | double | score moyen du modèle |
| `latence_p95_ms` | double, vide si absente | 95ᵉ centile de `latence_ms` (lu dans `valeur_json` des décisions) |
| `fraudes_connues` | long | fraudes dont l'étiquette est connue |
| `taux_fraude` | double, vide si aucune étiquette | `fraudes_connues / transactions étiquetées` |
| `calcule_le` | timestamp | heure du calcul |

### 3.5 `gold/indicateurs_categorie_jour`

Mêmes colonnes que `indicateurs_jour` (sans `latence_p95_ms`), avec en plus `category` : 14 catégories
Sparkov. Sert aux graphiques « où se trouve la fraude » de Superset.

### 3.6 `gold/performance_modele_jour`

Comparaison de la décision et de la vérité, une fois l'étiquette connue (donc avec 30 jours de retard en production ;
tout de suite pour la démo).

| Colonne | Type | Définition |
|---|---|---|
| `tenant_id`, `event_date`, `model_version` | | banque, jour, version du modèle |
| `etiquetees` | long | décisions dont on connaît la vérité |
| `fraudes_bloquees` | long | fraudes avec décision `3ds` ou `refuser` |
| `fraudes_manquees` | long | fraudes acceptées |
| `fausses_alertes` | long | paiements honnêtes en `3ds` ou `refuser` |
| `precision`, `rappel` | double | `bloquées / (bloquées + fausses alertes)`, `bloquées / (bloquées + manquées)` |
| `montant_fraude_bloque`, `montant_fraude_manque` | double | en dollars |
| `cout_total` | double | coût de `ml/metrics.py` (fraudes manquées + 5 × fausses alertes + 3 × alertes), le même que la page Importer |
| `calcule_le` | timestamp | heure du calcul |

## 4. Ce qui n'est pas dans Gold

- Les données clients (nom, adresse…) : restent chiffrées dans PostgreSQL (M1).
- Les alertes et leur suivi par les analystes : MongoDB (M4-04).
- Le graphe cartes ↔ commerçants : Neo4j (M3-09).
- L'équité par tranche d'âge et taille de ville : table ajoutée au Sprint 3, dans une version suivante de ce document.

## 5. Pour la suite

- **M3-05** : `batch/gold.py` calcule ces tables ; mode d'emploi [`batch/GOLD.md`](../batch/GOLD.md).
- **M3-06** (Feast) : entité `card_id` sur `features_transactions`, entités `merchant` et `category` sur les taux.
- **M3-10** (entrepôt Superset) et **M4-11** : ne lisent que les tables `indicateurs_*` et `performance_modele_jour`.
- **M3-08** : des contrôles Great Expectations seront ajoutés pour Gold (aucune feature hors bornes, taux entre 0 et 1).
