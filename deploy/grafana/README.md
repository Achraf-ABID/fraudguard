# Supervision (M2-14) : Prometheus + Grafana

Un tableau Grafana, **« FraudGuard — supervision »**, répond à trois questions pendant la démo :

| Question | Panneau | Métrique (`api/metriques.py`) |
|---|---|---|
| L'API tient-elle l'objectif de latence ? | *Latence p95 de /score* (ligne rouge à 200 ms) | `fraudguard_requete_duree_secondes` |
| Combien de paiements décidons-nous ? | *Débit des décisions*, *Débit par source*, *Décisions par type* | `fraudguard_decisions_total` |
| Le consommateur suit-il le flux Kafka ? | *Retard Kafka* | `fraudguard_kafka_retard_messages` |

Il montre aussi le modèle servi (ou le passage en règles de secours), les erreurs 5xx et les services en ligne.

## Fichiers

| Fichier | Rôle |
|---|---|
| `tableaux/fraudguard.json` | le tableau (chargé au démarrage de Grafana, tableau d'accueil) |
| `provisioning/datasources/prometheus.yml` | source de données `http://prometheus:9090`, uid `prometheus` |
| `provisioning/dashboards/fraudguard.yml` | dit à Grafana de charger `tableaux/` |
| `prometheus.yml` | cibles de Prometheus en local (docker compose) |

Les mêmes fichiers servent en local et sur Kubernetes : le workflow de déploiement les met en ConfigMap,
et le chart (`deploy/helm/fraudguard/templates/supervision.yaml`) les monte dans Grafana.

## En local

```bash
# 1. l'API et, si Kafka tourne, le consommateur (métriques sur le port 9102)
uvicorn api.main:app --port 8000
python -m api.consumer
# 2. Prometheus + Grafana
docker compose -f deploy/compose/docker-compose.yml --profile supervision up -d prometheus grafana
```

- Grafana : http://localhost:3000 (lecture sans compte ; `admin` / `GRAFANA_ADMIN_PASSWORD`, par défaut `admin`)
- Prometheus : http://localhost:9090/targets (les cibles `api` et `consommateur-score` doivent être *UP*)
- Pour voir les courbes bouger : `locust -f tests/load/locustfile.py` (test de charge de M1-08)

## En ligne

`https://grafana.<domaine>` : lecture sans compte, `admin` avec le mot de passe `KEYCLOAK_ADMIN_PASSWORD`
pour modifier. Prometheus n'est **pas** exposé ; l'API refuse `/metrics` venu d'Internet (404).

## Modifier le tableau

1. Le modifier dans Grafana (en local, connecté en `admin`), puis *Share → Export → Save to file*.
2. Remplacer `tableaux/fraudguard.json` par le fichier exporté, en gardant `"uid": "fraudguard"`.
3. `pytest tests/test_supervision.py` : vérifie que chaque métrique utilisée existe bien dans l'API.
