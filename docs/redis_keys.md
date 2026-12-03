# Plan des clés Redis (M2-03)

Responsable : M2 (Achraf). Relecteurs : M5 (Karim, features) et M3 (Manel, tables Gold).
Point de départ : la proposition de [`docs/features.md`](features.md) § 4, reprise et précisée ici.
Ce document fait foi pour le code de l'API (M2-05), Debezium (M1-07) et l'export des taux du batch (M3).

## 1. Rôle de Redis

Redis garde **l'état en ligne des cartes**. Il sert à `/score` et au consommateur Kafka pour :

- savoir si une carte est bloquée ;
- calculer les features 8 à 22 (`docs/features.md`) en quelques millisecondes (hypothèse **H5** : p95 < 50 ms).

Redis n'est **pas** une source de vérité :

| Donnée | Source de vérité |
|---|---|
| statut et tranche d'âge | PostgreSQL |
| historique des paiements | Silver (S3) |
| taux de fraude | Gold |

Si Redis est perdu, tout se reconstruit (§ 6).

## 2. Règles communes

1. **Une banque par préfixe.** Chaque clé commence par le `tenant_id` **du jeton** (`banque-demo:…`), jamais par une valeur
   venue du corps de la requête. Le code construit les clés avec une seule fonction (`api/redis_etat.py`, M2-05), qui refuse :
   - un `tenant_id` hors `^[a-z0-9-]{1,40}$` ;
   - un `card_id` contenant `:` ou de plus de 128 caractères.

   Cela empêche une clé fabriquée de déborder sur une autre banque.
2. **Aucune donnée personnelle directe.** On stocke :
   - `card_id`, qui est un HMAC et non le numéro de carte ;
   - la tranche d'âge ;
   - montant, catégorie et commerçant.

   Jamais de nom, d'adresse, de date de naissance ni de position.
3. **Les temps sont en millisecondes UTC**, comme `event_time` dans `contracts/transaction.avsc`.
   Les heures Sparkov sont l'heure locale du porteur, écrite telle quelle (`docs/donnees.md` § 5). Côté Python, on lit donc
   `pd.Timestamp(ms, unit="ms")`, sans fuseau. Attention, `pd.Timestamp(ms)` lirait des **nanosecondes**.
4. **Pas de clé sans fin de vie**, sauf la fiche de carte et les taux, qui sont rechargés (§ 6).

## 3. Les clés

| # | Clé | Type | Contenu | Écrite par | Lue par | Durée de vie |
|---|---|---|---|---|---|---|
| 1 | `{tenant}:carte:{card_id}` | hash | `statut` (`active` \| `bloquee`), `tranche_age` (`30-39`…), `modifie_le` (ms) | amorçage (§ 6), API après blocage (M2-10), Debezium (M1-07) | `/score`, `/cards/{id}/profile` | aucune |
| 2 | `{tenant}:carte:{card_id}:tx` | sorted set | un membre par paiement des 30 derniers jours (§ 3.1) | API, après chaque décision | `/score`, `/cards/{id}/profile` | `EXPIRE` 31 jours, renouvelé à chaque paiement |
| 3 | `{tenant}:taux:commercant` | hash | `commercant → taux_fraude_commercant` (texte, ex. `0.0071`) | export du batch Gold (M3), chaque nuit | `/score` | aucune (remplacée en bloc) |
| 4 | `{tenant}:taux:categorie` | hash | `categorie → taux_fraude_categorie` | export du batch Gold (M3), chaque nuit | `/score` | aucune (remplacée en bloc) |
| 5 | `{tenant}:config:seuils` | hash | `seuil_3ds`, `seuil_refus`, `maj_le`, `maj_par` | `PUT /config/thresholds` (M2-12) | `/score`, consommateur, `/upload` | aucune |

Pas de compteurs figés : `nb_tx_1h`, `nb_tx_24h`, `montant_moyen_30j` et les autres features se **calculent** à partir
de la clé 2. C'est la seule façon d'avoir des fenêtres glissantes exactes, égales au calcul hors ligne (**H8**).

### 3.1 Historique d'une carte (clé 2)

- **Score** : `event_time` en millisecondes. Une valeur comme 1,7 × 10¹² reste exacte dans le double de Redis, qui va jusqu'à 2⁵³.
- **Membre** : JSON compact, clés triées, sans espaces :
  ```json
  {"c":"grocery_pos","id":"0b242abb623afc578575680df30655b9","k":"fraud_Rippin, Kub and Mann","m":4.97}
  ```
  `id` (= `transaction_id`) rend chaque membre unique. Deux paiements identiques à la même milliseconde ne se confondent
  donc pas, et un message Kafka rejoué réécrit le même membre au lieu d'en créer un second.
- **Lecture pour un paiement `t`** : `ZRANGEBYSCORE clé (t-30j t`. On garde ensuite ce qui précède strictement le paiement
  dans l'ordre `(event_time, transaction_id)` de `ml/features.py`. Les paiements de la même milliseconde ne comptent que
  si leur `transaction_id` est plus petit. Le paiement courant n'est jamais inclus, même s'il est rejoué.
- **Écriture après la décision**, en une transaction (`MULTI`) :
  ```
  ZADD   clé t membre
  ZREMRANGEBYSCORE clé -inf t-30j           # t = event_time du paiement écrit
  ZREMRANGEBYRANK  clé 0 -1001              # garde-fou : 1 000 paiements au plus par carte
  EXPIRE clé 2678400                        # 31 jours
  ```
  Le nettoyage se fait par rapport au **temps du paiement écrit**, jamais à l'horloge du serveur. Ainsi, un rejeu des
  données Sparkov de 2019 garde bien ses 30 jours d'historique. Comme t ≤ dernier paiement, un paiement arrivé en retard
  ne retire jamais un paiement encore utile, et aucun script n'est nécessaire.
- **Ordre** : le topic `transactions` a `card_id` pour clé, donc les paiements d'une carte arrivent dans l'ordre à un seul
  consommateur. Un paiement en retard est lu correctement, car la lecture filtre par `event_time`.

### 3.2 Profil affiché (`GET /cards/{id}/profile`)

Il est calculé à partir des clés 1 et 2, **à l'instant du dernier paiement de la carte**, ce qui reste parlant pendant
un rejeu de données anciennes.

| Champ | Calcul |
|---|---|
| `statut`, `tranche_age` | clé 1 |
| `derniere_tx` | plus grand score de la clé 2, en ISO 8601 |
| `nb_tx_1h`, `nb_tx_24h` | nombre de paiements dans ]dernière − 1 h, dernière] et ]dernière − 24 h, dernière] |
| `montant_moyen_30j` | moyenne des montants de la clé 2 |

### 3.3 Taux de fraude (clés 3 et 4)

Le batch Gold recalcule les taux avec les étiquettes vieilles d'au moins 30 jours (`docs/features.md` § 2, n° 21 et 22).
Il les écrit **en bloc**, sans jamais laisser une table à moitié remplie :
```
DEL {tenant}:taux:commercant:nouveau
HSET {tenant}:taux:commercant:nouveau  m1 t1  m2 t2 …     # par paquets de 1 000
RENAME {tenant}:taux:commercant:nouveau {tenant}:taux:commercant
```
Un commerçant ou une catégorie absent prend la valeur a priori 0,005 (`ml.features.LISSAGE_P0`).

## 4. Calcul d'un paiement dans l'API (M2-05)

```python
historique = lire_historique(tenant, card_id, tx)           # clé 2, filtrée comme au § 3.1
profil = ProfilCarte(historique)                             # ml/features.py (M5-02)
valeurs = profil.features(tx_ms_converti, tranche_age=…,     # clé 1
                          taux_commercant=…, taux_categorie=…)  # clés 3 et 4 (HMGET)
decision = …                                                 # modèle (règles, puis M5-03)
enregistrer(tenant, card_id, tx)                             # clé 2, § 3.1
```

Il y a **2 allers-retours Redis par paiement**, grâce aux pipelines :
- une lecture des clés 1 à 5 ;
- une écriture de la clé 2.

Une carte bloquée est refusée sans appel au modèle, mais son paiement est quand même ajouté à l'historique, car c'est une
tentative réelle.

## 5. Panne de Redis

`/score` répond **503 `service_indisponible`** et `/health` indique `"redis": "indisponible"`. Sans Redis, l'API ne peut
pas savoir si une carte est bloquée : accepter par défaut laisserait passer une carte volée. C'est donc à la banque
d'appliquer sa règle de repli, hors POC. Le consommateur Kafka s'arrête sans valider l'offset et reprend au même message
au redémarrage. Aucun paiement n'est perdu.

## 6. Amorçage et reconstruction

| Clés | Comment | Qui |
|---|---|---|
| 1 (fiche de carte) | `python -m api.amorcer_redis --cartes` : lit `cartes` et `clients.tranche_age` dans PostgreSQL ; ensuite Debezium (M1-07) propage les changements de statut | M2-05, puis M1-07 |
| 2 (historique) | `python -m api.amorcer_redis --historique data/raw/fraudTrain.csv` : rejoue les 30 derniers jours de chaque carte (`docs/donnees.md` : les profils de départ viennent de `fraudTrain.csv`) | M2-05 |
| 3, 4 (taux) | export du batch Gold, chaque nuit, ou au démarrage (§ 3.3) | M3 |

## 7. Mémoire et configuration

- Environ 3 paiements par jour et par carte sur Sparkov. On a donc ~100 membres de ~110 octets par carte, soit ~15 Ko
  avec la structure Redis. 1 000 cartes de démonstration tiennent en ~15 Mo.
- Redis 7, service `redis` de `deploy/compose/docker-compose.yml` (M2-05) :
  - mot de passe `REDIS_PASSWORD` ;
  - port non exposé hors du réseau Docker en production ;
  - `appendonly yes` + `appendfsync everysec` ;
  - `maxmemory-policy noeviction`, pour qu'une carte ne soit jamais oubliée en silence.
- Variables d'environnement de l'API : `REDIS_URL` (ex. `redis://:motdepasse@localhost:6379/0`).

## 8. Points à valider

| Sujet | Qui |
|---|---|
| Membre JSON (`c`, `id`, `k`, `m`) et lecture point-in-time du § 3.1 conformes à `ml.features` | Karim |
| Format de l'export des taux (§ 3.3) depuis Gold | Manel |
| Debezium écrit `statut` et `modifie_le` dans la clé 1 | Elyas (M1-07) |
