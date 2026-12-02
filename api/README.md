# API FraudGuard (M2)

Contrat complet : [`docs/api.md`](../docs/api.md). Ce dossier contient l'implémentation.

## État actuel (M2-04)

| Élément | Fichier | Statut |
|---|---|---|
| Vérification du jeton Keycloak, rôles | `auth.py` | ✅ (M2-06) |
| `GET /health`, `POST /score` | `main.py` | ✅ |
| Décision (seuils, carte bloquée, 3 raisons) | `decision.py` | ✅ |
| Modèle **provisoire à base de règles** (`regles-v0`) | `regles.py` | ✅ — remplacé par le modèle de M5 (M5-03) |
| État des cartes **en mémoire** | `cartes.py` | ✅ — remplacé par Redis (M2-05) |
| Consommateur Kafka `transactions` → `decisions` | `consumer.py` | ✅ |
| Format d'erreur unique | `erreurs.py` | ✅ |
| Autres endpoints (`/clients`, `/alerts`…) | — | M2-08, M2-12 |

## Lancer l'API

Depuis la racine du dépôt, avec Keycloak démarré (`deploy/keycloak`) :

```bash
pip install -r api/requirements.txt
uvicorn api.main:app --reload --port 8000
```

Documentation interactive : http://localhost:8000/docs

Tester avec un jeton (PowerShell) :

```powershell
$t = (Invoke-RestMethod -Method Post -Uri http://localhost:8080/realms/fraudguard/protocol/openid-connect/token -Body @{grant_type="password"; client_id="fraudguard-app"; username="testeur"; password="testeur-demo"}).access_token
$tx = '{"transaction_id":"t1","card_id":"carte-1","event_time":1764470000000,"amount":950,"category":"shopping_net","merchant":"Rippin","merch_lat":36.0,"merch_long":-82.0,"distance_km":420,"city_pop":3495}'
Invoke-RestMethod -Method Post -Uri http://localhost:8000/score -Headers @{Authorization="Bearer $t"} -ContentType "application/json" -Body $tx
```

## Lancer le consommateur Kafka

Avec les services de `deploy/compose` démarrés et le simulateur de M1 qui envoie des transactions :

```bash
python -m api.consumer
```

Il lit `transactions` (Avro), décide avec le même code que `/score`, publie le résultat en JSON
dans `decisions` (clé `card_id`) — avec en plus `amount`, `category`, `merchant` et `contexte_carte`
pour fabriquer l'alerte — et affiche la **latence p95** toutes les 1 000 transactions.
Les alertes (`3ds` et `refuser`) sont ensuite lues par M4-04.

## Le modèle provisoire

Score = 0,02 + somme des règles (plafonné à 0,99) :

| Règle | Impact |
|---|---|
| Montant ≥ 5× la moyenne de la carte (≥ 3× : 0,20) — sans historique : ≥ 1000 $ / 500 $ / 200 $ | 0,35 (0,30 / 0,20 / 0,08) |
| Paiement de nuit (22 h – 4 h UTC) | 0,20 |
| ≥ 3 paiements dans la dernière heure | 0,15 |
| Catégorie souvent fraudée (`shopping_net`, `misc_net`, `grocery_pos`) | 0,10 |
| Plus de 100 km du domicile | 0,10 |

Décision : `accepter` si score < `SEUIL_3DS` (0,50), `3ds` si < `SEUIL_REFUS` (0,85), sinon `refuser`.
Carte bloquée : `refuser` directement, sans modèle.

## Brancher le vrai modèle (M5)

Le modèle de M5 doit offrir la même interface que `ModeleRegles` :

```python
class ModeleLightGBM:
    version = "lightgbm-fraudguard@3"
    def evaluer(self, tx: Transaction, profil: dict | None) -> tuple[float, list[dict]]:
        ...  # score entre 0 et 1, raisons SHAP triées par impact décroissant
```

puis remplacer `app.state.modele = ModeleRegles()` dans `main.py` (et dans `consumer.py`).
