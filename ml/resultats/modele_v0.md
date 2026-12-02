# Modèle v0 — LightGBM (fraudguard@1)

Inscrit au registre MLflow `fraudguard` ; alias `champion` : oui.
Arbres : 909 (arrêt anticipé sur la validation).

| Période | PR-AUC | Rappel à 1 % d'alertes | Taux d'alertes de la baseline | Rappel baseline | Rappel modèle | Précision baseline | Précision modèle | Coût baseline | Coût modèle |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| validation | 0.9871 | 99.1% | 3.97% | 67.5% | **99.9%** | 10.4% | **15.5%** | 198,861 | **107,465** |
| rejeu | 0.9706 | 98.7% | 4.51% | 67.0% | **99.5%** | 5.7% | **8.5%** | 271,459 | **190,800** |

Comparaison à **taux d'alertes égal** (celui de la baseline 5 règles) : c'est le critère de H2.

## Aux seuils actuels de l'API (score ≥ 0,50 → alerte)

| Période | Précision | Rappel | Taux d'alertes | Montant intercepté | Coût |
|---|---:|---:|---:|---:|---:|
| validation | 97.9% | 92.7% | 0.58% | 96.0% | 55,268 |
| rejeu | 97.4% | 88.0% | 0.35% | 93.7% | 77,269 |

Les seuils seront optimisés par le coût au Sprint 2 (H4).

## Importance des features (gain)

| feature                    |   part_pct |
|:---------------------------|-----------:|
| montant                    |      32.42 |
| montant_24h                |      27.75 |
| categorie                  |       8.32 |
| nuit                       |       8.11 |
| nb_tx_30j                  |       3.64 |
| nb_tx_24h                  |       3.3  |
| activite_24h_vs_30j        |       2.48 |
| taux_fraude_categorie      |       2.27 |
| montant_ecart_type_30j     |       2.14 |
| heure                      |       1.56 |
| minutes_depuis_derniere_tx |       1.4  |
| ratio_montant_moyenne_30j  |       1.28 |
| ecart_montant_30j          |       1.25 |
| tranche_age                |       1.15 |
| montant_moyen_30j          |       0.9  |
| city_pop                   |       0.82 |
| taux_fraude_commercant     |       0.34 |
| part_categorie_30j         |       0.34 |
| distance_km                |       0.22 |
| jour_semaine               |       0.18 |
| nb_tx_1h                   |       0.1  |
| commercant_deja_vu_30j     |       0.01 |
