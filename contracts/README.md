# Contrat Avro — message `transaction` (M1)

Ce fichier décrit **les cases que doit avoir chaque paiement** envoyé dans le topic Kafka `transactions`.
Le Schema Registry refuse tout message qui ne respecte pas ce contrat.

| Champ | Type | Origine Sparkov | Rôle |
|---|---|---|---|
| `transaction_id` | texte | `trans_num` | identifiant unique du paiement |
| `card_id` | texte | `cc_num` haché | carte cachée (HMAC-SHA256 + sel secret), clé Kafka |
| `tenant_id` | texte | ajouté | banque, pour isoler les données |
| `event_time` | date (ms) | `unix_time` / `trans_date_trans_time` | moment du paiement |
| `amount` | nombre | `amt` | montant |
| `category` | texte | `category` | type de commerce |
| `merchant` | texte | `merchant` | commerçant |
| `merch_lat`, `merch_long` | nombres | idem | position du commerçant |
| `distance_km` | nombre | calculé depuis `lat`/`long` | distance client–commerçant |
| `city_pop` | entier | `city_pop` | taille de la ville du client |
| `schema_version` | entier | ajouté | version du contrat (1) |

## Volontairement absents
- **Nom, prénom, adresse, date de naissance, métier** : Kafka ne voit jamais d'identité.
- **Position exacte du client** (`lat`, `long`) : remplacée par `distance_km`.
- **`is_fraud`** : au moment du paiement, la banque ne sait pas encore si c'est une fraude.

## Changer ce contrat
Toute modification passe par une Pull Request qui prévient **toute l'équipe** (Achraf M2 et Manel M3 en priorité).
Ajouter un champ ? Lui donner une valeur `default`, sinon le Schema Registry refusera la nouvelle version.
