# Mise en ligne (M2-13) : Kubernetes + Helm + HTTPS + déploiement GitHub Actions

Objectif : `https://<domaine>` (site), `https://api.<domaine>` (API), `https://auth.<domaine>` (Keycloak),
mis à jour **tout seul** à chaque fusion sur `main`.

| Pièce | Fichier |
|---|---|
| Images Docker | `deploy/docker/python.Dockerfile` (API + consommateurs), `deploy/docker/app.Dockerfile` (site) |
| Chart Helm | `deploy/helm/fraudguard/` (applis, stockages, Keycloak, Ingress HTTPS, NetworkPolicy) |
| Déploiement | `.github/workflows/deploiement.yml` |

Le workflow tourne déjà sur chaque pull request : il construit et démarre les deux images, et vérifie le chart
(`helm lint` + `kubeconform`). Il ne **déploie** que lorsque le cluster est configuré (étapes 1 à 4 ci-dessous).

## Ce qui est déployé

| Composant | Type | Exposé sur Internet ? |
|---|---|---|
| `app` (site Streamlit) | Deployment | oui : `https://<domaine>` |
| `api` (FastAPI, 2 réplicas) | Deployment | oui : `https://api.<domaine>` |
| `keycloak` (base PostgreSQL `keycloak`) | Deployment | oui : `https://auth.<domaine>` |
| consommateurs `score` (M2-04) et `alertes` (M4-04) | Deployment | non |
| PostgreSQL, Redis, MongoDB, Kafka, Schema Registry, MLflow, Neo4j | StatefulSet + volume | **non** (NetworkPolicy : même namespace seulement) |

Pas encore dans le chart (à ajouter par leurs auteurs, sur le même modèle) : Spark Streaming et SeaweedFS (M3),
Airflow (M3-07), Superset (M4-11), Debezium (M1-07, activer ensuite `consommateurs.cartesRedis.actif`).

Sécurité :
- nos conteneurs tournent sans droits (uid 10001, `allowPrivilegeEscalation: false`, toutes capacités retirées) ;
- les secrets ne sont jamais dans le dépôt : ils viennent des secrets GitHub ;
- HTTPS Let's Encrypt, avec redirection automatique de HTTP vers HTTPS ;
- l'API lit l'IP réelle dans `X-Forwarded-For`, car elle est derrière Traefik (audit, M2-10).

## Le serveur : il faut environ 16 Go de RAM

La pile complète (Kafka, Keycloak, Neo4j, MLflow, bases, API, site) demande environ **12 à 16 Go** de RAM.

| Option | Coût | Remarque |
|---|---|---|
| **Oracle Cloud « Always Free »**, VM ARM Ampere A1 (4 cœurs, 24 Go) | **0 €** | carte bancaire demandée pour vérifier l'identité, rien n'est débité ; images construites aussi en arm64 |
| Azure for Students | 100 $ de crédit, sans carte | une VM de 16 Go consomme le crédit en environ 1 mois |
| k3d sur un PC (16 Go) | 0 € | démo locale seulement : pas d'adresse publique ni de HTTPS Let's Encrypt |

**Domaine** : pas besoin d'en acheter un. `<IP>.sslip.io` pointe tout seul vers l'IP, par exemple
`fraudguard.203-0-113-7.sslip.io`, `api.fraudguard.203-0-113-7.sslip.io`… Let's Encrypt l'accepte.

## 1. Installer k3s sur la VM (une fois)

```bash
# Ouvrir les ports 80 et 443 dans le pare-feu du cloud (et 6443 pour GitHub Actions, voir étape 3)
curl -sfL https://get.k3s.io | sh -                      # Kubernetes + Traefik + volumes locaux
sudo kubectl get nodes                                    # le nœud doit être Ready
# cert-manager (certificats HTTPS)
sudo kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.16.2/cert-manager.yaml
```

## 2. Rendre les images lisibles par le cluster (une fois)

Après le premier passage du workflow sur `main` : GitHub → profil → **Packages** → `fraudguard-python` → *Package
settings* → **Change visibility → Public**. Faire de même pour `fraudguard-app`. Le code est déjà public, les images
ne contiennent aucun secret.

## 3. Donner l'accès au cluster à GitHub Actions

```bash
sudo cat /etc/rancher/k3s/k3s.yaml     # copier le contenu
```
Dans ce texte, remplacer `https://127.0.0.1:6443` par `https://<IP-publique>:6443`, puis le coller dans
GitHub → *Settings* → *Secrets and variables* → *Actions* → **New repository secret** `KUBECONFIG`.

## 4. Secrets et variables GitHub

*Settings → Secrets and variables → Actions* :

| Secret | Exemple de génération |
|---|---|
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MONGO_PASSWORD`, `NEO4J_PASSWORD`, `KEYCLOAK_ADMIN_PASSWORD` | `openssl rand -hex 16` (lettres et chiffres : pas de souci dans les URL) |
| `PGCRYPTO_KEY` | `openssl rand -hex 32` (**à garder** : sans elle, les identités chiffrées sont perdues) |
| `CARD_SALT` | `openssl rand -hex 16` (le même que celui du simulateur) |

| Variable (onglet *Variables*) | Valeur |
|---|---|
| `FRAUDGUARD_DOMAINE` | ex. `fraudguard.203-0-113-7.sslip.io` |
| `LETSENCRYPT_EMAIL` | une adresse de l'équipe |

Ensuite : *Actions → deploiement → Run workflow* (ou une fusion sur `main`). Le job « déployer » attend que tout soit
prêt (`--wait`), puis appelle `https://api.<domaine>/health`.

## 5. Après le premier déploiement (une fois)

```bash
NS="-n fraudguard"
# Clients de démonstration : depuis un poste qui a les CSV Sparkov, avec un tunnel vers PostgreSQL
kubectl $NS port-forward svc/postgres 5432:5432 &
POSTGRES_HOST=localhost POSTGRES_PASSWORD=<secret> PGCRYPTO_KEY=<secret> CARD_SALT=<secret> \
  python -m oltp.seed_clients data/fraudTrain.csv data/fraudTest.csv
# Fiches de cartes dans Redis (lues dans PostgreSQL, depuis le cluster)
kubectl $NS exec deploy/api -- python -m api.amorcer_redis --cartes
# Modèle de M5 dans le registre : depuis un poste, avec un tunnel vers MLflow
kubectl $NS port-forward svc/mlflow 5000:5000 &
MLFLOW_TRACKING_URI=http://localhost:5000 python -m ml.train   # puis python -m ml.seuils (M5-05)
kubectl $NS rollout restart deploy/api deploy/consommateur-score   # recharge le « champion »
```

Les utilisateurs de test du realm (`testeur`, `analyste`, `superviseur`, `admin-tech`) sont importés avec leurs mots
de passe de démonstration. **Les changer** dans la console `https://auth.<domaine>/admin` avant de partager le lien.

## Vérifier

```bash
kubectl -n fraudguard get pods                 # tout en Running / Ready
kubectl -n fraudguard get certificate          # fraudguard-tls : READY True
curl https://api.<domaine>/health              # {"statut":"ok", ...}
```

| Symptôme | Cause probable |
|---|---|
| `ImagePullBackOff` | images encore privées (étape 2) |
| certificat jamais `READY` | ports 80 et 443 fermés dans le pare-feu du cloud, ou cert-manager non installé |
| `/health` → `"modele_secours": true` | aucun modèle « champion » dans MLflow (étape 5) |
| connexion refusée par Keycloak (`redirect_uri`) | variable `FRAUDGUARD_DOMAINE` différente de l'adresse du site |
