"""Charge les clients fictifs de Sparkov dans la base clients (M1-05). Mode d'emploi : oltp/README.md."""

import argparse
import csv
import os
import sys

from ingestion.simulator import charger_env
from oltp.clients import extraire_clients

SQL_TENANT = """
INSERT INTO tenants (tenant_id, nom) VALUES (%s, %s)
ON CONFLICT (tenant_id) DO NOTHING
"""

SQL_CLIENT = """
INSERT INTO clients (tenant_id, prenom_chiffre, nom_chiffre, adresse_chiffre,
                     date_naissance_chiffre, metier_chiffre, ville, tranche_age)
VALUES (%(tenant)s,
        pgp_sym_encrypt(%(prenom)s, %(cle)s),
        pgp_sym_encrypt(%(nom)s, %(cle)s),
        pgp_sym_encrypt(%(adresse)s, %(cle)s),
        pgp_sym_encrypt(%(date_naissance)s, %(cle)s),
        pgp_sym_encrypt(%(metier)s, %(cle)s),
        %(ville)s, %(tranche_age)s)
RETURNING client_id
"""

SQL_CARTE = """
INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4)
VALUES (%s, %s, %s, %s)
"""


def lire_csv(chemin: str):
    with open(chemin, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def charger(fiches: list[dict], tenant: str, nom_tenant: str, cle: str, dsn: str) -> tuple[int, int]:
    """Insère les fiches dans une seule transaction. Renvoie (ajoutées, déjà présentes)."""
    import psycopg

    ajoutees = presentes = 0
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(SQL_TENANT, (tenant, nom_tenant))
        cur.execute("SELECT card_id FROM cartes")
        existantes = {ligne[0] for ligne in cur.fetchall()}
        for fiche in fiches:
            if fiche["card_id"] in existantes:
                presentes += 1
                continue
            cur.execute(SQL_CLIENT, {**fiche, "tenant": tenant, "cle": cle})
            client_id = cur.fetchone()[0]
            cur.execute(SQL_CARTE, (fiche["card_id"], client_id, tenant, fiche["derniers_4"]))
            ajoutees += 1
    return ajoutees, presentes


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Charge les clients fictifs Sparkov dans PostgreSQL")
    p.add_argument("csv", nargs="+", help="fichier(s) Sparkov : fraudTrain.csv, fraudTest.csv")
    p.add_argument("--tenant", default="banque-demo", help="identifiant de la banque")
    p.add_argument("--nom-tenant", default="Banque démo", help="nom affiché de la banque")
    p.add_argument("--host", default=os.getenv("POSTGRES_HOST", "localhost"))
    p.add_argument("--port", default=os.getenv("POSTGRES_PORT", "5432"))
    p.add_argument("--dry-run", action="store_true", help="affiche un résumé sans toucher à la base")
    args = p.parse_args(argv)

    charger_env()
    sel = os.getenv("CARD_SALT", "")
    cle = os.getenv("PGCRYPTO_KEY", "")
    if not sel or not cle:
        print("Erreur : CARD_SALT et PGCRYPTO_KEY doivent être remplis dans .env", file=sys.stderr)
        return 1

    lignes = (ligne for chemin in args.csv for ligne in lire_csv(chemin))
    fiches = extraire_clients(lignes, sel)
    print(f"{len(fiches)} clients trouvés dans {', '.join(args.csv)}")

    if args.dry_run:
        exemple = fiches[0] if fiches else None
        if exemple:
            print(
                f"Exemple : carte **** {exemple['derniers_4']}, ville {exemple['ville']}, "
                f"tranche d'âge {exemple['tranche_age']} (identité non affichée)"
            )
        return 0

    dsn = (
        f"host={args.host} port={args.port} dbname={os.getenv('POSTGRES_DB', 'fraudguard')} "
        f"user={os.getenv('POSTGRES_USER', 'fraudguard')} password={os.getenv('POSTGRES_PASSWORD', '')}"
    )
    ajoutees, presentes = charger(fiches, args.tenant, args.nom_tenant, cle, dsn)
    print(f"Terminé : {ajoutees} clients ajoutés, {presentes} déjà présents")
    return 0


if __name__ == "__main__":
    sys.exit(main())
