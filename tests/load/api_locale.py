"""L'API de FraudGuard en local, avec une clé de test, pour mesurer la charge sans Keycloak (M1-08).

POUR LES MESURES SEULEMENT, jamais en production : une clé est créée au démarrage et le jeton est écrit
en clair dans un fichier. Sans variables POSTGRES_* / REDIS_URL / MONGO_URL, l'API garde tout en mémoire ;
avec REDIS_URL, elle lit et écrit l'état des cartes dans Redis, comme en production.

    python -m tests.load.api_locale --port 8001 --processus 2     # écrit tests/load/resultats/jeton.txt
    FG_JETON=$(cat tests/load/resultats/jeton.txt) locust -f tests/load/locustfile.py --host http://localhost:8001 …

--processus N lance N copies de l'API (comme les réplicas du déploiement), qui partagent la même clé de test.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

RESULTATS = Path(__file__).resolve().parent / "resultats"
VARIABLE_CLE = "FG_CLE_DE_TEST"  # fichier PEM de la clé de test, lu par chaque processus de l'API


def creer_cle(chemin: Path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    return cle


def lire_cle(chemin: Path):
    from cryptography.hazmat.primitives import serialization

    return serialization.load_pem_private_key(chemin.read_bytes(), password=None)


def jeton_de_test(cle, duree_s: int = 3 * 3600, tenant: str = "banque-demo") -> str:
    """Jeton « testeur » signé par la clé de test, valable `duree_s` secondes."""
    import jwt

    from api import auth

    maintenant = int(time.time())
    return jwt.encode(
        {"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": "charge", "preferred_username": "test-de-charge",
         "iat": maintenant, "exp": maintenant + duree_s, "realm_access": {"roles": ["testeur"]},
         "tenant_id": tenant},
        cle, algorithm="RS256",
    )


def brancher_cle(cle) -> None:
    """L'API vérifie les jetons avec la clé de test au lieu de Keycloak."""
    from api import auth

    auth._signing_key = lambda _jeton: cle.public_key()


def preparer(duree_s: int = 3 * 3600, tenant: str = "banque-demo") -> str:
    """Pour un seul processus (tests) : branche une nouvelle clé et renvoie un jeton."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    brancher_cle(cle)
    return jeton_de_test(cle, duree_s, tenant)


def application():
    """Fabrique appelée par chaque processus de uvicorn : l'API, avec la clé de test du fichier FG_CLE_DE_TEST."""
    brancher_cle(lire_cle(Path(os.environ[VARIABLE_CLE])))
    from api.main import app

    return app


def main(argv=None) -> int:  # pragma: no cover - lance un serveur
    import uvicorn

    p = argparse.ArgumentParser(description="API locale pour le test de charge (jamais en production)")
    p.add_argument("--port", type=int, default=8001)
    p.add_argument("--processus", type=int, default=1, help="copies de l'API (défaut : 1)")
    p.add_argument("--jeton", type=Path, default=RESULTATS / "jeton.txt")
    args = p.parse_args(argv)

    chemin_cle = args.jeton.parent / "cle_de_test.pem"
    cle = creer_cle(chemin_cle)
    args.jeton.write_text(jeton_de_test(cle), encoding="utf-8")
    os.environ[VARIABLE_CLE] = str(chemin_cle)
    print(f"Jeton de test écrit dans {args.jeton} (valable 3 h) ; {args.processus} processus sur le port {args.port}")
    uvicorn.run("tests.load.api_locale:application", factory=True, host="127.0.0.1", port=args.port,
                workers=args.processus, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
