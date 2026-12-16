# Contrat de l'API FraudGuard (M2-02)

> Référence commune pour M2 (API), M4 (site web) et M5 (data science).
> Toute modification passe par une Pull Request qui prévient toute l'équipe.
> La documentation interactive est générée par FastAPI sur `/docs` (OpenAPI) ; en cas d'écart, **ce fichier fait foi** jusqu'à mise à jour.

## 1. Règles communes

### 1.1 Adresse et format
- Adresse locale : `http://localhost:8000` · en ligne : `https://fraudguard.<domaine>` (M2-13).
- Corps des requêtes et des réponses en **JSON UTF-8**, sauf `/upload` (fichier CSV) et `/metrics` (texte Prometheus).
- Dates : **ISO 8601 UTC** (`2026-11-30T14:05:00Z`) dans les réponses ; `event_time` reste en millisecondes, comme dans le contrat Avro.
- Montants : nombre décimal en dollars (comme Sparkov).

### 1.2 Authentification
- Chaque appel (sauf `/health` et `/metrics`) envoie `Authorization: Bearer <jeton Keycloak>`.
- Le jeton est vérifié par `api/auth.py` : signature, émetteur `…/realms/fraudguard`, audience `fraudguard-api`, expiration, `tenant_id` présent.
- Jeton absent, invalide ou expiré → **401**. Rôle insuffisant → **403**.

### 1.3 Rôles
| Rôle | Peut |
|---|---|
| `testeur` | tester, scénarios, import, lire alertes et indicateurs, fiches **masquées** |
| `analyste` | + traiter les alertes, bloquer une carte, fiches masquées **avec motif obligatoire** |
| `superviseur` | + fiches complètes, audit, RGPD, réglage des seuils |
| `admin` | supervision et comptes uniquement : **aucune donnée client** |

Hiérarchie : `testeur` < `analyste` < `superviseur`. `admin` est hors hiérarchie.
Dans les tableaux, « testeur+ » signifie testeur, analyste ou superviseur.

### 1.4 Isolation par banque
- Le `tenant_id` vient **uniquement du jeton**, jamais d'un paramètre.
- Chaque requête SQL, Redis, MongoDB et Neo4j est filtrée par ce `tenant_id`.
- Une ressource d'une autre banque renvoie **404** (et non 403) pour ne pas révéler son existence.
- Format des identifiants de banque : minuscules et tirets, ex. `banque-demo` (valeur des comptes de test Keycloak).

### 1.5 Masquage (fait par l'API, jamais par le site)
Une donnée non autorisée **ne quitte pas le serveur** : le champ est masqué ou vaut `null`.

| Champ | testeur | analyste | superviseur | admin |
|---|---|---|---|---|
| `nom`, `prenom` | `J. D***` | `J. D***` | complet | 403 |
| `adresse` | `null` | ville seulement | complète | 403 |
| `date_naissance` | tranche d'âge (`30-39`) | âge (`34 ans`) | complète | 403 |
| `metier` | `null` | `null` | visible | 403 |
| numéro de carte | `**** 1234` | `**** 1234` | `**** 1234` | 403 |
| transactions, alertes | visibles | visibles | visibles | 403 |

Le `card_id` (HMAC) n'est **jamais** le numéro de carte : il peut apparaître dans les réponses.

Règles d'application (M2-09, `api/masquage.py`) :
- **Fermé par défaut** : un rôle absent du tableau (admin, rôle inconnu) reçoit `403`, jamais une version « par défaut ».
- **Une seule source** : le tableau `TABLEAU` de `api/masquage.py` ; les tests vérifient chaque case du tableau ci-dessus.
- `ville` et `tranche_age` sont visibles par tous les rôles (au niveau de la fiche et des listes) : ce sont les seules
  informations de localisation et d'âge du testeur.
- Une donnée illisible (nom vide, date invalide) devient `null` : jamais une erreur 500 qui pourrait la recopier.
- Les réponses de `/clients…`, `/cards…` et `/upload` portent `Cache-Control: no-store` (pas de copie dans un cache).
- Les messages d'erreur et le journal de l'API ne recopient jamais une valeur reçue ni une donnée client.

### 1.6 Journal d'audit
**Toute consultation de données client crée une ligne** dans `audit_log` **avant** que la réponse parte
(`api/audit.py`, M2-10) : utilisateur, rôle, action, objet, identifiant de l'objet, client, motif, IP, date.
Si la ligne ne peut pas être écrite, la consultation est refusée (**503**) : pas de lecture sans trace.

| Action | Objet | Endpoint |
|---|---|---|
| `recherche_client` | `recherche` | `GET /clients?q=` (le texte cherché n'est **pas** gardé : ce peut être un nom) |
| `lecture_fiche` | `client` | `GET /clients/{id}` |
| `lecture_fiche` | `transactions` | `GET /clients/{id}/transactions` |
| `lecture_carte` | `carte` | `GET /cards/{id}/profile` |
| `lecture_reseau` | `reseau` (`client:102`, `marchand:…`) | `GET /graph/{id}` |
| `lecture_audit` | `audit` | `GET /audit` |
| `import_fichier` | `fichier` (nom du fichier) | `POST /upload` |
| `blocage_carte` | `carte` | `POST /cards/{id}/block` |
| `traitement_alerte` | `alerte` (motif = nouveau statut) | `PATCH /alerts/{id}` |
| `modification_seuils` | `seuils` (`0.45/0.9`, motif = anciens seuils) | `PUT /config/thresholds` |
| `export_rgpd`, `effacement_rgpd` | `client` | `POST /rgpd/{client_id}/…` |

- Pas de ligne pour un refus (400 motif manquant, 403, 404, 409) ni pour ce qui ne contient aucune donnée client :
  `/score`, `/stats/today`, `GET /alerts`, `GET /alerts/{id}`, `GET /config/thresholds`, la simulation des seuils.
  `tests/test_api_audit.py` oblige à classer toute nouvelle route : tracée ou non.
- L'IP est celle de l'appelant ; l'en-tête `X-Forwarded-For` n'est lu que derrière un proxy de confiance
  (`FRAUDGUARD_PROXY_CONFIANCE=1`, déploiement M2-13), sinon il pourrait être falsifié.
- Une ligne ne contient jamais de donnée personnelle : seulement des identifiants.
- Le journal est **en ajout seul** : la base refuse toute modification, suppression ou vidage (triggers de `oltp/schema.sql`).

### 1.7 Erreurs
Toutes les erreurs ont la même forme :
```json
{ "error": { "code": "carte_deja_bloquee", "message": "La carte est déjà bloquée.", "request_id": "b6f1…" } }
```

| Code HTTP | Quand |
|---|---|
| 400 | paramètre manquant ou incohérent (ex. motif absent pour un analyste) |
| 401 | jeton absent, invalide ou expiré |
| 403 | rôle insuffisant |
| 404 | ressource inconnue **ou d'une autre banque** |
| 409 | conflit d'état (carte déjà bloquée, alerte déjà traitée) |
| 413 | fichier trop gros |
| 422 | corps JSON non conforme (validation FastAPI) |
| 429 | limite de débit dépassée (en-tête `Retry-After`) |
| 500 | erreur inattendue (`erreur_interne`) : ni trace ni valeur reçue dans la réponse |
| 503 | modèle ou dépendance indisponible (Redis, PostgreSQL, MLflow) |

### 1.8 Pagination
Les listes acceptent `limit` (défaut 50, max 200) et `cursor` (opaque). Réponse :
```json
{ "items": [ … ], "next_cursor": "eyJpZCI6…" }
```
`next_cursor` vaut `null` sur la dernière page.

### 1.9 Limites de débit (valeurs de départ)
| Endpoint | Limite par utilisateur |
|---|---|
| `POST /score` | 60 / min (le flux Kafka n'est pas concerné) |
| `POST /upload` | 5 / min, fichier ≤ 20 Mo et ≤ 100 000 lignes |
| autres | 120 / min |

## 2. Liste des endpoints

| # | Méthode | Chemin | Rôle minimum | Page du site |
|---|---|---|---|---|
| 1 | POST | `/score` | testeur+ | Tester, Scénarios |
| 2 | GET | `/stats/today` | testeur+ **ou admin** | Accueil |
| 3 | GET | `/clients?q=` | testeur+ (masqué) | Clients |
| 4 | GET | `/clients/{id}` | testeur+ (masqué) | Clients |
| 5 | GET | `/clients/{id}/transactions` | testeur+ | Clients |
| 6 | GET | `/cards/{id}/profile` | testeur+ | Clients, Alertes |
| 7 | POST | `/cards/{id}/block` | analyste | Alertes |
| 8 | GET | `/alerts` | testeur+ | Alertes |
| 9 | GET | `/alerts/{id}` | testeur+ | Alertes |
| 10 | PATCH | `/alerts/{id}` | analyste | Alertes |
| 11 | POST | `/upload` | testeur+ | Importer |
| 12 | GET | `/graph/{id}` | testeur+ | Réseau |
| 13 | GET | `/audit` | superviseur | Audit |
| 14 | POST | `/rgpd/{client_id}/export` | superviseur | RGPD |
| 15 | POST | `/rgpd/{client_id}/erase` | superviseur | RGPD |
| 16 | GET | `/config/thresholds` | superviseur | Réglages |
| 17 | PUT | `/config/thresholds` | superviseur | Réglages |
| 18 | GET | `/health` | public | — |
| 19 | GET | `/metrics` | interne (non exposé) | Supervision (Grafana) |

## 3. Détail des endpoints

### 1. `POST /score` — décider pour une transaction
Entrée : les champs du contrat Avro `contracts/transaction.avsc` (même noms, mêmes types). `tenant_id` est **ignoré** s'il est fourni : c'est celui du jeton qui compte.
```json
{
  "transaction_id": "2da90c7d74bd46a0caf3777415b3ebd3",
  "card_id": "9f2c…e41",
  "event_time": 1764510000000,
  "amount": 42.5,
  "category": "grocery_pos",
  "merchant": "Rippin, Kub and Mann",
  "merch_lat": 36.01,
  "merch_long": -82.04,
  "distance_km": 12.3,
  "city_pop": 3495,
  "schema_version": 1
}
```
Sortie `200` :
```json
{
  "transaction_id": "2da90c7d74bd46a0caf3777415b3ebd3",
  "decision": "3ds",
  "score": 0.67,
  "seuils": { "seuil_3ds": 0.50, "seuil_refus": 0.85 },
  "raisons": [
    { "feature": "ratio_montant_moyenne_30j", "impact": 1.84, "libelle": "Montant 6.0× la moyenne de la carte" },
    { "feature": "heure", "impact": 0.92, "libelle": "Paiement à 3 h" },
    { "feature": "nb_tx_1h", "impact": 0.41, "libelle": "4 paiement(s) dans la dernière heure" }
  ],
  "model_version": "lightgbm-fraudguard@3",
  "latence_ms": 18
}
```
Règles :
- `decision` ∈ `accepter` (score < `seuil_3ds`), `3ds` (score < `seuil_refus`), `refuser` (sinon).
- Carte `bloquee` dans Redis → `refuser`, score `1.0`, raison unique `carte_bloquee`, sans appel au modèle.
- Carte inconnue de Redis → score calculé sans historique, raison `carte_sans_historique` ajoutée.
- Exactement **3 raisons** (SHAP), triées par impact décroissant, `libelle` lisible par un analyste.
- Modèle servi (M2-07, `api/modele_service.py`) : le LightGBM de M5, alias `champion` du registre MLflow
  (`MLFLOW_TRACKING_URI`). Avec le modèle, `impact` est une contribution SHAP en log-odds : positive, elle pousse vers
  la fraude ; négative, vers un paiement normal. Avec les règles provisoires, c'est un poids entre 0 et 1.
- Seuils par défaut (quand la banque n'en a pas réglé avec `PUT /config/thresholds`) : `SEUIL_3DS` / `SEUIL_REFUS`
  s'ils sont définis, sinon le **réglage choisi par le coût (M5-05)**, publié en étiquettes de la version du modèle
  dans MLflow (ex. 0,004 / 0,13), sinon 0,50 / 0,85. Les règles en secours gardent toujours 0,50 / 0,85.
- Si le modèle ne se charge pas au démarrage, l'API décide avec les **règles en secours** (`model_version`
  `regles-v0`) et `/health` passe en `degrade`.
- Objectif : **p95 < 200 ms**.
- Erreurs : `422` (champ manquant ou de mauvais type), `503` (modèle indisponible).
- Le même calcul est utilisé par le consommateur Kafka `transactions` → `decisions` (M2-04) : le message publié dans `decisions` contient cette réponse + `tenant_id` + `card_id`.

### 2. `GET /stats/today` — chiffres du jour
Agrégats uniquement, aucune donnée client (d'où l'accès admin).
```json
{ "date": "2026-11-30", "transactions": 48213, "alertes_ouvertes": 37, "taux_fraude": 0.0052, "latence_p95_ms": 41 }
```

### 3. `GET /clients?q=` — rechercher un client
Paramètres : `q` (nom, ville ou identifiant ; 2 caractères minimum), `limit`, `cursor`.
La recherche par nom compare sur la valeur déchiffrée **côté serveur** ; le résultat est masqué selon le rôle.
```json
{ "items": [ { "client_id": 102, "nom_affiche": "J. D***", "ville": "Lyon", "nb_cartes": 2, "niveau_risque": "moyen" } ], "next_cursor": null }
```

### 4. `GET /clients/{id}` — fiche client
Paramètre `motif` (numéro d'alerte, ex. `ALERTE-42`) : **obligatoire pour l'analyste** (sinon `400`), recommandé pour le superviseur. Crée une ligne d'audit.
Réponse (vue analyste) :
```json
{
  "client_id": 102,
  "identite": { "nom": "J. D***", "prenom": null, "adresse": "Lyon", "date_naissance": "34 ans", "metier": null },
  "ville": "Lyon",
  "tranche_age": "30-39",
  "cartes": [ { "card_id": "9f2c…e41", "numero": "**** 1234", "statut": "active" } ],
  "alertes_ouvertes": 1,
  "niveau_risque": "moyen"
}
```

### 5. `GET /clients/{id}/transactions` — historique
Paramètres : `limit`, `cursor`, `depuis`, `jusqua` (dates ISO). Chaque ligne : `transaction_id`, `card_id`, `event_time`, `amount`, `category`, `merchant`, `decision`, `score`, `alert_id` (ou `null`). Même règle de motif que la fiche.

### 6. `GET /cards/{id}/profile` — profil de la carte (Redis)
Calculé depuis Redis à l'instant du dernier paiement de la carte (`docs/redis_keys.md` § 3.2) :
```json
{ "card_id": "9f2c…e41", "statut": "active", "nb_tx_1h": 1, "nb_tx_24h": 6, "montant_moyen_30j": 54.2, "derniere_tx": "2026-11-30T13:58:12Z", "tranche_age": "30-39" }
```

### 7. `POST /cards/{id}/block` — bloquer une carte
Corps : `{ "motif": "ALERTE-42", "commentaire": "Fraude confirmée par le client" }` (`motif` obligatoire).
Effet : `cartes.statut = 'bloquee'` et `modifie_le = now()` dans PostgreSQL (une seule fois, même si deux analystes
cliquent en même temps) ; ligne d'audit ; la fiche Redis est mise à jour **tout de suite** (le paiement suivant est
refusé), puis Debezium (M1-07) écrit la même valeur. Le `commentaire` n'est pas conservé (il peut contenir des données
personnelles) : le motif suffit à l'audit.
Réponse `200` : `{ "card_id": "9f2c…e41", "statut": "bloquee", "bloquee_le": "…", "par": "analyste" }`.
Erreurs : `404` (carte inconnue ou autre banque), `409` (déjà bloquée).
Débloquer une carte sort du périmètre du POC (à discuter).

### 8. `GET /alerts` — file d'alertes
Paramètres : `statut` (`ouverte` par défaut, `confirmee`, `fausse_alerte`, `toutes`), `card_id`, `depuis` (date ISO de création), `limit`, `cursor`. Tri : score décroissant puis date.
Réponse : `{ "items": [ <alerte> ], "next_cursor": … }`, chaque alerte au format du § 9 (sans `tenant_id`).

### 9. `GET /alerts/{id}` — détail d'une alerte
Le document suit `contracts/alert.schema.json` (M4-01). Champs attendus au minimum :
```json
{
  "alert_id": "a-8812", "transaction_id": "2da9…ebd3", "card_id": "9f2c…e41",
  "decision": "3ds", "score": 0.67, "raisons": [ … ], "model_version": "lightgbm-fraudguard@3",
  "statut": "ouverte", "cree_le": "…", "traitee_par": null, "traitee_le": null, "commentaire": null,
  "contexte_carte": { "statut": "active", "nb_tx_24h": 6, "montant_moyen_30j": 54.2 }
}
```

### 10. `PATCH /alerts/{id}` — traiter une alerte
Corps : `{ "statut": "confirmee" | "fausse_alerte", "commentaire": "…" }`.
Bloquer la carte est un appel séparé (`POST /cards/{id}/block`), pour que chaque action ait sa ligne d'audit.
Rôle analyste ou superviseur. Réponse : l'alerte mise à jour (`traitee_par`, `traitee_le`, `commentaire`).
Erreurs : `404` (inconnue ou autre banque), `409` si l'alerte est déjà traitée (même par un autre analyste au même moment), `422` statut invalide.

### 11. `POST /upload` — importer un fichier Sparkov
`multipart/form-data`, champ `fichier` (CSV au format Sparkov). Les colonnes d'identité sont **ignorées** et jamais stockées.
```json
{
  "lignes": 1000, "rejetees": 0,
  "decisions": { "accepter": 962, "3ds": 31, "refuser": 7 },
  "metriques": {
    "matrice_confusion": { "vp": 5, "fp": 33, "fn": 1, "vn": 961 },
    "precision": 0.13, "rappel": 0.83, "montant_intercepte": 2481.6,
    "part_montant_intercepte": 0.97, "taux_alertes": 0.038, "taux_faux_positifs": 0.033, "cout_total": 455.4,
    "montant_fraude": 2560.0,
    "par_decision": {
      "accepter": { "fraudes": 1, "legitimes": 961, "montant_fraude": 78.4 },
      "3ds":      { "fraudes": 2, "legitimes": 29,  "montant_fraude": 1120.0 },
      "refuser":  { "fraudes": 3, "legitimes": 4,   "montant_fraude": 1361.6 }
    },
    "cout_trois_zones": 519.4
  }
}
```
`metriques` vaut `null` si la colonne `is_fraud` est absente. Calcul : `ml.metrics.metriques_decisions()` (M5-07).
Une **alerte** = `3ds` ou `refuser` ; `montant_intercepte` = montant des fraudes alertées. `cout_total` est la formule
du Livrable 1 (fraudes manquées + 5 × faux positifs + 3 × alertes, celle du Data Lake) ; `cout_trois_zones` est le coût
de M5-05, qui distingue le 3-D Secure (arrête 90 % des fraudes) du refus (`docs/hypotheses.md`).

Les paiements sont décidés **dans l'ordre chronologique**, avec les mêmes features et le même modèle que `/score` ;
l'historique de chaque carte se construit au fil du fichier. Le modèle de M5 note tout le fichier d'un coup
(`scores_lot`, mêmes scores que paiement par paiement) : 100 000 lignes en environ une minute. La tranche d'âge vient de `dob` (calculée en mémoire, jamais stockée)
et les taux de fraude des commerçants et catégories des tables du batch Gold (Redis, clés 3 et 4). Écart avec le
flux réel mesuré dans `ml/resultats/import.md` (`python -m ml.verifier_import`).

### 12. `GET /graph/{id}` — réseau autour d'un client ou d'un marchand
Identifiants de nœuds : `client:<client_id>` et `marchand:<id>`. Paramètres : `type` (`client` ou `marchand`), `profondeur` (1 ou 2, défaut 1), `limit` (défaut 100 nœuds).
```json
{ "noeuds": [ { "id": "client:102", "type": "client", "label": "J. D***", "risque": "moyen" } ],
  "liens": [ { "source": "client:102", "cible": "marchand:77", "type": "a_paye", "nb": 4 } ] }
```
Le chemin accepte `102` ou `client:102`, `fraud_Kirlin` ou `marchand:fraud_Kirlin`. `limit` borne le nombre de liens
par niveau (défaut 100, 500 au plus).
- Profondeur 1 : client → ses marchands ; marchand → ses clients. Profondeur 2 : en plus, les autres clients de ces
  marchands (départ client) ou les autres marchands de ces clients (départ marchand).
- `label` des clients masqué selon le rôle (`J. B***` sauf superviseur) ; `risque` d'un client = niveau d'après ses
  alertes ouvertes (comme `/clients`) ; `risque` d'un marchand = celui calculé par le batch (M3-09).
- Lu dans Neo4j (M3-09, `batch/GRAPHE.md`) : `404` si le nœud n'existe pas dans la banque du jeton, `503` si Neo4j ne
  répond pas. Chaque lecture crée une ligne d'audit (`lecture_reseau`).

### 13. `GET /audit` — journal d'audit
Paramètres : `utilisateur`, `action`, `client_id`, `depuis`, `jusqua` (dates ISO incluses), `limit`, `cursor`. Lecture seule, du plus récent au plus ancien, banque du jeton seulement.
Chaque ligne : `audit_id`, `utilisateur`, `role`, `action`, `objet`, `objet_id`, `client_id`, `motif`, `ip`, `fait_le`. Lire l'audit crée une ligne (`lecture_audit`).

### 14. `POST /rgpd/{client_id}/export` — droit d'accès
Superviseur. Crée une demande (`rgpd_demandes`, type `acces`, traitée) et renvoie **toutes** les données du client
en JSON, **en clair** (c'est sa propre demande) : identité déchiffrée, cartes, transactions (journal des décisions),
alertes (tous statuts). En-têtes `Content-Disposition: attachment; filename="rgpd-102.json"` et `Cache-Control: no-store`.
```json
{ "demande_id": 16, "genere_le": "…", "banque": "banque-demo",
  "client": { "client_id": 102, "prenom": "…", "nom": "…", "adresse": "…", "date_naissance": "…", "metier": "…", "ville": "…", "tranche_age": "…" },
  "cartes": [ { "card_id": "…", "numero": "**** 1234", "statut": "active" } ],
  "transactions": [ { "transaction_id": "…", "card_id": "…", "event_time": 0, "amount": 0, "category": "…", "merchant": "…", "decision": "…", "score": 0, "model_version": "…" } ],
  "alertes": [ <alerte du § 9> ], "conservation": "…" }
```
Audit : `export_rgpd`. `404` pour un client d'une autre banque.

### 15. `POST /rgpd/{client_id}/erase` — droit à l'effacement
Superviseur. Corps : `{ "motif": "Demande écrite du 30/11/2026" }` (obligatoire : `400` sinon). Réponse `202` :
```json
{ "demande_id": 17, "statut": "traitee",
  "effets": { "identite_supprimee": true, "cartes_dissociees": 2, "cles_redis_supprimees": 4, "commentaires_effaces": 1, "graphe": true },
  "conservation_legale": "transactions conservées anonymisées (obligation légale)" }
```
Ordre (`api/routes_rgpd.py`) :
1. ligne d'audit `effacement_rgpd` (si l'audit est en panne : `503`, rien n'est effacé) ;
2. **PostgreSQL, en une transaction** : demande `effacement` + suppression du client et de ses cartes. Après cette
   étape, plus rien ne relie un `card_id` (pseudonyme) à une personne ;
3. copies, chacune indépendante : Redis (fiche et historique des cartes), MongoDB (commentaires libres des analystes,
   qui peuvent nommer le client), Neo4j (nœud `Client`). Une copie en panne n'annule pas l'effacement : elle est listée
   dans `a_reprendre` (ex. `["neo4j"]`) ; l'export du graphe de la nuit la nettoie aussi.

Restent, **anonymes** : transactions, décisions et alertes (obligation légale), rattachées à un `card_id` qui ne
correspond plus à personne ; S3 (Silver, Gold) ne contient que des `card_id`. L'audit est conservé.
Un second effacement du même client renvoie `404`.

### 16. `GET /config/thresholds` — lire les seuils
```json
{ "seuil_3ds": 0.50, "seuil_refus": 0.85, "maj_le": "…", "maj_par": "superviseur", "model_version": "lightgbm-fraudguard@3" }
```
Seuils **par banque**, stockés dans Redis (`{banque}:config:seuils`, `docs/redis_keys.md`) : `/score`, le consommateur
Kafka et `/upload` les lisent à chaque décision. Tant qu'ils n'ont pas été réglés : valeurs par défaut de l'API
(`SEUIL_3DS`, `SEUIL_REFUS`), avec `maj_le` et `maj_par` à `null`.

### 17. `PUT /config/thresholds` — régler les seuils
Corps : `{ "seuil_3ds": 0.45, "seuil_refus": 0.90 }` avec `0 < seuil_3ds < seuil_refus ≤ 1`, sinon `400`.
Le changement s'applique au paiement suivant ; ligne d'audit `modification_seuils`.
Paramètre `simuler=true` : ne modifie rien (pas d'audit) et renvoie l'effet estimé sur les décisions des dernières 24 h.
Calcul de M5-09 (`ml.simulation.simuler_journal`) : pour chaque paiement, la vérité si on la connaît (alerte
`confirmee` = fraude, `fausse_alerte` = légitime), sinon la **probabilité de fraude** tirée du score, **calibrée** avec
le modèle (artefact `calibration.json`, écrit chaque nuit par `ml.seuils`) ; sans calibration, le score brut.
`cout_estime` = espérance du coût à trois zones de M5-05 ; `fraudes_manquees` = nombre **attendu** de fraudes acceptées.
Contrôle sur la période rejouée : `ml/resultats/simulation.md`.
```json
{ "simulation": true, "transactions": 2950, "avant": { "refus": 41, "3ds": 220, "fraudes_manquees": 0.9 }, "apres": { "refus": 28, "3ds": 260, "fraudes_manquees": 1.4 }, "cout_estime": { "avant": 3120.0, "apres": 2650.0 }, "verite_connue": 37, "methode": "score calibré" }
```

### 18. `GET /health` — santé
Public. `200` si l'API répond, avec l'état des dépendances :
```json
{ "statut": "ok", "dependances": { "modele": "lightgbm-fraudguard@3", "modele_source": "mlflow", "modele_secours": false, "redis": "ok" } }
```
`statut` vaut `degrade` si Redis est injoignable ou si le modèle tourne en secours (`modele_secours: true`).
`modele_source` : `mlflow`, `fichier` ou `regles`. L'état de Kafka (retard du consommateur) est suivi par
Prometheus et Grafana (M2-14, § 19), pas par `/health`.

### 19. `GET /metrics` — métriques Prometheus
Texte Prometheus, **non exposé** sur l'adresse publique : l'API répond 404 à toute requête qui porte
`X-Forwarded-For` (ajouté par Traefik) ; Prometheus le lit directement sur le pod. Hors du contrat OpenAPI.
Source : `api/metriques.py` ; tableaux : `deploy/grafana/`.

| Métrique | Type | Étiquettes |
|---|---|---|
| `fraudguard_requetes_total` | compteur | `methode`, `route` (modèle : `/clients/{client_id}`, jamais l'identifiant), `code` |
| `fraudguard_requete_duree_secondes` | histogramme (p50, p95, p99 dans Grafana) | `methode`, `route` |
| `fraudguard_decisions_total` | compteur | `source` (`api` ou `kafka`), `decision` |
| `fraudguard_decision_latence_secondes` | histogramme | `source` |
| `fraudguard_modele_info` | jauge (1) | `version`, `source`, `secours` |
| `fraudguard_kafka_retard_messages` | jauge | `groupe`, `topic`, `partition` (consommateur, port 9102) |

## 4. Webhook vers la banque (prévu, hors POC)
Une alerte peut être envoyée en `POST` vers une URL configurée par banque, avec le même document que `GET /alerts/{id}`, signé (`X-FraudGuard-Signature`, HMAC-SHA256).

## 5. Points ouverts
| Sujet | Qui | Statut |
|---|---|---|
| Format exact du document d'alerte | M4 (`contracts/alert.schema.json`) | à figer |
| Contenu du profil de carte | M2-03 + M5-02 | figé (`docs/redis_keys.md`) |
| Format de `tenant_id` (`banque-demo`) dans les données de test et le simulateur (`--tenant`) | M1 | à corriger |
| Motif obligatoire aussi pour le superviseur ? | équipe | à discuter |
| Déblocage d'une carte | équipe | hors POC pour l'instant |
| Colonnes `objet`, `objet_id`, `ip` de `audit_log` | M1 + M2-10 | fait (PR base clients) |
| Recherche par nom pour le testeur : taper un nom complet et voir « J. B*** » confirme qu'une personne est cliente. Chaque recherche est tracée (`recherche_client`, M2-10) ; reste à décider si on la réserve à l'analyste+ | équipe (M2, M4) | à discuter |

## 6. Où l'API lit ses données (M2-08)
| Donnée | Stockage | Écrit par |
|---|---|---|
| Clients, cartes (identités déchiffrées par pgcrypto dans la requête) | PostgreSQL `clients`, `cartes` | M1 (seed), API (blocage) |
| Journal d'audit | PostgreSQL `audit_log` | API |
| Historique des décisions (`/clients/{id}/transactions`, `/stats/today`) | MongoDB `decisions`, une ligne par transaction, clé unique (`tenant_id`, `transaction_id`) | consommateur Kafka et `POST /score` |
| Alertes ouvertes, `alert_id` d'une transaction | MongoDB `alerts` | M4 |

`/stats/today` compte les décisions prises aujourd'hui (champ `decide_le`, heure du serveur en UTC) : les dates Sparkov rejouées sont anciennes.
Sans `POSTGRES_HOST` ni `MONGO_URL`, l'API garde tout en mémoire (tests, démo).
