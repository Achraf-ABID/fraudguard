"""Transforme une ligne Sparkov en message conforme à contracts/transaction.avsc.

Ce module ne dépend d'aucune bibliothèque externe : il est testé seul en CI.
Règles :
- cc_num devient card_id = HMAC-SHA256(cc_num, CARD_SALT), jamais en clair ;
- nom, prénom, sexe, adresse, ville, date de naissance, métier sont supprimés ;
- la position du client (lat, long) est remplacée par distance_km ;
- is_fraud est retiré (la banque ne le connaît pas au moment du paiement).
"""

import hashlib
import hmac
import math
from datetime import datetime, timezone

SCHEMA_VERSION = 1
FORMAT_DATE = "%Y-%m-%d %H:%M:%S"

# Colonnes Sparkov dont le simulateur a besoin
COLONNES_REQUISES = (
    "trans_date_trans_time",
    "cc_num",
    "merchant",
    "category",
    "amt",
    "lat",
    "long",
    "city_pop",
    "trans_num",
    "merch_lat",
    "merch_long",
)


def card_id(cc_num: str, sel: str) -> str:
    """Numéro de carte caché : même entrée et même sel donnent toujours le même code."""
    if not sel:
        raise ValueError("CARD_SALT est vide : renseigne-le dans le fichier .env")
    return hmac.new(sel.encode(), str(cc_num).strip().encode(), hashlib.sha256).hexdigest()


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance à vol d'oiseau entre deux points (formule de haversine)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 3)


def event_time_ms(texte: str) -> int:
    """'2019-01-01 00:00:18' (heure UTC) -> millisecondes depuis 1970."""
    dt = datetime.strptime(texte.strip(), FORMAT_DATE).replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def transformer(ligne: dict, sel: str, tenant_id: str) -> dict:
    """Une ligne du CSV Sparkov -> un message Transaction (dictionnaire)."""
    manquantes = [c for c in COLONNES_REQUISES if c not in ligne]
    if manquantes:
        raise KeyError(f"colonnes Sparkov manquantes : {', '.join(manquantes)}")
    return {
        "transaction_id": ligne["trans_num"],
        "card_id": card_id(ligne["cc_num"], sel),
        "tenant_id": tenant_id,
        "event_time": event_time_ms(ligne["trans_date_trans_time"]),
        "amount": float(ligne["amt"]),
        "category": ligne["category"],
        "merchant": ligne["merchant"],
        "merch_lat": float(ligne["merch_lat"]),
        "merch_long": float(ligne["merch_long"]),
        "distance_km": distance_km(
            float(ligne["lat"]),
            float(ligne["long"]),
            float(ligne["merch_lat"]),
            float(ligne["merch_long"]),
        ),
        "city_pop": int(ligne["city_pop"]),
        "schema_version": SCHEMA_VERSION,
    }
