# Les 5 scénarios de démo (M5-06) — modèle lightgbm-fraudguard@2

Seuils : 3-D Secure dès 0.004, refus dès 0.130. Chaque carte a d'abord 30 jours de paiements ordinaires.

**19 étapes sur 19 se comportent comme attendu.**

## Une journée normale (`normal`)

Courses, essence, restaurant : des montants habituels, en journée, chez les commerçants de toujours.

| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |
|---:|---:|---|---:|---|---|---|
| 9 h | 62.40 $ | grocery_pos | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |
| 12 h | 41.00 $ | gas_transport | 0.000 | accepter | accepter ✅ | Catégorie gas_transport |
| 19 h | 28.50 $ | food_dining | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |

## Gros achat en ligne la nuit (`nuit_en_ligne`)

Une carte aux petits achats de journée paie soudain 950 $ en ligne à 2 h du matin.

| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |
|---:|---:|---|---:|---|---|---|
| 11 h | 35.20 $ | grocery_pos | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |
| 2 h | 949.00 $ | shopping_net | 0.830 | refuser | alerte ✅ | Montant de 949 $ |

## Carte compromise (`episode`)

Le schéma typique de Sparkov : une série de gros achats en deux jours, surtout la nuit, en ligne et en supermarché. Le premier passe inaperçu ; dès le deuxième, le modèle voit la rupture de rythme de la carte et refuse.

| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |
|---:|---:|---|---:|---|---|---|
| 22 h | 312.00 $ | shopping_net | 0.000 | accepter | accepter ✅ | Montant de 312 $ |
| 0 h | 868.00 $ | misc_net | 0.955 | refuser | alerte ✅ | Montant de 868 $ |
| 3 h | 294.00 $ | grocery_pos | 1.000 | refuser | alerte ✅ | Montant de 294 $ |
| 22 h | 1,024.00 $ | shopping_net | 1.000 | refuser | alerte ✅ | Montant de 1024 $ |
| 1 h | 755.00 $ | shopping_pos | 1.000 | refuser | alerte ✅ | Montant de 755 $ |
| 2 h | 342.00 $ | grocery_pos | 1.000 | refuser | alerte ✅ | Montant de 342 $ |
| 22 h | 911.00 $ | misc_net | 1.000 | refuser | alerte ✅ | Montant de 911 $ |
| 23 h | 1,180.00 $ | shopping_net | 0.999 | refuser | alerte ✅ | Montant de 1180 $ |

## Limite connue : très petits paiements de nuit (`petits_montants`)

Quelques paiements de moins de 10 $ en ligne au milieu de la nuit, pour tester la carte. Le modèle, appris sur des fraudes surtout faites de gros montants, les laisse passer : c'est une limite assumée.

| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |
|---:|---:|---|---:|---|---|---|
| 23 h | 8.90 $ | misc_net | 0.000 | accepter | accepter ✅ | Paiement de nuit (22 h – 4 h) |
| 23 h | 6.50 $ | misc_net | 0.000 | accepter | accepter ✅ | Paiement de nuit (22 h – 4 h) |
| 23 h | 4.20 $ | misc_net | 0.000 | accepter | accepter ✅ | Paiement de nuit (22 h – 4 h) |

## Vacances loin de chez soi (`vacances`)

Hôtel et restaurants en journée, à 800 km du domicile : légitime, et le modèle ne doit pas bloquer le client.

| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |
|---:|---:|---|---:|---|---|---|
| 15 h | 186.00 $ | travel | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |
| 19 h | 58.00 $ | food_dining | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |
| 13 h | 44.50 $ | food_dining | 0.000 | accepter | accepter ✅ | Variabilité habituelle des montants |

