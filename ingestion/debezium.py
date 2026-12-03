"""Connecteur Debezium : table `cartes` de la base clients -> Kafka « oltp.banque.cartes » (M1-07).

Debezium lit le journal de PostgreSQL (wal_level=logical, deploy/compose) et publie chaque
changement de la table `cartes` dans Kafka : création, blocage, déblocage, suppression (RGPD).
Le programme ingestion.cartes_redis recopie ensuite le statut dans Redis pour l'API.

Minimisation (RGPD) : seules les colonnes utiles partent dans Kafka : card_id (code caché),
tenant_id, statut, modifie_le. Ni client_id, ni les 4 derniers chiffres.

Usage (Debezium lancé, voir deploy/debezium/README.md) :
    python -m ingestion.debezium            # prépare la table et enregistre le connecteur
    python -m ingestion.debezium --etat     # affiche l'état du connecteur
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

NOM = "fraudguard-cartes"
TOPIC = "oltp.banque.cartes"
COLONNES = ("card_id", "tenant_id", "statut", "modifie_le")


def config_connecteur(env: dict | None = None) -> dict:
    """Configuration du connecteur PostgreSQL de Debezium (les secrets viennent du .env)."""
    env = os.environ if env is None else env
    return {
        "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
        "plugin.name": "pgoutput",
        # vu depuis le conteneur Debezium : le service « postgres » du docker compose
        "database.hostname": env.get("DEBEZIUM_PG_HOST", "postgres"),
        "database.port": env.get("DEBEZIUM_PG_PORT", "5432"),
        "database.user": env.get("POSTGRES_USER", "fraudguard"),
        "database.password": env.get("POSTGRES_PASSWORD", ""),
        "database.dbname": env.get("POSTGRES_DB", "fraudguard"),
        "topic.prefix": "oltp",
        "table.include.list": "public.cartes",
        "column.include.list": ",".join(f"public.cartes.{c}" for c in COLONNES),
        "publication.name": "fraudguard_cartes",
        "publication.autocreate.mode": "filtered",
        "slot.name": "fraudguard_cartes",
        "snapshot.mode": "initial",  # au premier démarrage : envoie l'état de toutes les cartes
        "key.converter": "org.apache.kafka.connect.json.JsonConverter",
        "key.converter.schemas.enable": "false",
        "value.converter": "org.apache.kafka.connect.json.JsonConverter",
        "value.converter.schemas.enable": "false",
        # message simple : la ligne après le changement, plus l'opération et l'heure du changement
        "transforms": "unwrap,route",
        "transforms.unwrap.type": "io.debezium.transforms.ExtractNewRecordState",
        "transforms.unwrap.delete.tombstone.handling.mode": "rewrite",
        "transforms.unwrap.add.fields": "op,source.ts_ms",
        # oltp.public.cartes -> oltp.banque.cartes (nom du topic dans la fiche M1-07)
        "transforms.route.type": "org.apache.kafka.connect.transforms.RegexRouter",
        "transforms.route.regex": "oltp\\.public\\.(.*)",
        "transforms.route.replacement": "oltp.banque.$1",
    }


# Sans REPLICA IDENTITY FULL, une suppression n'enverrait que la clé (card_id), sans la banque
SQL_PREPARER = "ALTER TABLE cartes REPLICA IDENTITY FULL"


def preparer_table(dsn: str) -> None:
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(SQL_PREPARER)


def _requete(methode: str, url: str, corps: dict | None = None) -> dict:
    donnees = json.dumps(corps).encode() if corps is not None else None
    req = urllib.request.Request(url, data=donnees, method=methode, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        texte = r.read().decode()
    return json.loads(texte) if texte else {}


def enregistrer(url_connect: str, config: dict, nom: str = NOM) -> dict:
    """Crée ou met à jour le connecteur (PUT : relancer ne crée pas de doublon)."""
    return _requete("PUT", f"{url_connect.rstrip('/')}/connectors/{nom}/config", config)


def etat(url_connect: str, nom: str = NOM) -> dict:
    return _requete("GET", f"{url_connect.rstrip('/')}/connectors/{nom}/status")


def main(argv=None) -> int:
    from ingestion.simulator import charger_env

    p = argparse.ArgumentParser(description="Enregistre le connecteur Debezium de la table cartes (M1-07)")
    p.add_argument("--connect", default=os.getenv("DEBEZIUM_URL", "http://localhost:8083"),
                   help="adresse de Kafka Connect (Debezium)")
    p.add_argument("--dsn", help="base clients PostgreSQL (défaut : variables POSTGRES_* du .env)")
    p.add_argument("--etat", action="store_true", help="affiche seulement l'état du connecteur")
    args = p.parse_args(argv)
    charger_env()

    try:
        if not args.etat:
            import psycopg

            from api.depots_pg import dsn_depuis_env

            try:
                preparer_table(args.dsn or dsn_depuis_env())
            except psycopg.Error as e:
                print(f"Erreur : base clients injoignable ou droits insuffisants ({e})", file=sys.stderr)
                return 1
            enregistrer(args.connect, config_connecteur())
            print(f"Connecteur {NOM} enregistré : table cartes -> topic {TOPIC}")
        e = etat(args.connect)
    except urllib.error.HTTPError as e:
        print(f"Erreur : Debezium a refusé la demande ({e.code}) : {e.read().decode()[:500]}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as e:
        print(f"Erreur : Debezium injoignable sur {args.connect} ({e})", file=sys.stderr)
        return 1
    taches = ", ".join(t.get("state", "?") for t in e.get("tasks", [])) or "aucune"
    print(f"État : {e.get('connector', {}).get('state', '?')} (tâches : {taches})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
