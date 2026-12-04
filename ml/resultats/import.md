# Page Importer : POST /upload sur un vrai fichier (M5-07) — modèle lightgbm-fraudguard@2

Fichier : les 100,000 premières lignes de `fraudTest.csv` (du 2020-06-21 12:14:25 au 2020-07-26 12:58:34), 402 fraudes. Seuils : 3-D Secure dès 0.004, refus dès 0.13 (M5-05).

- **hors ligne** : le modèle connaît tout l'historique des cartes (comme le flux réel) ; c'est la référence.
- **import** : le code de `POST /upload` ; les cartes n'ont pas d'historique avant le fichier, les taux des commerçants et catégories viennent du batch Gold.
- **import sans taux** : idem quand Redis n'a pas les taux (le modèle prend son a priori).

Durée de l'import : 323 s, soit 310 paiements/s.

## Tout le fichier (100,000 paiements, 402 fraudes)

| Variante | Précision | Rappel | Part du montant fraudé arrêtée | Taux d'alertes | Légitimes en 3DS | Légitimes refusés | Fraudes acceptées | Coût (3 zones) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hors ligne | 66.6% | 96.3% | 99.0% | 0.58% | 164 | 30 | 15 | 5,542 |
| import | 11.6% | 97.3% | 99.4% | 3.38% | 1,676 | 1,309 | 11 | 52,842 |
| import sans taux | 11.1% | 96.5% | 99.1% | 3.48% | 1,752 | 1,343 | 14 | 54,931 |

Même décision que hors ligne : import 97.1%, import sans taux 97.0%.

## 30 premiers jours (87,645 paiements, 358 fraudes)

| Variante | Précision | Rappel | Part du montant fraudé arrêtée | Taux d'alertes | Légitimes en 3DS | Légitimes refusés | Fraudes acceptées | Coût (3 zones) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hors ligne | 65.8% | 96.4% | 99.0% | 0.60% | 151 | 28 | 13 | 4,996 |
| import | 10.5% | 97.2% | 99.3% | 3.79% | 1,661 | 1,308 | 10 | 52,424 |
| import sans taux | 10.1% | 96.7% | 99.2% | 3.91% | 1,737 | 1,342 | 12 | 54,371 |

Même décision que hors ligne : import 96.7%, import sans taux 96.6%.

## Après 30 jours (12,355 paiements, 44 fraudes)

| Variante | Précision | Rappel | Part du montant fraudé arrêtée | Taux d'alertes | Légitimes en 3DS | Légitimes refusés | Fraudes acceptées | Coût (3 zones) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hors ligne | 73.7% | 95.5% | 99.0% | 0.46% | 13 | 2 | 2 | 546 |
| import | 72.9% | 97.7% | 99.7% | 0.48% | 15 | 1 | 1 | 418 |
| import sans taux | 72.4% | 95.5% | 99.0% | 0.47% | 15 | 1 | 2 | 560 |

Même décision que hors ligne : import 100.0%, import sans taux 99.9%.

## Conclusion

Sur tout le fichier, l'import trouve 97.3% des fraudes (hors ligne : 96.3%) avec une précision de 11.6% (hors ligne : 66.6%) ; coût 52,842 contre 5,542. Une fois que les cartes ont 30 jours d'historique dans le fichier, l'import prend la même décision que hors ligne pour 100.0% des paiements : l'écart vient du démarrage à froid des cartes au début du fichier, pas du calcul. Sans les taux du batch Gold, le coût passe à 54,931 : la page Importer doit lire les taux de Redis, ce que fait maintenant `POST /upload`.
