# Test de charge de `/score` avec Locust (M1-08)

**Terminé quand : 500 paiements par seconde tenus, p95 < 200 ms** (et moins de 1 % d'erreurs).

| Fichier | Rôle |
|---|---|
| `locustfile.py` | des « banques » virtuelles envoient des paiements à `POST /score`, chacune à débit constant |
| `donnees.py` | les paiements : `data/fraudTest.csv` (période « rejeu », transformée comme le simulateur, carte cachée) ou, à défaut, des paiements fictifs ; le jeton de connexion |
| `verifier.py` | verdict OK / ÉCHEC à partir des statistiques de Locust |
| `api_locale.py` | l'API en local avec une clé de test, pour mesurer sans Keycloak (**jamais en production**) |

Chaque utilisateur virtuel envoie `FG_DEBIT` paiements par seconde (défaut 10). Pour vérifier 500/s, on en
demande un peu plus (60 utilisateurs = 600/s demandés) : le verdict porte sur le débit **réellement tenu**.
Chaque paiement a un identifiant unique, et le résultat de `/score` est contrôlé (décision présente).

## Sur le déploiement (la vraie mesure, après M2-13)

```bash
pip install locust
export FG_UTILISATEUR=testeur FG_MOT_DE_PASSE=<mot de passe> KEYCLOAK_URL=https://auth.<domaine>
locust -f tests/load/locustfile.py --headless -u 60 -r 20 -t 3m \
       --host https://api.<domaine> --csv tests/load/resultats/charge
python -m tests.load.verifier tests/load/resultats/charge_stats.csv --rapport tests/load/resultats/charge.md
```

Le jeton est demandé à Keycloak avec le compte `testeur` (ou fourni directement : `FG_JETON=…`) ; il est renouvelé
s'il expire pendant le test. Lancer Locust **depuis une autre machine** que le cluster, sinon il prend le processeur
de l'API. Avec `CARD_SALT` (le même que l'équipe), les cartes de `fraudTest.csv` retrouvent leur historique dans Redis.

## En local, sans Keycloak

```bash
python -m tests.load.api_locale --port 8001 --processus 2        # terminal 1 : 2 copies de l'API, comme 2 réplicas
FG_JETON=$(cat tests/load/resultats/jeton.txt) \
  locust -f tests/load/locustfile.py --headless -u 60 -r 60 -t 90s \
         --host http://127.0.0.1:8001 --csv tests/load/resultats/charge   # terminal 2
python -m tests.load.verifier tests/load/resultats/charge_stats.csv
```

Avec `REDIS_URL=…` devant la première commande, l'API lit et écrit l'état des cartes dans Redis, comme en production.

## Premières mesures (4 décembre 2026, machine de développement : 2 processeurs partagés par tout)

Locust, l'API (2 processus) et Redis tournaient **sur la même machine à 2 processeurs**, avec le modèle à règles
(pas de modèle MLflow), 60 utilisateurs, 90 s :

| Configuration | Débit tenu | p95 | Erreurs | Verdict |
|---|---|---|---|---|
| API en mémoire, 1 processus | 373 /s | 170 ms | 0 % | ÉCHEC (débit) |
| API en mémoire, 2 processus | **548 /s** | **150 ms** | 0 % | **OK** |
| API + vrai Redis, 2 processus | 361 /s | 250 ms | 0 % | ÉCHEC (débit, p95) |

Lecture :
- le code de décision lui-même est rapide : **0,16 ms** par paiement pour `decider()` en mémoire, **0,09 ms** pour
  vérifier le jeton ; avec Redis, Achraf a mesuré 1,3 ms (p50) et 2,0 ms (p95) (PR n°27) ;
- avec Redis, la machine de test était saturée (Locust, 2 API et Redis sur 2 processeurs) : ce résultat ne dit
  pas grand-chose du déploiement, mais il montre que **le processeur sera le point à surveiller** ;
- dans `deploy/helm/fraudguard/values.yaml`, l'API a 2 réplicas qui demandent `cpu: 250m` chacun et chaque
  conteneur lance **un seul** processus uvicorn. Si la mesure sur le déploiement est trop juste : plus de réplicas,
  ou `--workers 2` dans `deploy/docker/python.Dockerfile` (à voir avec M2).

**M1-08 n'est terminée qu'avec la mesure sur le déploiement** (section 1), à noter dans ce tableau.

## Tests

`tests/test_charge.py` (CI) : paiements au format du contrat (et sans identité ni numéro de carte), lecture de
Sparkov, verdict OK / ÉCHEC pour chaque critère, fichier invalide, rapport Markdown, et API locale qui accepte le
jeton de test et refuse un faux jeton.
