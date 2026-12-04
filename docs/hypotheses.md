# Hypothèses H1 à H9 — tests et critères

Responsable : M5 (Karim). Le POC est une démarche scientifique : chaque hypothèse a un test et un critère décidés **avant** les résultats. La soutenance présente le verdict de chacune, y compris celles qui sont rejetées.

Données : base préparée par `python -m ml.donnees` ([`docs/donnees.md`](donnees.md)). Sauf mention contraire, la mesure se fait sur la période **`rejeu`** (`fraudTest.csv`) pour un modèle entraîné sur `entrainement` et réglé sur `validation`.

| ID | Hypothèse | Test | Critère de validation | Mesuré par | Sprint | Verdict |
|---|---|---|---|---|---|---|
| H1 (métier) | La fraude se voit comme une rupture du comportement habituel de la carte | LightGBM « features brutes » (montant, catégorie, heure, distance) contre LightGBM « + features comportementales » (vélocité, écart au profil) | Gain de PR-AUC ≥ 10 points | M5 | 2 | à venir |
| H2 (métier) | Un modèle supervisé bat les règles métier actuelles | Baseline 5 règles (`ml/baseline.py`) contre LightGBM, même période | Rappel supérieur **à taux d'alertes égal** | M5 | 2 | **validée** : rappel 99,5 % contre 67,0 % pour la baseline, à taux d'alertes égal (`ml/resultats/modele_v1.md`) |
| H3 (métier) | Une détection d'anomalie capte des fraudes que le modèle supervisé rate | Isolation Forest (entraîné sur les légitimes) évalué sur les fraudes manquées par LightGBM | ≥ 15 % de ces fraudes récupérées | M5 | 2 | **validée** : 19,1 % sur `rejeu` (`ml/resultats/modele_v1.md`) ; détecteur pourtant désactivé, il coûte plus qu'il ne rapporte (M5-05) |
| H4 (métier) | Un seuil optimisé par le coût rapporte plus qu'un seuil à 0,5 | Courbe coût total = f(seuil) | Coût total réduit d'au moins 20 % | M5 | 2 | **validée** : −62 % sur `rejeu` avec 0,004 / 0,13 (`ml/resultats/seuils.md`) |
| H5 (technique) | Les features en ligne se calculent en < 50 ms avec Redis | Mesure du temps de lecture/écriture des agrégats | p95 < 50 ms à 500 tx/s | M2 + M1 | 4 | à venir |
| H6 (technique) | Kafka absorbe le débit et permet de rejouer le flux | Test de charge + rejeu d'une journée depuis l'offset 0 | Zéro message perdu, rejeu identique | M1 | 4 | à venir |
| H7 (data) | Le modèle reste stable dans le temps | PR-AUC sur `validation` contre `rejeu` | Écart de PR-AUC < 5 points | M5 | 3 | **validée** : 0,987 en validation, 0,971 sur `rejeu` (−1,7 point) ; pire mois −3,2 points (juillet 2020). Suivi chaque nuit (`ml/derive.py`, `ml/resultats/derive.md`) |
| H8 (data) | Les features calculées en batch et en ligne sont identiques | Recalcul hors ligne des features servies en ligne sur 10 000 transactions | Écart < 0,1 % | M5 + M3 | 3 | à venir |
| H9 (data) | La structure en réseau (graphe cartes–commerçants) apporte de l'information | LightGBM avec et sans features de graphe (degré du commerçant, part de voisins fraudeurs) | Gain de PR-AUC ≥ 2 points | M5 + M3 | 3 | à venir |

## Définitions communes

- **Alerte** : décision `3ds` ou `refuser`.
- **PR-AUC** : aire sous la courbe précision-rappel (average precision), adaptée à une classe à ~0,5 %. L'accuracy n'est pas utilisée (99,5 % en prédisant toujours « légitime »).
- **Rappel à 1 % d'alertes** : part des fraudes parmi les 1 % de transactions au score le plus élevé.
- **Coût total** : Σ montants des fraudes manquées + 5 × faux positifs + 3 × alertes (montants en $, coûts en €, additionnés tels quels).
- **Coût à trois zones (M5-05, H4)** : en plus, deux hypothèses : le 3-D Secure stoppe **90 %** des fraudes, et refuser un client légitime coûte **25 €** (vente perdue, client mécontent). Leur effet sur les seuils est mesuré (`ml/resultats/seuils.md`, sensibilité). Détail : `docs/modele.md` § 7.
- Fonctions de calcul : [`ml/metrics.py`](../ml/metrics.py).

## Points de départ (baseline)

Les chiffres de la baseline à 5 règles (`python -m ml.baseline`, mesurés le 02/12/2026 sur le vrai jeu) sont la référence de H2 et de H4. Détail par règle : `ml/resultats/baseline.json`.

| Période | Précision | Rappel | Taux d'alertes | Montant intercepté | PR-AUC | Rappel à 1 % d'alertes | Coût total (sans détection) |
|---|---:|---:|---:|---:|---:|---:|---:|
| validation | 10,4 % | 67,5 % | 3,97 % | 1 131 767 (92,8 %) | 0,279 | 49,2 % | 198 861 (1 220 266) |
| rejeu | **5,7 %** | **67,0 %** | 4,51 % | 1 055 321 (93,1 %) | 0,218 | 50,5 % | **271 459** (1 133 325) |

Ce que montre la baseline (période rejeu) :

- `montant_nuit` est la meilleure règle (précision 33 %, rappel 56 %) ; `gros_achat_en_ligne` suit (30 %, 36 %).
- `rafale` (≥ 5 paiements en 10 min) ne se déclenche presque jamais : les fraudes Sparkov s'étalent sur ~2 jours.
- `voyage_impossible` produit 14 150 alertes pour 190 fraudes (précision 1,3 %) : la position des commerçants Sparkov est aléatoire autour du client, la vitesse implicite n'a pas de sens ici.
- Les règles détectent les deux tiers des fraudes mais avec 17 fausses alertes pour 1 vraie : c'est la marge que le modèle doit gagner (H2 se juge **à taux d'alertes égal**, soit 4,5 %).
