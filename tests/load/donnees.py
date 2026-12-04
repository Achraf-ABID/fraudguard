"""Paiements envoyés par le test de charge (M1-08), et jeton de connexion.

Sans dépendance à Locust : testé par la CI (tests/test_charge.py).
"""

from __future__ import annotations

import csv
import itertools
import json
import os
import random
import urllib.parse
import urllib.request
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
CSV_PAR_DEFAUT = RACINE / "data" / "fraudTest.csv"  # période « rejeu », comme la démo
CATEGORIES = ("grocery_pos", "gas_transport", "shopping_net", "misc_net", "travel", "food_dining", "home")


def depuis_sparkov(chemin: Path, nombre: int, sel: str, tenant_id: str = "banque-demo") -> list[dict]:
    """Les `nombre` premiers paiements du CSV, transformés comme le simulateur (carte cachée, sans identité)."""
    from ingestion.transform import transformer

    with open(chemin, encoding="utf-8-sig", newline="") as f:
        lignes = itertools.islice(csv.DictReader(f), nombre)
        return [transformer({k.strip(): v for k, v in ligne.items() if k is not None}, sel, tenant_id)
                for ligne in lignes]


def synthetiques(nombre: int, graine: int = 0) -> list[dict]:
    """Paiements fictifs au format du contrat, si le CSV Sparkov n'est pas là (300 cartes, 50 commerçants)."""
    rng = random.Random(graine)
    debut = 1592697600000  # 21/06/2020, début du rejeu
    return [{
        "transaction_id": f"charge-{i}", "card_id": f"{rng.randrange(300):064x}", "tenant_id": "banque-demo",
        "event_time": debut + i * 60_000, "amount": round(rng.lognormvariate(3.5, 1.0), 2),
        "category": rng.choice(CATEGORIES), "merchant": f"fraud_Commercant {rng.randrange(50)}",
        "merch_lat": round(rng.uniform(25, 48), 4), "merch_long": round(rng.uniform(-120, -70), 4),
        "distance_km": round(rng.uniform(1, 150), 3), "city_pop": rng.randrange(500, 200_000), "schema_version": 1,
    } for i in range(nombre)]


def paiements(nombre: int | None = None) -> tuple[list[dict], str]:
    """Paiements du test et leur origine (« sparkov » ou « synthetiques »)."""
    nombre = nombre or int(os.getenv("FG_PAIEMENTS", "20000"))
    chemin = Path(os.getenv("FG_CSV", CSV_PAR_DEFAUT))
    if chemin.exists():
        return depuis_sparkov(chemin, nombre, os.getenv("CARD_SALT", "")), "sparkov"
    return synthetiques(nombre), "synthetiques"


def jeton_keycloak(url: str, utilisateur: str, mot_de_passe: str, realm: str = "fraudguard",
                   client: str = "fraudguard-app") -> str:
    """Jeton d'accès par mot de passe (comptes de test de deploy/keycloak, jamais en production)."""
    corps = urllib.parse.urlencode({"grant_type": "password", "client_id": client, "username": utilisateur,
                                    "password": mot_de_passe}).encode()
    req = urllib.request.Request(f"{url.rstrip('/')}/realms/{realm}/protocol/openid-connect/token", data=corps)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())["access_token"]


def jeton() -> str:
    """FG_JETON s'il est fourni, sinon un jeton Keycloak du compte testeur (FG_UTILISATEUR / FG_MOT_DE_PASSE)."""
    if os.getenv("FG_JETON"):
        return os.environ["FG_JETON"]
    return jeton_keycloak(os.getenv("KEYCLOAK_URL", "http://localhost:8080"), os.getenv("FG_UTILISATEUR", "testeur"),
                          os.getenv("FG_MOT_DE_PASSE", "testeur-demo"))
