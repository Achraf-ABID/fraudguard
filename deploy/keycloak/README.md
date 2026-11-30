# Keycloak — connexion et rôles (M2-06)

## Ce qui est configuré

| Élément | Valeur |
| --- | --- |
| Realm | `fraudguard` |
| Rôles | `testeur`, `analyste`, `superviseur`, `admin` |
| Client API | `fraudguard-api` (audience des jetons) |
| Client site | `fraudguard-app` (public, PKCE, `http://localhost:8501`) |
| Claim `tenant_id` | attribut utilisateur, ajouté au jeton (isolation par banque) |
| Session | jeton valable 5 min, session coupée après 15 min d'inactivité |

Hiérarchie dans l'API (`api/auth.py`) : `testeur` < `analyste` < `superviseur`.
`admin` est à part : supervision et comptes, **aucun accès aux données clients**.

## Lancer

```bash
cp .env.example .env    # renseigner KEYCLOAK_ADMIN_PASSWORD
docker compose -f deploy/keycloak/docker-compose.yml --env-file .env up -d
```

Console d'administration : http://localhost:8080 (identifiants du `.env`).

## Comptes de test (données fictives, local uniquement)

| Utilisateur | Mot de passe | Rôle |
| --- | --- | --- |
| `testeur` | `testeur-demo` | testeur |
| `analyste` | `analyste-demo` | analyste |
| `superviseur` | `superviseur-demo` | superviseur |
| `admin-tech` | `admin-demo` | admin |

À changer avant toute mise en ligne (M2-13) : les mots de passe passeront dans les secrets Kubernetes.

## Vérifier qu'un jeton contient les bons claims

```bash
TOKEN=$(curl -s -X POST http://localhost:8080/realms/fraudguard/protocol/openid-connect/token \
  -d grant_type=password -d client_id=fraudguard-app \
  -d username=analyste -d password=analyste-demo | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

python -c "import jwt,sys;print(jwt.decode(sys.argv[1],options={'verify_signature':False}))" "$TOKEN"
```

Attendu : `aud` contient `fraudguard-api`, `realm_access.roles` contient `analyste`, `tenant_id` = `banque-demo`.

## Utiliser dans l'API

```python
from typing import Annotated
from fastapi import Depends
from api.auth import User, require_role

Analyste = Annotated[User, Depends(require_role("analyste"))]

@app.post("/cards/{card_id}/block")
def block(card_id: str, user: Analyste):
    ...  # user.tenant_id sert à filtrer les données de la banque
```
