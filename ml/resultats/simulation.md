# Simulation de l'effet des seuils sur le coût (M5-09) — modèle lightgbm-fraudguard@2

Contrôle sur les 194 jours de la période rejouée (fraudTest). Chaque jour joue le rôle des « dernières 24 h » de la page Réglages : on simule le passage du réglage recommandé (0.004 / 0.13) à un autre, puis on compare au coût **réel** du même jour (vérité complète, connue après coup). Coût à trois zones de M5-05.

Méthodes comparées :
- **score calibré (M5-09)** : vérité connue sinon probabilité de fraude par tranche de score, apprise sur la validation ;
- **score brut** : le score du modèle pris comme probabilité ;
- **alertes traitées seulement** : méthode provisoire de l'API, vérité des alertes du réglage actuel (toutes supposées traitées), aucune fraude parmi les paiements acceptés.

| Réglage essayé | Écart réel sur la période | Méthode | Écart simulé | Bon sens du conseil | Erreur médiane / jour |
|---|---:|---|---:|---:|---:|
| ancien réglage de l'API (0,50 / 0,85) | +51,820 | score calibré (M5-09) | +59,102 | 54% | 242 |
| | | score brut | +24,056 | 62% | 114 |
| | | alertes traitées seulement | +51,820 | 100% | 0 |
| plus strict (0,002 / 0,10) | +992 | score calibré (M5-09) | +727 | 65% | 17 |
| | | score brut | +4,119 | 89% | 3 |
| | | alertes traitées seulement | +4,066 | 95% | 0 |
| plus souple (0,01 / 0,20) | +1,307 | score calibré (M5-09) | +2,713 | 46% | 27 |
| | | score brut | -2,951 | 85% | 6 |
| | | alertes traitées seulement | +1,307 | 100% | 0 |
| beaucoup plus souple (0,05 / 0,50) | +10,531 | score calibré (M5-09) | +15,199 | 40% | 101 |
| | | score brut | -1,930 | 61% | 37 |
| | | alertes traitées seulement | +10,531 | 100% | 0 |

« Bon sens du conseil » : part des jours où la simulation annonce, comme la réalité, que le coût monte ou baisse.

## Calibration : fraudes attendues contre fraudes réelles sur la période rejouée

| Mois | Paiements | Fraudes réelles | Attendues (score calibré) | Attendues (score brut) |
|---|---:|---:|---:|---:|
| 2020-06 | 30,058 | 133 | 131 | 124 |
| 2020-07 | 85,848 | 321 | 306 | 285 |
| 2020-08 | 88,759 | 415 | 390 | 366 |
| 2020-09 | 69,533 | 340 | 330 | 311 |
| 2020-10 | 69,348 | 384 | 370 | 351 |
| 2020-11 | 72,635 | 294 | 296 | 279 |
| 2020-12 | 139,538 | 258 | 259 | 234 |

## Conclusion

La simulation calibrée donne le bon sens du conseil 51% des jours en moyenne, contre 99% pour la méthode provisoire (alertes traitées seulement). Sur la période rejouée, elle attend 2,082 fraudes pour 2,145 réelles : la calibration est apprise sur la validation, où la fraude est plus fréquente ; ml.seuils la réapprend chaque nuit avec le modèle.
