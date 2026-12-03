# Couche Gold (M3-05)

`batch/gold.py` lit Silver et écrit les **7 tables Gold** du contrat [`docs/datalake.md`](../docs/datalake.md)
dans `gold/<table>/` (Parquet, un dossier par jour).

| Table | Une ligne par | Lue par |
|---|---|---|
| `etiquettes` | paiement dont on connaît la vérité | Gold, M5 |
| `features_transactions` | paiement de Silver (les 22 features) | M5 (entraînement), Feast (M3-06) |
| `taux_fraude_commercant`, `taux_fraude_categorie` | banque × commerçant (ou catégorie) × nuit | Redis (API), M5 |
| `indicateurs_jour`, `indicateurs_categorie_jour` | banque × jour (× catégorie) | Superset (M4) |
| `performance_modele_jour` | banque × jour × version du modèle | Superset (M4), dérive (M5-08) |

## Ce qu'il utilise

- `silver/transactions` et `silver/decisions` (M3-04) ;
- la **base Sparkov préparée** par Karim, `data/ml/sparkov_prepare.parquet` (`python -m ml.donnees --source s3`).
  Elle donne la vérité (`is_fraud`), la tranche d'âge et l'**historique d'amorçage** : les paiements de
  fraudTrain d'avant le rejeu. Sans lui, toutes les cartes sembleraient neuves au premier jour rejoué.

Les features sont calculées par **le code de Karim** (`ml.features.calculer_features`) : Gold donne exactement les
valeurs de l'entraînement (H8, vérifié par les tests).

## Lancer (depuis la racine du dépôt)

```bash
pip install -r ml/requirements.txt
python -m ml.donnees --source s3                       # une fois : prépare la base Sparkov
python -m batch.gold --date-calcul 2020-12-31          # calcule et écrit tout Gold dans S3
python -m batch.gold --date-calcul 2020-12-31 --redis  # idem, et pousse les taux dans Redis (REDIS_URL)
```

Compte rendu affiché, par exemple :

```
etiquettes : 555719 lignes écrites
features_transactions : 555719 lignes écrites
taux_fraude_commercant : 693 lignes écrites
…
```

Options :

| Option | Rôle |
|---|---|
| `--date-calcul AAAA-MM-JJ` | la « nuit » du calcul (défaut : aujourd'hui). Une étiquette n'est utilisée que si elle a 30 jours à cette date. **Pour un rejeu de Sparkov, mettre le jour rejoué**, sinon les taux connaîtraient l'avenir. |
| `--jour AAAA-MM-JJ` | n'écrit que ce jour (les autres ne bougent pas) ; le calcul lit quand même tout le passé |
| `--tables features_transactions,…` | seulement certaines tables |
| `--racine dossier/` | Data Lake local au lieu du S3 (tests) |
| `--reference fichier.parquet` | autre base Sparkov préparée |
| `--redis` | remplace en bloc `{banque}:taux:commercant` et `{banque}:taux:categorie` dans Redis (`docs/redis_keys.md` § 3.3) |

Relancer ne crée jamais de doublon : chaque jour écrit remplace ce jour. Durée mesurée sur un volume Sparkov complet
(1,85 million de paiements dont 490 000 rejoués) : **~35 s et ~2,5 Go de mémoire**. Le DAG Airflow quotidien (M3-07)
lancera Silver → contrôles qualité → Gold → Redis.

## Règles appliquées

- **Heure jamais convertie** : 23 h dans Sparkov reste 23 h dans Gold.
- **Étiquette différée** : une fraude ne sert (taux, indicateurs, performance) que 30 jours après le paiement.
- **Pas de signalement = légitime** : un paiement absent de la base Sparkov (ex. transaction de test) a `is_fraud`
  vide dans `features_transactions`, et compte comme non frauduleux dans les taux, comme pour une banque.
- **Aucune donnée personnelle** : la carte n'apparaît que par `card_id` (HMAC), et seulement dans `features_transactions`.
- **`cout_total`** de `performance_modele_jour` = formule de `ml/metrics.py`, la même que la page Importer.

## Tests

`tests/test_batch_gold.py` (lancés aussi par la CI) : colonnes exactes du contrat, mêmes features que
`ml.features` (H8), heure non convertie, taux lissés et identiques à la feature, indicateurs et performance comparés
à `ml/metrics.py`, étiquette pas encore connue, paiement hors Sparkov, relance sans doublon, export Redis.
