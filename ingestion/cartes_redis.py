"""Topic Kafka « oltp.banque.cartes » (Debezium) -> fiche de carte dans Redis (M1-07).

Chaque changement de la table `cartes` (blocage, déblocage, création) met à jour la fiche
`{banque}:carte:{card_id}` de docs/redis_keys.md (clé 1) : champs `statut` et `modifie_le`.
L'API (/score) refuse alors aussitôt les paiements d'une carte bloquée.

- Une carte supprimée de la base clients (effacement RGPD) : sa fiche est supprimée de Redis.
- Le premier démarrage de Debezium envoie l'état de toutes les cartes : Redis est aligné.
- L'offset Kafka n'est validé qu'après l'écriture dans Redis : une panne ne perd aucun changement.
  Rejouer un message réécrit la même valeur (sans effet).

Usage (Debezium lancé et connecteur enregistré, voir deploy/debezium/README.md) :
    python -m ingestion.cartes_redis
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime

from api.redis_etat import cle_carte

TOPIC = "oltp.banque.cartes"
STATUTS = ("active", "bloquee")


def millisecondes(valeur) -> int | None:
    """modifie_le de Debezium (texte ISO 8601, ou nombre en ms / µs) -> millisecondes."""
    if valeur is None:
        return None
    if isinstance(valeur, int | float):
        return int(valeur / 1000) if valeur > 10**14 else int(valeur)  # µs -> ms
    return int(datetime.fromisoformat(str(valeur).replace("Z", "+00:00")).timestamp() * 1000)


def lire(valeur: bytes | str | None) -> dict | None:
    if valeur is None:
        return None  # message vide (tombstone) : rien à faire
    return json.loads(valeur)


def traiter(r, changement: dict | None) -> tuple[str, int | None]:
    """Applique un changement de la table cartes à Redis.

    Renvoie (action, délai en ms entre le changement dans PostgreSQL et l'écriture dans Redis).
    Actions : « maj », « suppression », « ignore » (message vide ou invalide, jamais bloquant).
    """
    if not changement:
        return "ignore", None
    try:
        cle = cle_carte(changement.get("tenant_id") or "", changement.get("card_id") or "")
    except ValueError:
        return "ignore", None
    quand = changement.get("__source_ts_ms")
    delai = int(time.time() * 1000) - int(quand) if quand else None

    if str(changement.get("__deleted", "false")).lower() == "true" or changement.get("__op") == "d":
        r.delete(cle)
        return "suppression", delai
    statut = changement.get("statut")
    if statut not in STATUTS:
        return "ignore", None
    modifie_le = millisecondes(changement.get("modifie_le")) or (int(quand) if quand else None)
    valeurs = {"statut": statut}
    if modifie_le is not None:
        valeurs["modifie_le"] = str(modifie_le)
    r.hset(cle, mapping=valeurs)
    return "maj", delai


class Compteur:
    """Résumé affiché régulièrement : changements appliqués et délai p95."""

    def __init__(self, tous: int = 100) -> None:
        self.tous, self.actions, self.delais = tous, {}, []

    def ajouter(self, action: str, delai: int | None) -> str | None:
        self.actions[action] = self.actions.get(action, 0) + 1
        if delai is not None:
            self.delais.append(max(delai, 0))
        total = sum(self.actions.values())
        if total % self.tous:
            return None
        return self.resume()

    def resume(self) -> str:
        detail = ", ".join(f"{k} : {v}" for k, v in sorted(self.actions.items()))
        p95 = ""
        if self.delais:
            d = sorted(self.delais)
            p95 = f" — délai p95 {d[min(len(d) - 1, int(0.95 * len(d)))] / 1000:.1f} s"
        return f"{sum(self.actions.values())} changements ({detail}){p95}"


def boucle(consommateur, r, compteur: Compteur, arret=lambda: False, attente: float = 1.0) -> None:
    """Lit Kafka, écrit dans Redis, puis valide l'offset."""
    while not arret():
        msg = consommateur.poll(attente)
        if msg is None:
            continue
        if msg.error():
            print(f"Kafka : {msg.error()}", file=sys.stderr)
            continue
        try:
            changement = lire(msg.value())
        except (ValueError, UnicodeDecodeError):
            changement = None
        action, delai = traiter(r, changement)
        consommateur.commit(message=msg, asynchronous=False)
        if action == "maj" and changement:
            print(f"carte …{changement['card_id'][-6:]} ({changement['tenant_id']}) : {changement['statut']}"
                  + (f" en {delai / 1000:.1f} s" if delai is not None else ""))
        if (ligne := compteur.ajouter(action, delai)):
            print(ligne)


def main() -> int:  # pragma: no cover - nécessite Kafka et Redis
    from confluent_kafka import Consumer

    from api.redis_etat import EtatCartesRedis
    from ingestion.simulator import charger_env

    charger_env()
    r = EtatCartesRedis.depuis_url().r
    consommateur = Consumer({
        "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP", "localhost:9092"),
        "group.id": "fraudguard-cartes-redis",
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,  # offset validé après l'écriture dans Redis
    })
    consommateur.subscribe([TOPIC])
    print(f"En attente des changements de cartes sur {TOPIC} … (Ctrl + C pour arrêter)")
    compteur = Compteur()
    try:
        boucle(consommateur, r, compteur)
    except KeyboardInterrupt:
        print(compteur.resume())
    finally:
        consommateur.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
