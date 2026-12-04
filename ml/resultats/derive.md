# Suivi de dérive (M5-08) — modèle lightgbm-fraudguard@2

Référence : 30,000 paiements tirés de la période d'entraînement. Distance de Wasserstein (numériques) ou de Jensen-Shannon (catégorielles) ; une colonne dérive au-delà de 0.1, les données dérivent si 50% des features dérivent. Alerte si la PR-AUC baisse de plus de 5 points (H7).

## Mois par mois sur la période rejouée (fraudTest)

| Mois | Paiements | Taux de fraude | Features qui dérivent | Distance du score | PR-AUC | Écart | Statut |
|---|---:|---:|---:|---:|---:|---:|---|
| 2020-06 | 30,058 | 0.44% | 27% (jour_semaine, nb_tx_24h, nb_tx_30j, minutes_depuis_derniere_tx, taux_fraude_commercant, taux_fraude_categorie) | 0.019 | 0.974 | -0.013 | ok |
| 2020-07 | 85,848 | 0.37% | 23% (jour_semaine, nb_tx_30j, activite_24h_vs_30j, taux_fraude_commercant, taux_fraude_categorie) | 0.030 | 0.955 | -0.032 | ok |
| 2020-08 | 88,759 | 0.47% | 18% (nb_tx_30j, activite_24h_vs_30j, taux_fraude_commercant, taux_fraude_categorie) | 0.019 | 0.976 | -0.011 | ok |
| 2020-09 | 69,533 | 0.49% | 27% (jour_semaine, nb_tx_24h, montant_24h, activite_24h_vs_30j, taux_fraude_commercant, taux_fraude_categorie) | 0.015 | 0.974 | -0.013 | ok |
| 2020-10 | 69,348 | 0.55% | 32% (nb_tx_24h, montant_24h, nb_tx_30j, activite_24h_vs_30j, minutes_depuis_derniere_tx, taux_fraude_commercant, taux_fraude_categorie) | 0.007 | 0.978 | -0.009 | ok |
| 2020-11 | 72,635 | 0.40% | 23% (jour_semaine, nb_tx_24h, nb_tx_30j, taux_fraude_commercant, taux_fraude_categorie) | 0.023 | 0.973 | -0.014 | ok |
| 2020-12 | 139,538 | 0.18% | 41% (jour_semaine, nb_tx_1h, nb_tx_24h, montant_24h, nb_tx_30j, activite_24h_vs_30j, minutes_depuis_derniere_tx, taux_fraude_commercant, taux_fraude_categorie) | 0.052 | 0.963 | -0.024 | ok |

![Dérive mois par mois](derive.png)

## Toute la période rejouée

- Features qui dérivent : 5 sur 22 (jour_semaine, nb_tx_24h, nb_tx_30j, taux_fraude_commercant, taux_fraude_categorie).
- Distance du score : 0.028 (stable).

| Feature | Distance | Méthode | Dérive |
|---|---:|---|---|
| taux_fraude_categorie | 0.227 | Wasserstein | oui |
| nb_tx_30j | 0.202 | Wasserstein | oui |
| taux_fraude_commercant | 0.198 | Wasserstein | oui |
| nb_tx_24h | 0.138 | Wasserstein | oui |
| jour_semaine | 0.111 | Jensen-Shannon | oui |
| montant_24h | 0.075 | Wasserstein | non |
| minutes_depuis_derniere_tx | 0.061 | Wasserstein | non |
| nb_tx_1h | 0.049 | Wasserstein | non |
| score | 0.028 | Wasserstein | non |
| montant_moyen_30j | 0.025 | Wasserstein | non |
| activite_24h_vs_30j | 0.022 | Wasserstein | non |
| montant_ecart_type_30j | 0.022 | Wasserstein | non |
| part_categorie_30j | 0.018 | Wasserstein | non |
| categorie | 0.011 | Jensen-Shannon | non |
| commercant_deja_vu_30j | 0.010 | Jensen-Shannon | non |
| ecart_montant_30j | 0.010 | Wasserstein | non |
| montant | 0.009 | Wasserstein | non |
| ratio_montant_moyenne_30j | 0.008 | Wasserstein | non |
| tranche_age | 0.006 | Jensen-Shannon | non |
| heure | 0.005 | Wasserstein | non |
| distance_km | 0.005 | Wasserstein | non |
| city_pop | 0.004 | Wasserstein | non |
| nuit | 0.003 | Jensen-Shannon | non |

## H7 : le modèle reste-t-il stable dans le temps ?

PR-AUC en validation : **0.987** ; sur toute la période rejouée : **0.971** (écart -0.017). Critère : baisse de moins de 5 points. **H7 validée.**
