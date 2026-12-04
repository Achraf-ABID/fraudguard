# Simulation de l'effet des seuils sur le coût (M5-09) — modèle lightgbm-fraudguard@2

Contrôle sur les 194 jours de la période rejouée (fraudTest). Chaque jour joue le rôle des « dernières 24 h » de la page Réglages : on simule le passage du réglage recommandé (0.004 / 0.13) à un autre, puis on compare au coût **réel** (vérité complète, connue après coup). Coût à trois zones de M5-05.

Sur les dernières 24 h, la vérité n'est connue que pour les alertes déjà traitées par un analyste. Trois cas : aucune alerte encore traitée, la moitié, toutes. Méthodes :
- **M5-09** : vérité des alertes traitées, sinon probabilité de fraude par tranche de score (calibrée sur la validation) ;
- **score brut** : idem, mais le score du modèle pris tel quel comme probabilité ;
- **provisoire** : calcul de l'API avant M5-09, vérité des alertes traitées et aucune fraude ailleurs.

Écart de coût sur toute la période si l'on passait au réglage essayé (positif = plus cher) :

| Vérité disponible | Méthode | ancien réglage de l'API (0,50 / 0,85) | plus strict (0,002 / 0,10) | plus souple (0,01 / 0,20) | beaucoup plus souple (0,05 / 0,50) | Bon sens, semaine par semaine |
|---|---|---:|---:|---:|---:|---:|
| — | **réel** | **+51 820** | **+992** | **+1 307** | **+10 531** | — |
| aucune alerte traitée | M5-09 : vérité connue + score calibré | +59 102 | +727 | +2 713 | +15 199 | 56% |
| | vérité connue + score brut | +24 056 | +4 119 | -2 951 | -1 930 | 70% |
| | provisoire : vérité connue, aucune fraude ailleurs | -16 536 | +4 876 | -4 588 | -10 412 | 55% |
| la moitié traitée | M5-09 : vérité connue + score calibré | +56 634 | +651 | -26 | +11 228 | 64% |
| | vérité connue + score brut | +38 463 | +3 933 | -2 962 | +2 857 | 86% |
| | provisoire : vérité connue, aucune fraude ailleurs | +17 490 | +4 587 | -3 761 | -1 211 | 78% |
| toutes traitées | M5-09 : vérité connue + score calibré | +51 819 | +437 | +1 307 | +10 531 | 90% |
| | vérité connue + score brut | +51 819 | +3 564 | +1 307 | +10 531 | 95% |
| | provisoire : vérité connue, aucune fraude ailleurs | +51 820 | +4 066 | +1 307 | +10 531 | 96% |

« Bon sens » : part des semaines (×4 réglages) où la simulation annonce, comme la réalité, que le coût monte ou baisse.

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

Quand aucune alerte n'est encore traitée (le cas normal pour des paiements de moins de 24 h), la simulation M5-09 donne le bon sens 56% des semaines, contre 55% pour le calcul provisoire et 70% pour le score brut ; avec la moitié des alertes traitées : 64% contre 78%. Quand toutes les alertes sont traitées, les méthodes se rejoignent : avec les seuils recommandés, presque toutes les fraudes déclenchent une alerte. La calibration attend 2,082 fraudes pour 2,145 réelles sur la période rejouée ; ml.seuils la réapprend chaque nuit avec le modèle.
