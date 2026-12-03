# Feast : mêmes features à l'entraînement et en production (M3-06)

Feast range les features de [`docs/features.md`](../docs/features.md) pour que l'entraînement (M5) et la production
lisent **les mêmes valeurs**. La tâche est terminée quand **l'écart entre les deux est vérifié** : c'est le rôle de
`features/ecart.py`.

| Vue Feast | Entités | Features | Source (Gold) |
|---|---|---|---|
| `profil_carte` | banque + carte (`tenant_id`, `card_id`) | 8 à 20 : tranche d'âge et historique de la carte | `gold/features_transactions` |
| `taux_marchand` | banque + commerçant (`merchant`) | 21 : `taux_fraude_commercant` | `gold/taux_fraude_commercant` |
| `taux_categorie` | banque + catégorie (`category`) | 22 : `taux_fraude_categorie` | `gold/taux_fraude_categorie` |

Les features 1 à 7 (montant, heure…) sont dans le message Kafka : elles n'ont pas besoin de Feast. Chaque vue est clé
par banque : une banque ne lit jamais les features d'une autre.

- Une ligne de `profil_carte` = l'état de la carte **juste avant** un paiement, horodaté à l'heure de ce paiement.
  Feast retrouve donc, pour n'importe quel paiement passé, exactement ce que le modèle voyait (jointure *point-in-time*).
- Les taux valent **à partir de minuit le jour de leur calcul**, comme dans Redis (`docs/redis_keys.md` § 3.3).

## Fichiers

| Fichier | Rôle |
|---|---|
| `feature_store.yaml` | configuration : stockage hors ligne en fichiers, en ligne en SQLite (local) |
| `definitions.py` | entités et vues de features |
| `preparer.py` | Gold → `features/data/*.parquet` (lus par Feast, jamais dans Git) |
| `ecart.py` | mesure de l'écart entraînement / production |

## Lancer (depuis la racine du dépôt)

Feast demande **Python 3.10 à 3.12**.

```bash
pip install -r ml/requirements.txt -r features/requirements.txt
python -m features.preparer          # lit Gold (S3), écrit features/data/
python -m features.ecart             # enregistre les vues, mesure l'écart sur 5 000 paiements
```

`features.ecart` enregistre les vues dans Feast (comme `feast apply`), puis vérifie deux choses :

1. **Hors ligne** : pour chaque paiement de l'échantillon, Feast reconstitue les features « à la date du paiement » ;
   on les compare à celles de l'entraînement (`gold/features_transactions`).
2. **En ligne** : après `materialize`, ce que Feast sert pour une carte = sa dernière valeur dans Gold.

Résultat obtenu sur le jeu de test :

```
Features de carte : écart max 0.000 % (seuil H8 : 0.1 %)
En ligne (Feast après materialize = dernière valeur dans Gold) : écart max 0.000 %
taux_fraude_commercant : … % de valeurs différentes (taux de la nuit au lieu du taux exact : attendu)
Écart entraînement / production : OK
```

Le programme renvoie le code 1 si les features de carte diffèrent de plus de 0,1 % (critère H8) : le DAG
quotidien (M3-07) pourra s'arrêter là. Options : `--n 20000` (taille de l'échantillon), `--rapport ecart.json`.

## Un écart connu, à décider avec M5 : les taux 21 et 22

Les taux ne sont **pas** calculés de la même façon des deux côtés :

- **entraînement** (`ml.features`) : taux exact à `heure du paiement - 30 jours` ;
- **production** (Redis, et donc Feast) : taux de **la dernière nuit**, calculé à `minuit - 30 jours`.

Les étiquettes arrivées entre minuit et l'heure du paiement manquent donc en production. `features.ecart` mesure cet
écart : sur le jeu de test, la plupart des valeurs diffèrent un peu (écart moyen de l'ordre de 0,002). Pour le
supprimer, M5 pourrait entraîner avec le taux de la nuit (celui que sert Feast) au lieu du taux exact. À décider
avec Karim (M5-04).

## Tests

`tests/test_features_feast.py` : fichiers préparés (colonnes, heure non convertie, taux valables à minuit,
référence), et un test de bout en bout avec Feast (hors ligne, en ligne, rapport, code de sortie). Le test Feast
est ignoré si Feast n'est pas installé (cas de la CI).

En production, le stockage en ligne peut passer de SQLite à Redis (`online_store: type: redis` dans
`feature_store.yaml`) ; l'API (M2-05) lit déjà ses features dans Redis selon `docs/redis_keys.md`.
