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

---

# Contrat JSON Schema — document `alerte` (M4)

Fichier : [`alert.schema.json`](alert.schema.json). Il décrit **une alerte**, telle qu'elle est :
stockée dans MongoDB (collection `alerts`), renvoyée par `GET /alerts/{id}` (voir `docs/api.md` § 9)
et affichée sur la page **Alertes** du site.

Une alerte est créée quand le scoring répond `3ds` ou `refuser`. Un paiement accepté n'en crée pas.

| Champ | Type | Vient de | Rôle |
|---|---|---|---|
| `alert_id` | texte `a-<n>` | créé par M4 | identifiant de l'alerte |
| `tenant_id` | texte | message `decisions` | banque (isolation) |
| `transaction_id`, `card_id`, `event_time`, `amount`, `category`, `merchant` | | contrat Avro `transaction` | le paiement concerné |
| `decision` | `3ds` / `refuser` | `/score` | décision prise |
| `score` | 0 à 1 | `/score` | probabilité de fraude |
| `seuils` | objet | `/score` | seuils **au moment** de la décision |
| `raisons` | 1 à 4 objets | `/score` | raisons SHAP lisibles (`feature`, `impact`, `libelle`) |
| `model_version` | texte | `/score` | modèle utilisé |
| `statut` | `ouverte` / `confirmee` / `fausse_alerte` | site | état du traitement |
| `cree_le`, `traitee_le` | date ISO UTC | | création, traitement |
| `traitee_par`, `commentaire` | texte ou `null` | site | qui a traité, et pourquoi |
| `contexte_carte` | objet (facultatif) | Redis | profil de la carte à ce moment-là |
| `schema_version` | `1` | | version du contrat |

Règle vérifiée par le schéma : une alerte `ouverte` a `traitee_par` et `traitee_le` à `null` ;
une alerte traitée les a renseignés.

## Volontairement absents
- **Toute identité** (nom, adresse, date de naissance…) : `additionalProperties: false` refuse ces champs.
  La fiche client se consulte à part (`GET /clients/{id}`), avec motif et ligne d'audit.
- **`is_fraud`** : la vérité terrain n'est connue qu'après traitement (`statut`).

## Pourquoi 1 à 4 raisons ?
`/score` renvoie 3 raisons SHAP, plus `carte_sans_historique` si la carte est inconnue de Redis (4),
ou une seule raison `carte_bloquee` si la carte était déjà bloquée (1).

## Changer ce contrat
PR qui prévient Achraf (M2, API) et Karim (M5, raisons et score) : ils sont dans `CODEOWNERS`.
