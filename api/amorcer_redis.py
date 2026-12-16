"""Amorçage de l'état des cartes dans Redis (docs/redis_keys.md § 6).

    # fiches (statut, tranche d'âge) depuis PostgreSQL
    python -m api.amorcer_redis --cartes
    # historique : 30 derniers jours de chaque carte d'un CSV Sparkov
    python -m api.amorcer_redis --historique data/raw/fraudTrain.csv --tenant banque-demo

Variables : REDIS_URL, POSTGRES_*, PGCRYPTO_KEY (non utilisée ici), CARD_SALT (même sel que le simulateur).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict

from api.cartes import TRENTE_JOURS_MS
from api.schemas import Transaction
from ingestion.transform import transformer


def charger_fiches(etat, lignes) -> int:
    """lignes : dicts {tenant_id, card_id, statut, tranche_age}."""
    n = 0
    for ligne in lignes:
        etat.definir(ligne["tenant_id"], ligne["card_id"], statut=ligne["statut"], tranche_age=ligne.get("tranche_age"))
        n += 1
    return n


def fiches_postgres(dsn: str | None = None):  # pragma: no cover - nécessite PostgreSQL
    import psycopg
    from psycopg.rows import dict_row

    from api.depots_pg import dsn_depuis_env

    with psycopg.connect(dsn or dsn_depuis_env(), row_factory=dict_row) as conn:
        yield from conn.execute(
            "SELECT k.tenant_id, k.card_id, k.statut, c.tranche_age FROM cartes k "
            "JOIN clients c ON c.client_id = k.client_id ORDER BY k.tenant_id, k.card_id"
        )


def derniers_30_jours(transactions) -> list[Transaction]:
    """Pour chaque carte, les paiements des 30 jours précédant son dernier paiement."""
    par_carte: dict[str, list[Transaction]] = defaultdict(list)
    for tx in transactions:
        par_carte[tx.card_id].append(tx)
    garder = []
    for liste in par_carte.values():
        fin = max(tx.event_time for tx in liste)
        garder += sorted((tx for tx in liste if tx.event_time > fin - TRENTE_JOURS_MS),
                         key=lambda tx: (tx.event_time, tx.transaction_id))
    return garder


def lire_csv(chemin: str, tenant_id: str, sel: str):
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        for ligne in csv.DictReader(f):
            yield Transaction(**transformer({k.strip(): v for k, v in ligne.items() if k is not None}, sel, tenant_id))


def main(argv=None) -> int:  # pragma: no cover - nécessite Redis
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cartes", action="store_true", help="fiches de cartes depuis PostgreSQL")
    p.add_argument("--historique", metavar="CSV", help="CSV Sparkov dont rejouer les 30 derniers jours par carte")
    p.add_argument("--tenant", default="banque-demo")
    args = p.parse_args(argv)
    if not (args.cartes or args.historique):
        p.error("indique --cartes et/ou --historique")

    from api.redis_etat import EtatCartesRedis

    # lots de 2 000 paiements, parfois à travers un tunnel lointain (workflow « amorçage ») : 0,5 s ne suffit pas
    etat = EtatCartesRedis.depuis_url(delai=30)
    if args.cartes:
        print(f"{charger_fiches(etat, fiches_postgres())} fiches de carte chargées")
    if args.historique:
        sel = os.getenv("CARD_SALT", "")
        txs = derniers_30_jours(lire_csv(args.historique, args.tenant, sel))
        print(f"{etat.enregistrer_lot(args.tenant, txs)} paiements chargés")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
