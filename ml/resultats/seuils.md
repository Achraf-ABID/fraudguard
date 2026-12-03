# Seuils de décision (M5-05) — modèle lightgbm-fraudguard@2

Choisis sur `validation` en minimisant le coût total, jugés sur `rejeu` (jamais vu).

Hypothèses de coût : 3-D Secure = gêne de 5 € pour un client légitime et stoppe 90% des fraudes ; refus d'un client légitime = 25 € ; toute alerte = 3 €.

## Réglage recommandé

- **seuil_3ds = 0.004**, **seuil_refus = 0.130**
- détecteur d'anomalie : **désactivé** (gardé seulement s'il fait baisser le coût sur la validation avec ces seuils)

## Effet sur la période rejouée

| Réglage | 3DS dès | Refus dès | Acceptés | 3DS | Refusés | Fraudes acceptées | Légitimes refusés | Coût |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| actuel (API) | 0.500 | 0.850 | 553,780 | 173 | 1,766 | 257 | 17 | 83,564 |
| **recommandé** | 0.004 | 0.130 | 552,603 | 994 | 2,122 | 61 | 148 | 31,745 |

**Verdict H4 (coût réduit d'au moins 20 % par rapport au réglage actuel, période rejeu) : validée** (62.0% ; validation : 64.6%).

## Sensibilité aux hypothèses (seuils optimaux sur la validation)

|   efficacite_3ds |   cout_refus_legitime |   seuil_3ds |   seuil_refus |
|-----------------:|----------------------:|------------:|--------------:|
|             0.7  |                    10 |       0.01  |          0.02 |
|             0.7  |                    25 |       0.01  |          0.08 |
|             0.7  |                    50 |       0.01  |          0.08 |
|             0.9  |                    10 |       0.004 |          0.08 |
|             0.9  |                    25 |       0.004 |          0.13 |
|             0.9  |                    50 |       0.004 |          0.31 |
|             0.99 |                    10 |       0.004 |          0.41 |
|             0.99 |                    25 |       0.004 |          0.67 |
|             0.99 |                    50 |       0.004 |          0.88 |

![Coût selon le seuil 3-D Secure](seuils.png)

Validation : coût actuel 60,670 → recommandé 21,464.
