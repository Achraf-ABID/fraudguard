# Features du modèle — liste de référence (M5-02)

Responsable : M5 (Karim). Relecteurs : M2 (Achraf, profil Redis), M3 (Manel, Gold et Feast).
Code de référence : [`ml/features.py`](../ml/features.py). Ce document et ce code font foi : toute feature ajoutée,
retirée ou modifiée passe par une pull request et change la version du modèle (M5-03).

Les choix s'appuient sur l'EDA du vrai jeu Sparkov ([`docs/donnees.md`](donnees.md) § 6, [`ml/resultats/eda.md`](../ml/resultats/eda.md)).

## 1. Trois règles

1. **Point-in-time** : une feature n'utilise que ce qui était connu **avant** le paiement : les paiements précédents
   de la carte, et les étiquettes de fraude vieilles d'au moins **30 jours** (délai réel de confirmation d'une fraude).
   Jamais l'étiquette du paiement lui-même. Les paiements sont ordonnés par `(event_time, transaction_id)`.
2. **Même valeur en ligne et hors ligne (H8)** : l'API (en ligne) et l'entraînement (hors ligne) utilisent le même code :
   `ml.features.ProfilCarte` en ligne, `ml.features.calculer_features` hors ligne. Un test vérifie qu'ils donnent
   exactement les mêmes valeurs (`tests/test_ml_features.py`, et `python -m ml.features` sur le vrai jeu).
3. **Pas de donnée personnelle directe** : ni nom, ni adresse, ni sexe, ni métier, ni date de naissance, ni position
   du client. L'âge n'entre que par tranche ; l'équité par tranche d'âge et par taille de ville est contrôlée au Sprint 3.

Fenêtre « ]t - w, t[ » : paiements de la carte strictement après `t - w` et strictement avant le paiement courant.

## 2. Les 22 features

Ordre = ordre des colonnes en entrée du modèle (`ml.features.FEATURES`).

### Transaction — lues dans le message Kafka (calcul immédiat, aucun état)

| # | Feature | Définition exacte | Défaut | Pourquoi (EDA) |
|---|---|---|---|---|
| 1 | `montant` | `amount` | — | signal le plus fort : 76 % des fraudes entre 200 et 1 400 $ |
| 2 | `categorie` | `category`, variable catégorielle (14 modalités fixes) | — | `shopping_net`, `misc_net`, `grocery_pos` = 58 % des fraudes |
| 3 | `heure` | heure de `event_time` (0-23, heure locale du porteur) | — | 85 % des fraudes entre 22 h et 3 h 59 |
| 4 | `nuit` | 1 si l'heure est 22, 23, 0, 1, 2 ou 3, sinon 0 | — | idem, forme binaire |
| 5 | `jour_semaine` | 0 = lundi … 6 = dimanche | — | taux de 0,40 % (lundi) à 0,64 % (vendredi) |
| 6 | `distance_km` | `distance_km` du message (haversine client → commerçant) | — | peu de signal attendu (gardée : gratuite) |
| 7 | `city_pop` | `city_pop` du message | — | peu de signal ; sert aussi à l'équité |

### Client — base clients (stable, copiée dans le profil Redis)

| # | Feature | Définition exacte | Défaut | Pourquoi |
|---|---|---|---|---|
| 8 | `tranche_age` | rang de la tranche : 18-29 → 0, 30-39 → 1, … 70+ → 5 | vide | fraude plus fréquente chez les 50 ans et plus (0,60-0,70 % contre 0,39-0,43 %) |

### Carte — profil Redis (état de la carte, mis à jour à chaque paiement)

| # | Feature | Définition exacte | Fenêtre | Défaut sans historique | Pourquoi |
|---|---|---|---|---|---|
| 9 | `nb_tx_1h` | nombre de paiements de la carte | ]t - 1 h, t[ | 0 | rythme des fraudes : 82 min entre deux fraudes (médiane) contre 262 min |
| 10 | `nb_tx_24h` | nombre de paiements de la carte | ]t - 24 h, t[ | 0 | un épisode de fraude = ~10 paiements en ~40-47 h |
| 11 | `montant_24h` | somme des montants de la carte | ]t - 24 h, t[ | 0 | idem, en montant |
| 12 | `nb_tx_30j` | nombre de paiements de la carte | ]t - 30 j, t[ | 0 | activité habituelle |
| 13 | `montant_moyen_30j` | moyenne des montants | ]t - 30 j, t[ | vide | référence du comportement habituel (H1) |
| 14 | `montant_ecart_type_30j` | écart-type (population) des montants | ]t - 30 j, t[ | vide si < 2 paiements | idem |
| 15 | `ratio_montant_moyenne_30j` | `montant / montant_moyen_30j` | ]t - 30 j, t[ | vide | rupture de comportement (H1) |
| 16 | `ecart_montant_30j` | `(montant - moyenne) / écart-type` | ]t - 30 j, t[ | vide si écart-type nul | idem, normalisé |
| 17 | `activite_24h_vs_30j` | `nb_tx_24h / (nb_tx_30j / 30)` : activité du jour comparée à un jour habituel | 24 h et 30 j | vide | accélération pendant un épisode |
| 18 | `minutes_depuis_derniere_tx` | minutes depuis le paiement précédent de la carte | 30 j | vide | rythme |
| 19 | `part_categorie_30j` | part des paiements de la carte dans la même catégorie | ]t - 30 j, t[ | vide | catégorie inhabituelle pour cette carte |
| 20 | `commercant_deja_vu_30j` | 1 si la carte a déjà payé ce commerçant, sinon 0 | ]t - 30 j, t[ | 0 | nouveau commerçant |

### Batch — tables Gold, recalculées chaque nuit (Airflow)

| # | Feature | Définition exacte | Données utilisées | Défaut | Pourquoi |
|---|---|---|---|---|---|
| 21 | `taux_fraude_commercant` | `(fraudes + 50 × 0,005) / (paiements + 50)` du commerçant | paiements avec `event_time ≤ t - 30 j` (étiquette connue) | 0,005 | commerçants plus exposés ; lissage : un commerçant peu connu tend vers la moyenne |
| 22 | `taux_fraude_categorie` | même formule pour la catégorie | idem | 0,005 | idem, plus stable |

## 3. Écartées, et pourquoi

| Candidate | Raison |
|---|---|
| `nb_tx_10min`, vitesse implicite entre deux commerçants | inutiles sur Sparkov : règles `rafale` et `voyage_impossible` de la baseline (précision 0 % et 1,3 %) |
| État (`state`), ville, code postal, position du client | pas dans le message Kafka ; risque de discrimination géographique |
| Sexe, métier, nom, rue, date de naissance exacte | interdits (RGPD, discrimination) |
| `unix_time` | redondant avec `event_time` |
| Features de graphe (degré du commerçant, voisins fraudeurs) | prévues pour **H9** (Sprint 3, avec M3 / Neo4j), ajoutées dans une version suivante |

## 4. Ce que doit contenir le profil Redis d'une carte (pour M2-03)

Pour calculer les features 9 à 20 exactement comme à l'entraînement, il faut **la liste des paiements de la carte
des 30 derniers jours**, pas seulement des compteurs (une fenêtre glissante exacte ne se déduit pas de compteurs
figés). Proposition, à valider par M2 dans `docs/redis_keys.md` :

| Clé | Type | Contenu | Écrite par |
|---|---|---|---|
| `{tenant}:carte:{card_id}` | hash | `statut`, `tranche_age`, `derniere_tx` | M1 (Debezium) + API |
| `{tenant}:carte:{card_id}:tx` | sorted set | un membre par paiement, score = `event_time` en secondes, valeur = `{"montant", "categorie", "commercant"}` ; on retire ce qui a plus de 30 jours | API, après chaque décision |
| `{tenant}:taux:commercant` | hash | `commercant → taux_fraude_commercant` | batch Gold (M3), chaque nuit |
| `{tenant}:taux:categorie` | hash | `categorie → taux_fraude_categorie` | batch Gold (M3), chaque nuit |

Volume : ~3 paiements par jour et par carte sur Sparkov → ~100 membres par carte, quelques Ko.

Côté API, le calcul est déjà écrit :

```python
from ml.features import ProfilCarte

profil = ProfilCarte(historique)        # historique = paiements des 30 j lus dans le sorted set
valeurs = profil.features(tx, tranche_age=..., taux_commercant=..., taux_categorie=...)
score, raisons = modele.evaluer(valeurs)   # M5-03
profil.ajouter(tx)                      # puis réécrire le paiement dans le sorted set
```

Les champs actuels du profil dans `docs/api.md` § 6 (`nb_tx_1h`, `nb_tx_24h`, `montant_moyen_30j`, `derniere_tx`,
`tranche_age`) restent valables pour l'affichage : ils se calculent à partir de ce même historique.

## 5. Tables Gold et Feast (pour M3-02 et M3-06)

- **Gold `features_transactions`** (une ligne par paiement de Silver) : `transaction_id`, `card_id`, `event_time`,
  les 22 features, `is_fraud`. Sert à l'entraînement (M5-03) et au contrôle H8. Le calcul est
  `ml.features.calculer_features` (pandas) ; une version Spark devra donner les mêmes valeurs (test H8 sur 10 000 paiements).
- **Gold `taux_fraude_commercant` / `taux_fraude_categorie`** : recalculées chaque nuit avec les étiquettes de plus de
  30 jours, puis poussées dans Redis (§ 4).
- **Feast (M3-06)** : entité `card_id` pour les features 9 à 20, entités `merchant` et `category` pour 21 et 22.

## 6. Vérifier

```bash
python -m pytest -q tests/test_ml_features.py     # valeurs exactes, point-in-time, H8 sur données de test
python -m ml.features                              # vrai jeu : data/ml/features.parquet + ml/resultats/features.md
```

`python -m ml.features` rejoue aussi 30 cartes complètes en ligne (`ProfilCarte`) et compare au calcul hors ligne :
il échoue si plus de 0,1 % des valeurs diffèrent (critère de H8).
