# Features — pouvoir de chaque feature seule (généré par `python -m ml.features`)

Période `entrainement`. PR-AUC d'un score aléatoire = taux de fraude = 0.0054. `sens` : + si une valeur haute signale la fraude.

| feature                    |   manquant_pct |   mediane_fraude |   mediane_legitime |   pr_auc_seule | sens   |
|:---------------------------|---------------:|-----------------:|-------------------:|---------------:|:-------|
| montant_24h                |           0    |         1684.62  |            187.12  |         0.2067 | +      |
| montant                    |           0    |          398.83  |             47.17  |         0.1773 | +      |
| activite_24h_vs_30j        |           0.01 |            1.739 |              1.053 |         0.1688 | +      |
| nb_tx_30j                  |           0    |           67.5   |            104     |         0.113  | -      |
| montant_moyen_30j          |           0.01 |           96.417 |             63.558 |         0.0989 | +      |
| ratio_montant_moyenne_30j  |           0.01 |            4.329 |              0.665 |         0.0862 | +      |
| ecart_montant_30j          |           0.01 |            2.136 |             -0.225 |         0.058  | +      |
| part_categorie_30j         |           0.01 |            0.083 |              0.078 |         0.0369 | +      |
| nuit                       |           0    |            1     |              0     |         0.0174 | +      |
| nb_tx_1h                   |           0    |            0     |              0     |         0.0169 | +      |
| heure                      |           0    |           22     |             14     |         0.0166 | +      |
| montant_ecart_type_30j     |           0.01 |          169.418 |             83.091 |         0.0163 | +      |
| taux_fraude_categorie      |           0    |            0.014 |              0.004 |         0.014  | +      |
| categorie                  |           0    |            0.013 |              0.003 |         0.0129 | +      |
| minutes_depuis_derniere_tx |           0.01 |           79.433 |            255.817 |         0.0123 | -      |
| taux_fraude_commercant     |           0    |            0.011 |              0.004 |         0.0113 | +      |
| tranche_age                |           0    |            2     |              2     |         0.0063 | +      |
| nb_tx_24h                  |           0    |            4     |              4     |         0.0056 | +      |
| commercant_deja_vu_30j     |           0    |            0     |              0     |         0.0056 | -      |
| city_pop                   |           0    |         2566     |           2456     |         0.0055 | +      |
| distance_km                |           0    |           78.073 |             78.236 |         0.0054 | +      |
| jour_semaine               |           0    |            3     |              3     |         0.0053 | -      |

## H8 — même valeur en ligne et hors ligne

Échantillon : 50,544 paiements de 30 cartes rejoués un par un avec `ProfilCarte`.

|                            |   ecart_pct |
|:---------------------------|------------:|
| montant                    |           0 |
| categorie                  |           0 |
| heure                      |           0 |
| nuit                       |           0 |
| jour_semaine               |           0 |
| distance_km                |           0 |
| city_pop                   |           0 |
| tranche_age                |           0 |
| nb_tx_1h                   |           0 |
| nb_tx_24h                  |           0 |
| montant_24h                |           0 |
| nb_tx_30j                  |           0 |
| montant_moyen_30j          |           0 |
| montant_ecart_type_30j     |           0 |
| ratio_montant_moyenne_30j  |           0 |
| ecart_montant_30j          |           0 |
| activite_24h_vs_30j        |           0 |
| minutes_depuis_derniere_tx |           0 |
| part_categorie_30j         |           0 |
| commercant_deja_vu_30j     |           0 |
| taux_fraude_commercant     |           0 |
| taux_fraude_categorie      |           0 |
