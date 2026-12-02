# Service des alertes (M4-04)

Il lit les décisions de l'API dans Kafka et enregistre une **alerte** dans MongoDB
pour chaque paiement noté `3ds` ou `refuser`.

```
simulateur (M1) → transactions → API /score (M2-04) → decisions → ce service → MongoDB alerts → GET /alerts → page Alertes
```

## Lancer

Depuis la racine du dépôt, avec les services démarrés :

```bash
docker compose -f deploy/compose/docker-compose.yml up -d   # Kafka, Schema Registry, PostgreSQL, MongoDB
pip install -r alerts/requirements.txt
python -m alerts.consumer
```

Le consommateur de l'API (`python -m api.consumer`) et le simulateur (`python -m ingestion.simulator …`)
doivent tourner pour que des décisions arrivent.

## Ce qu'il fait

- Ignore les décisions `accepter`.
- Construit le document selon `contracts/alert.schema.json` : identifiant `a-<n>`, statut `ouverte`,
  `cree_le` en UTC, champs de traitement à `null`.
- **Une seule alerte par paiement** : index unique `(tenant_id, transaction_id)`. Si Kafka rejoue
  un message, il n'y a pas de doublon.
- Valide le message Kafka seulement après l'écriture dans MongoDB : si le service s'arrête,
  rien n'est perdu.
- Un message incomplet est ignoré avec un message clair dans le journal (aucune donnée client n'y est écrite).

## Ce que le message « decisions » doit contenir

`tenant_id`, `transaction_id`, `card_id`, `event_time`, `amount`, `category`, `merchant`,
`decision`, `score`, `seuils`, `raisons`, `model_version`. `contexte_carte` est facultatif.

## MongoDB

| Collection | Contenu |
|---|---|
| `alerts` | les alertes (index : un par paiement, par identifiant, file à traiter, par carte) |
| `compteurs` | le compteur qui numérote les alertes |

Le traitement d'une alerte (`PATCH /alerts/{id}`) est fait par l'API (M2).

## Tests

`pytest tests/test_alerts.py` : construction du document, conformité au contrat (si `jsonschema`
est installé), pas de doublon, décisions `accepter` ignorées, message incomplet.
