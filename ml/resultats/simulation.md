# Simulation de l'effet des seuils sur le coût (M5-09) — modèle lightgbm-fraudguard@2

Contrôle sur les 194 jours de la période rejouée (fraudTest). Chaque jour joue le rôle des « dernières 24 h » de la page Réglages : on simule le passage du réglage recommandé (0.004 / 0.13) à un autre, puis on compare au coût **réel** (vérité complète, connue après coup). Coût à trois zones de M5-05.

Sur les dernières 24 h, la vérité n'est connue que pour les alertes déjà traitées par un analyste. Trois cas : aucune alerte encore traitée, la moitié, toutes. Méthodes :
- **M5-09** : vérité des alertes traitées, sinon probabilité de fraude par tranche de score (calibrée sur la validation) ;
- **score brut** : idem, mais le score du modèle pris tel quel comme probabilité ;
- **provisoire** : calcul de l'API avant M5-09, vérité des alertes traitées et aucune fraude ailleurs.

Écart de coût sur toute la période si l'on passait au réglage essayé (positif = plus cher) :

| Vérité disponible | Méthode | ancien réglage de l'API (0,50 / 0,85) | plus strict (0,002 / 0,10) | plus souple (0,01 / 0,20) | beaucoup plus souple (0,05 / 0,50) | Bon sens sur le total |
|---|---|---:|---:|---:|---:|---:|
| — | **réel** | **+51 820** | **+992** | **+1 307** | **+10 531** | — |
| aucune alerte traitée | M5-09 : vérité connue + score calibré | +59 102 (86%) | +727 (57%) | +2 713 (29%) | +15 199 (54%) | 4 / 4 |
| | vérité connue + score brut | +24 056 (86%) | +4 119 (82%) | -2 951 ✗ (79%) | -1 930 ✗ (32%) | 2 / 4 |
| | provisoire : vérité connue, aucune fraude ailleurs | -16 536 ✗ (14%) | +4 876 (82%) | -4 588 ✗ (79%) | -10 412 ✗ (46%) | 1 / 4 |
| la moitié traitée | M5-09 : vérité connue + score calibré | +56 634 (86%) | +651 (54%) | -26 ✗ (61%) | +11 228 (57%) | 3 / 4 |
| | vérité connue + score brut | +38 463 (93%) | +3 933 (82%) | -2 962 ✗ (82%) | +2 857 (86%) | 3 / 4 |
| | provisoire : vérité connue, aucune fraude ailleurs | +17 490 (79%) | +4 587 (82%) | -3 761 ✗ (82%) | -1 211 ✗ (68%) | 2 / 4 |
| toutes traitées | M5-09 : vérité connue + score calibré | +51 819 (100%) | +437 (61%) | +1 307 (100%) | +10 531 (100%) | 4 / 4 |
| | vérité connue + score brut | +51 819 (100%) | +3 564 (79%) | +1 307 (100%) | +10 531 (100%) | 4 / 4 |
| | provisoire : vérité connue, aucune fraude ailleurs | +51 820 (100%) | +4 066 (82%) | +1 307 (100%) | +10 531 (100%) | 4 / 4 |

Chaque case : écart simulé sur la période (✗ = sens contraire à la réalité), et entre parenthèses la part des 28 semaines où la simulation annonce le bon sens. Pour les réglages proches de l'optimum, l'effet réel est minime (quelques dollars par jour) et change de signe d'une semaine à l'autre : seul le total a du sens.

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

Sans aucune alerte traitée (le cas normal pour des paiements de moins de 24 h), la simulation M5-09 annonce le bon sens de l'écart de coût pour 4 réglages sur 4, le score brut pour 2, le calcul provisoire pour 1. Exemple : revenir à « ancien réglage de l'API (0,50 / 0,85) » coûterait en réalité +51 820 $ sur la période ; M5-09 l'estime à +59 102 $, le calcul provisoire à -16 536 $ (il ne voit pas les fraudes parmi les paiements acceptés et conseillerait donc ce retour). Le score brut sous-estime le nombre de fraudes (1,951 pour 2,145 réelles) ; la calibration en attend 2,082. Plus les alertes sont traitées, plus toutes les méthodes se rapprochent de la réalité.
