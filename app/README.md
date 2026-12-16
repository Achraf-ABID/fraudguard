# Site web FraudGuard (M4)

Le site Streamlit des analystes : alertes, fiches clients, tests du modèle, réglages et RGPD.
Il ne parle qu'à l'API (`docs/api.md`) et ne fait **jamais** de masquage ni de contrôle de droits
lui-même : c'est l'API qui décide ce que chaque rôle voit.

## Lancer

Depuis la racine du dépôt, avec Python 3.11 :

```bash
pip install -r app/requirements.txt
```

**Mode démo** (données fictives, sans Keycloak ni API — pratique pour développer ou présenter) :

```bash
FRAUDGUARD_DEMO=1 python -m streamlit run app/main.py
```

**Mode normal** (Keycloak de M2-06 lancé, API sur `API_URL`) :

```bash
docker compose -f deploy/keycloak/docker-compose.yml --env-file .env up -d
python -m streamlit run app/main.py
```

Ouvrir http://localhost:8501 et se connecter avec un compte de test (voir `deploy/keycloak/README.md`).

## Brancher sur la vraie API (M4-03)

Les pages appellent l'API avec `app/client.py`, en suivant `docs/api.md`. Pour quitter le mode démo :

```bash
uvicorn api.main:app --port 8000          # l'API de M2 (avec Keycloak démarré)
FRAUDGUARD_DEMO=0 API_URL=http://localhost:8000 python -m streamlit run app/main.py
```

Disponible aujourd'hui côté API : `POST /score` (pages Tester et Scénarios). Les autres pages
affichent le message d'erreur de l'API tant que leur endpoint n'existe pas (M2-08, M2-12).
`tests/test_app_api_reelle.py` vérifie que la vraie réponse de `/score` a la forme lue par le site
et la même forme que le mode démo.

## Version de secours en ligne (M4-16)

Une copie du site, en mode démo, accessible par un simple lien (pour la soutenance si la plateforme
complète ne répond pas). Elle ne montre que les pages 1 à 4 : Tableau de bord, Tester un paiement,
Clients et Scénarios. Pas d'API, pas de Keycloak : uniquement des données inventées.

En local :

```bash
FRAUDGUARD_SECOURS=1 python -m streamlit run app/main.py
```

### Mettre en ligne sur Streamlit Community Cloud (gratuit)

1. Sur GitHub, faire un fork du dépôt sur son compte (bouton Fork). Streamlit Cloud déploie
   plus facilement depuis un dépôt dont on est propriétaire.
2. Aller sur https://share.streamlit.io et se connecter avec GitHub.
3. Create app → « Deploy a public app from GitHub » :
   - Repository : `<votre-compte>/fraudguard`, Branch : `main`
   - Main file path : `app/main.py`
   - App URL : par exemple `fraudguard-demo`
4. Advanced settings :
   - Python version : 3.12
   - Secrets :
     ```toml
     FRAUDGUARD_SECOURS = "1"
     ```
5. Deploy. Le site est en ligne au bout de 2 à 3 minutes, à l'adresse choisie.

Streamlit Cloud installe `app/requirements.txt` (le fichier à côté de `app/main.py`) et lit
`.streamlit/config.toml` (thème pastel). Les secrets de premier niveau deviennent des variables
d'environnement : c'est ainsi que `FRAUDGUARD_SECOURS` arrive dans `app/config.py`.

Pour mettre à jour : sur le fork GitHub, « Sync fork », puis l'application se relance toute seule.

## Les pages

La page **Indicateurs** (M4-11) est décrite dans [`dashboards/README.md`](../dashboards/README.md) : en démo elle calcule les
indicateurs sur les données fictives, avec la vraie plateforme elle ouvre le tableau de bord Superset.


| Page | Rôle minimum | Endpoints |
|---|---|---|
| Accueil | tous (admin compris) | `GET /stats/today` |
| Alertes | testeur (traiter : analyste) | `GET /alerts`, `GET/PATCH /alerts/{id}`, `POST /cards/{id}/block` |
| Clients | testeur (motif obligatoire pour l'analyste) | `GET /clients`, `/clients/{id}`, `/clients/{id}/transactions`, `/cards/{id}/profile` |
| Réseau | testeur | `GET /graph/{id}` |
| Tester un paiement | testeur | `POST /score` |
| Scénarios | testeur | `POST /score` |
| Importer un fichier | testeur | `POST /upload` (+ vérification locale `ingestion/validation.py`, M1-06) |
| Réglages des seuils | superviseur | `GET/PUT /config/thresholds` (simulation d'abord) |
| Journal d'audit | superviseur | `GET /audit` |
| RGPD | superviseur | `POST /rgpd/{id}/export`, `POST /rgpd/{id}/erase` |
| Supervision technique | tous (admin compris) | aucun : tableau Grafana de M2-14 intégré (`GRAFANA_URL`) |
| Guide de test | tous | aucun : affiche [`docs/guide-de-test.md`](../docs/guide-de-test.md) |
| À propos | tous | aucun |

Le menu n'affiche que les pages autorisées pour le rôle ; chaque page revérifie, et l'API aussi.

## Connexion (M4-02)

- Flux **code d'autorisation + PKCE** sur le client public `fraudguard-app` : le mot de passe est
  saisi sur la page Keycloak, jamais sur le site.
- Le jeton (5 min) est renouvelé automatiquement avec le `refresh_token`.
- **Déconnexion après 15 minutes sans action** (côté site et côté Keycloak).
- « Se déconnecter » ferme aussi la session Keycloak.
- Recharger la page (F5) démarre une nouvelle session Streamlit : il faut recliquer sur
  « Se connecter » (Keycloak ne redemande pas le mot de passe tant que sa session est active).

## Design

- **Palette pastel** (lavande, menthe, pêche, rose, ciel, beurre), police *Plus Jakarta Sans*, cartes arrondies.
- **Icônes : [Uicons by Flaticon](https://www.flaticon.com/uicons)**, chargées depuis le CDN jsDelivr
  (`@flaticon/flaticon-uicons@3.3.1`). La licence demande un lien d'attribution visible : il est en bas du menu.
  Pas d'emoji dans le site.
- Tout est centralisé dans `app/design.py` (couleurs, CSS, composants : en-tête, cartes de chiffres,
  pastilles, jauge de score, barres des raisons). Les pages n'ont pas de CSS à elles.
- Thème Streamlit de base dans `.streamlit/config.toml`.
- Un bandeau « Données fictives » est affiché en haut de chaque page (M4-02), en mode démo comme avec la vraie API.
- Le menu est dessiné à la main (`st.navigation(position="hidden")` + boutons) pour pouvoir y mettre les icônes Flaticon.

## Organisation du code

```
app/
├── main.py       point d'entrée : connexion, menu selon le rôle
├── config.py     variables d'environnement (API_URL, APP_URL, KEYCLOAK_*, FRAUDGUARD_DEMO, FRAUDGUARD_SECOURS)
├── navigation.py pages du menu, rôles, version de secours          (testé, sans Streamlit)
├── auth.py       PKCE, lecture du jeton, rôles, inactivité   (testé, sans Streamlit)
├── client.py     une méthode par endpoint de docs/api.md     (testé, sans Streamlit)
├── demo.py       fausse API en mémoire pour le mode démo     (testé, sans Streamlit)
├── ui.py         formats d'affichage (montants, dates…)      (testé, sans Streamlit)
├── design.py     palette, icônes Flaticon, CSS et composants
├── session.py    session Streamlit : connexion, jeton, erreurs
└── vues/         une page par fichier
```

Tests : `pytest tests/test_app_*.py`. Le mode démo vérifie aussi que ses alertes respectent
`contracts/alert.schema.json` (si `jsonschema` est installé).

## Variables (`.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `API_URL` | `http://localhost:8000` | adresse de l'API |
| `APP_URL` | `http://localhost:8501` | adresse du site (retour de Keycloak) |
| `KEYCLOAK_URL`, `KEYCLOAK_REALM` | comme l'API | Keycloak |
| `KEYCLOAK_APP_CLIENT` | `fraudguard-app` | client public du site |
| `FRAUDGUARD_DEMO` | `0` | `1` = mode démo |
| `FRAUDGUARD_SECOURS` | `0` | `1` = version de secours en ligne (mode démo, pages 1 à 4) |
