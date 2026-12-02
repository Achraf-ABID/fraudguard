# Contrôles qualité de Silver (M3-08)

`quality/controles.py` vérifie la couche Silver avec **Great Expectations** avant de construire Gold.
Si un contrôle échoue, le programme s'arrête avec le **code 1** : le DAG Airflow quotidien (M3-07)
s'arrête alors, et le modèle n'est jamais réentraîné sur des données douteuses.

## Les contrôles

**`silver/transactions`**

| Contrôle | Pourquoi |
|---|---|
| au moins une transaction | une table vide signale un problème en amont |
| colonnes exactes, aucune identité | aucune colonne en trop : ni nom, ni adresse, ni `is_fraud` |
| champs principaux toujours remplis | `transaction_id`, `card_id`, `tenant_id`, `event_time`, `amount`, `category`, `merchant` |
| pas de doublon | un seul exemplaire par `tenant_id` + `transaction_id` |
| carte cachée (HMAC 64 caractères) | un vrai numéro de carte ne doit jamais arriver ici |
| banque au format `banque-demo` | contrat de l'API § 1.4 |
| montant, distance, population positifs ; latitude et longitude plausibles | valeurs impossibles |
| catégories Sparkov (99 % au moins) | une catégorie inconnue isolée est tolérée |

**`silver/decisions`** : au moins une décision, colonnes exactes, champs remplis, pas de doublon,
banque au bon format, décision parmi `accepter` / `3ds` / `refuser`, score entre 0 et 1.

## Lancer (depuis la racine du dépôt)

```bash
pip install -r quality/requirements.txt
python -m quality.controles                       # toutes les tables, tout Silver, dans S3
python -m quality.controles --jour 2019-01-02     # un seul jour
python -m quality.controles --rapport rapport.json
```

Exemple de compte rendu :

```
transactions : 30 lignes, 18/18 contrôles réussis
decisions : pas encore de données dans Silver, rien à contrôler
Qualité : OK
```

En cas de problème, chaque contrôle raté est listé avec le nombre de lignes en défaut,
puis `Qualité : ÉCHEC, la suite du traitement doit s'arrêter`.

Options : `--tables transactions` (une seule table), `--racine <dossier>` (lire un Silver local
au lieu de S3). Le S3 est lu avec les variables `S3_*` du `.env`.

## Tests

`tests/test_quality_controles.py` : Silver propre accepté ; doublon, vrai numéro de carte, montant
négatif, colonne d'identité, décision ou score invalides détectés ; filtre par jour ; code de sortie
0 ou 1. Les tests Great Expectations sont ignorés si la bibliothèque n'est pas installée (cas de la CI).
