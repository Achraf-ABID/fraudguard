# Mise en ligne (M2-13) : Kubernetes + Helm + HTTPS + déploiement GitHub Actions

Objectif : `https://<domaine>` (site), `https://api.<domaine>` (API), `https://auth.<domaine>` (Keycloak),
`https://grafana.<domaine>` (supervision, M2-14), mis à jour **tout seul** à chaque fusion sur `main`.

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
| `api` (FastAPI, 2 réplicas ; 1 sur le petit serveur ; 2 processus uvicorn par pod, `api.processus`) | Deployment | oui : `https://api.<domaine>` |
| `keycloak` (base PostgreSQL `keycloak`) | Deployment | oui : `https://auth.<domaine>` |
| consommateurs `score` (M2-04) et `alertes` (M4-04) | Deployment | non |
| `grafana` (tableaux de `deploy/grafana/`, lecture sans compte) | Deployment | oui : `https://grafana.<domaine>` |
| `prometheus` (lit `/metrics` de l'API et du consommateur, 7 jours) | Deployment + volume | **non** |
| PostgreSQL, Redis, MongoDB, Kafka, Schema Registry, MLflow, Neo4j | StatefulSet + volume | **non** (NetworkPolicy : même namespace seulement) |

Pas encore dans le chart (à ajouter par leurs auteurs, sur le même modèle) : Spark Streaming et SeaweedFS (M3),
Airflow (M3-07), Superset (M4-11), Debezium (M1-07, activer ensuite `consommateurs.cartesRedis.actif`).

Sécurité :
- nos conteneurs tournent sans droits (uid 10001, `allowPrivilegeEscalation: false`, toutes capacités retirées) ;
- les secrets ne sont jamais dans le dépôt : ils viennent des secrets GitHub ;
- HTTPS Let's Encrypt, avec redirection automatique de HTTP vers HTTPS ;
- l'API lit l'IP réelle dans `X-Forwarded-For`, car elle est derrière Traefik (audit, M2-10) ;
- `GET /metrics` répond 404 quand la requête passe par Traefik : seul Prometheus, dans le cluster, le lit.
  Le workflow le vérifie après chaque déploiement.

## Le serveur utilisé : Azure for Students (VM `fraudguard`, Belgium Central)

| Réglage | Valeur | Pourquoi |
|---|---|---|
| Région | **Belgium Central** | l'abonnement étudiant n'autorise que quelques régions (*Stratégie → Attributions → Allowed resource deployment regions*) ; France Central et Switzerland North n'ont aucune taille disponible pour ce compte |
| Taille | **Standard_E2as_v4** (2 vCPU, 16 Go, ≈ 0,14 $/h) | le quota étudiant est à 0 pour la famille EASv5, à 4 pour EASv4 (`az vm list-usage -l belgiumcentral`) |
| Disponibilité | aucune redondance d'infrastructure | une zone imposée rend les tailles indisponibles |
| Disque | SSD Standard 64 Go | les images et les volumes ne tiennent pas dans 30 Go |
| Ports (NSG) | 22, 80, 443, 6443 | `az vm open-port -g fraudguard -n fraudguard --port 80,443,6443 --priority 1010` |
| Profil Helm | variable `FRAUDGUARD_VALEURS=values-petit-serveur.yaml` | 2 cœurs |

**Arrêt** : l'arrêt automatique n'existe pas en Belgium Central. Après chaque séance : portail → VM → **Arrêter**
(statut « Arrêtée (désallouée) »). Un `shutdown` depuis Linux ne suffit pas : Azure continue de facturer. Allumée
en permanence, la VM consomme le crédit étudiant (100 $) en un mois environ. Au redémarrage l'IP publique peut
changer : mettre alors à jour `FRAUDGUARD_DOMAINE` et le secret `KUBECONFIG` (étape 3).

Ensuite : étapes 1 à 5 ci-dessous, avec l'utilisateur `azureuser` au lieu de `ubuntu` (pas de règle iptables à
ajouter sur Azure, le NSG suffit). Depuis Cloud Shell, la clé `.pem` se charge avec *Gérer les fichiers → Charger*.

## Autre serveur possible : Oracle Cloud « Always Free »

Depuis le 15 juin 2026, l'offre gratuite d'Oracle donne **2 OCPU et 12 Go** de RAM en ARM (Ampere A1), et non plus
4 OCPU et 24 Go comme l'indiquent encore beaucoup de tutoriels. Le profil `values-petit-serveur.yaml` est taillé pour
ça : environ 1,1 cœur demandé et 7,6 Go au maximum, ce qui laisse le reste à k3s et au système. La limite est vérifiée
par `tests/test_deploiement.py`. Les images sont construites aussi en arm64.

**Domaine** : pas besoin d'en acheter un. `<IP>.sslip.io` pointe tout seul vers l'IP, par exemple
`fraudguard.203-0-113-7.sslip.io`, `api.fraudguard.203-0-113-7.sslip.io`… Let's Encrypt l'accepte.

### 0. Créer la machine (console Oracle, une fois)

1. Créer le compte sur cloud.oracle.com/free. La carte bancaire sert seulement à vérifier l'identité. Choisir la
   **région d'origine** avec soin (ex. France Central, Paris) : les VM ARM gratuites ne s'y créent que là.
2. *Compute → Instances → Create instance* :
   - Image : **Ubuntu 24.04** ;
   - Shape : *Ampere* → `VM.Standard.A1.Flex`, **2 OCPU, 12 Go** (pas plus : au-delà, ce n'est plus gratuit) ;
   - Réseau : laisser créer le VCN, avec **« Assign a public IPv4 address »** ;
   - SSH : télécharger la clé privée proposée (à garder) ;
   - Boot volume : 100 Go (gratuit jusqu'à 200 Go au total).
3. Si Oracle répond **« Out of capacity »**, réessayer plus tard ou dans un autre « availability domain ». Le passage
   en « Pay As You Go » donne plus facilement de la place, mais tout ce qui dépasse 2 OCPU / 12 Go serait alors
   **facturé**.
4. Ouvrir les ports : *Networking → Virtual cloud networks → (le VCN) → Security Lists → Default* → *Add Ingress
   Rules* : TCP **80**, **443** et **6443** depuis `0.0.0.0/0`.

   Le port 6443 sert à GitHub Actions. Plus prudent : n'autoriser que les plages d'IP de GitHub, ou passer par un
   runner auto-hébergé sur la VM.
5. Sur la VM (`ssh -i <clé> ubuntu@<IP>`), Ubuntu chez Oracle bloque aussi ces ports avec iptables :
   ```bash
   sudo iptables -I INPUT 6 -p tcp -m multiport --dports 80,443,6443 -j ACCEPT
   sudo netfilter-persistent save
   ```

## 1. Installer k3s sur la VM (une fois)

```bash
# Ouvrir les ports 80 et 443 dans le pare-feu du cloud (et 6443 pour GitHub Actions, voir étape 3)
# --tls-san : le certificat de l'API Kubernetes doit aussi valoir pour l'IP publique (accès depuis GitHub Actions)
curl -sfL https://get.k3s.io | sh -s - --tls-san <IP-publique>   # Kubernetes + Traefik + volumes locaux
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
| `FRAUDGUARD_VALEURS` | `values-petit-serveur.yaml` (Oracle Always Free) |

Ensuite : *Actions → deploiement → Run workflow* (ou une fusion sur `main`). Le job « déployer » attend que tout soit
prêt (`--wait`), puis appelle `https://api.<domaine>/health`.

## 5. Après le premier déploiement : données de démonstration et modèle (un clic)

Prérequis : un jeton Kaggle dans le secret **`KAGGLE_API_TOKEN`** (kaggle.com → *Settings → API Tokens → Generate*,
collé directement dans GitHub). Puis **Actions → « amorçage » → Run workflow** (≈ 15 min ; `.github/workflows/amorcage.yml`) :

1. télécharge Sparkov depuis Kaggle (`kartik2112/fraud-detection`), mis en cache pour les fois suivantes ;
2. clients et cartes de démonstration dans PostgreSQL (`oltp.seed_clients`, sans doublon si on relance) ;
3. fiches de cartes et 30 derniers jours de paiements dans Redis (`api.amorcer_redis`) ;
4. entraîne le modèle, l'inscrit `champion` dans MLflow, puis les seuils (`ml.donnees`, `ml.train`, `ml.seuils`) ;
   les rapports sont joints au run (artefact `rapports-modele`) ;
5. redémarre l'API et le consommateur, puis vérifie que `/health` répond `"statut":"ok"` avec le modèle MLflow.

Tout passe par des tunnels `kubectl port-forward` depuis le runner : aucune base n'est ouverte sur Internet. Décocher
« modele » recharge seulement les données (le champion existant est gardé).

Les utilisateurs de test du realm (`testeur`, `analyste`, `superviseur`, `admin-tech`) sont importés avec leurs mots
de passe de démonstration. **Les changer** dans la console `https://auth.<domaine>/admin` avant de partager le lien.

## Vérifier : la recette automatique (M2-15)

**Actions → « recette » → Run workflow** (≈ 1 min ; aussi lancée seule après chaque déploiement réussi sur `main`).
`tests/recette/recette_en_ligne.py` joue chaque rôle sur le vrai serveur et vérifie 35 règles : HTTPS, Keycloak,
`/health`, `/metrics` fermé, Grafana, jetons et 401, masquage par rôle, motif obligatoire, audit (motif et IP réelle),
403 par rôle, seuils, RGPD, `/score` et sa latence. Rapport dans le résumé du run. **Rien n'est effacé ni modifié.**
Après un changement de mots de passe dans Keycloak : secrets `RECETTE_MDP_TESTEUR`, `RECETTE_MDP_ANALYSTE`,
`RECETTE_MDP_SUPERVISEUR`, `RECETTE_MDP_ADMIN` (sinon, ceux de démonstration du realm).

Dernier résultat (16/12/2026) : 33 réussies, 0 échec, 2 à surveiller (graphe Neo4j pas encore construit par le
batch M3-09 ; carte sans historique refusée par le modèle, voir M5).

## Vérifier à la main

```bash
kubectl -n fraudguard get pods                 # tout en Running / Ready
kubectl -n fraudguard get certificate          # fraudguard-tls : READY True
curl https://api.<domaine>/health              # {"statut":"ok", ...}
curl -o /dev/null -w '%{http_code}' https://api.<domaine>/metrics   # 404 : non exposé
```

Supervision : `https://grafana.<domaine>` ouvre directement le tableau « FraudGuard — supervision » (lecture sans
compte ; pour le modifier, `admin` avec le mot de passe `KEYCLOAK_ADMIN_PASSWORD`). Détails : `deploy/grafana/README.md`.

| Symptôme | Cause probable |
|---|---|
| run « déployer » vert mais rien sur le serveur, avertissement *Déploiement ignoré* | secret `KUBECONFIG` absent : il doit être dans *Settings → Secrets and variables → **Actions** → Repository secrets* (pas Codespaces, pas Dependabot) |
| `ImagePullBackOff` | images encore privées (étape 2) |
| certificat jamais `READY` | ports 80 et 443 fermés dans le pare-feu du cloud, ou cert-manager non installé |
| `/health` → `"modele_secours": true` | aucun modèle « champion » dans MLflow (étape 5) |
| `neo4j-0` en `CrashLoopBackOff`, journal *Unrecognized setting … PASSWORD* | une variable `NEO4J_*` inconnue passée au conteneur : l'image la lit comme un réglage (le chart utilise `FG_MOT_DE_PASSE_NEO4J`) |
| `mlflow-0` `OOMKilled` | processus « jobs » GenAI de MLflow 3 : `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false` (déjà dans le chart) |
| correction déployée mais le pod d'un StatefulSet garde l'ancienne version | Kubernetes ne remplace pas un pod de StatefulSet qui plante ; le workflow le supprime lui-même (étape « helm upgrade ») |
| audit : IP en `10.42.x` au lieu de celle de l'utilisateur | ServiceLB de k3s masque l'adresse source ; `deploy/k8s/traefik-ip-client.yaml` (`externalTrafficPolicy: Local`, appliqué par le workflow) |
| `helm upgrade` échoue | lire l'étape « Diagnostic » du run : pods, événements et journaux des pods en échec, sans secret |
| connexion refusée par Keycloak (`redirect_uri`) | variable `FRAUDGUARD_DOMAINE` différente de l'adresse du site |
