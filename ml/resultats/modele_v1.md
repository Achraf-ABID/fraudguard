# Modèle v1 — LightGBM + Isolation Forest (fraudguard@2)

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

## H3 — Isolation Forest sur les fraudes manquées par LightGBM

Isolation Forest appris sur les seuls paiements légitimes de `entrainement`. Alerte d'anomalie : paiement plus étrange que 99 % des paiements normaux. Fraudes manquées = score LightGBM < 0,50.

| Période | Fraudes manquées | Récupérées | Part | Alertes en plus | Coût LightGBM seul | Coût LightGBM + anomalie |
|---|---:|---:|---:|---:|---:|---:|
| validation | 167 | 31 | **18.6%** | 2,383 | 55,268 | 47,125 |
| rejeu | 257 | 49 | **19.1%** | 5,227 | 77,269 | 82,465 |

**Verdict H3 (critère ≥ 15 %, période rejeu) : validée** (19.1%).
Détecteur d'anomalie **activé** dans le modèle servi par l'API (activé seulement s'il fait baisser le coût sur la validation).

## Explications SHAP (période rejeu)

![Importance SHAP](shap_importance.png)

![Effet des features](shap_nuage.png)

|                            |   shap_moyen_abs |   shap_moyen |   part_pct |
|:---------------------------|-----------------:|-------------:|-----------:|
| montant                    |           1.6715 |       0.8306 |      19.44 |
| montant_24h                |           1.1307 |       0.373  |      13.15 |
| categorie                  |           0.772  |      -0.0031 |       8.98 |
| nuit                       |           0.646  |       0.1323 |       7.51 |
| nb_tx_24h                  |           0.5099 |      -0.0139 |       5.93 |
| nb_tx_30j                  |           0.4798 |       0.0334 |       5.58 |
| heure                      |           0.4628 |       0.0865 |       5.38 |
| minutes_depuis_derniere_tx |           0.4271 |      -0.0066 |       4.97 |
| city_pop                   |           0.4069 |       0.0039 |       4.73 |
| montant_moyen_30j          |           0.2741 |       0.0525 |       3.19 |
| ratio_montant_moyenne_30j  |           0.2643 |       0.1294 |       3.07 |
| tranche_age                |           0.2568 |      -0      |       2.99 |

## Importance des features (gain LightGBM)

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
