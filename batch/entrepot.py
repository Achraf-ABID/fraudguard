"""Entrepôt PostgreSQL pour Superset (M3-10).

Copie chaque jour les 3 tables d'indicateurs de Gold (docs/datalake.md § 3.4 à 3.6) dans le
schéma `entrepot` de PostgreSQL, où Superset (M4-11) les lit :

    gold/indicateurs_jour            ->  entrepot.indicateurs_jour
    gold/indicateurs_categorie_jour  ->  entrepot.indicateurs_categorie_jour
    gold/performance_modele_jour     ->  entrepot.performance_modele_jour

Ces tables ne contiennent que des agrégats : aucune donnée client, aucun numéro de carte.
Superset se connecte avec un rôle en lecture seule qui ne voit QUE ce schéma (pas la base
clients). Relancer ne crée pas de doublon : chaque jour chargé remplace ce jour.
Mode d'emploi : batch/ENTREPOT.md.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

from batch.gold import COLONNES

SCHEMA = "entrepot"
ROLE_LECTURE = "superset_lecture"
TABLES = ("indicateurs_jour", "indicateurs_categorie_jour", "performance_modele_jour")

# Clé primaire : une ligne par banque et par jour (et par catégorie ou version du modèle)
CLES = {
    "indicateurs_jour": ["tenant_id", "event_date"],
    "indicateurs_categorie_jour": ["tenant_id", "event_date", "category"],
    "performance_modele_jour": ["tenant_id", "event_date", "model_version"],
}
TYPES = {
    "tenant_id": "TEXT", "event_date": "DATE", "category": "TEXT", "model_version": "TEXT",
    "calcule_le": "TIMESTAMP",
    **dict.fromkeys(["transactions", "decisions_accepter", "decisions_3ds", "decisions_refuser", "fraudes_connues",
                     "etiquetees", "fraudes_bloquees", "fraudes_manquees", "fausses_alertes"], "BIGINT"),
    **dict.fromkeys(["montant_total", "taux_3ds", "taux_refus", "score_moyen", "latence_p95_ms", "taux_fraude",
                     "precision", "rappel", "montant_fraude_bloque", "montant_fraude_manque", "cout_total"],
                    "DOUBLE PRECISION"),
}
NON_NULS = {"tenant_id", "event_date", "category", "model_version", "calcule_le", "transactions", "etiquetees"}
_NOM = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def _verifier_nom(nom: str) -> str:
    """Les noms de schéma et de rôle entrent dans le SQL : lettres, chiffres et _ seulement."""
    if not _NOM.match(nom):
        raise ValueError(f"nom invalide : {nom!r}")
    return nom


def sql_creation(schema: str = SCHEMA) -> str:
    """CREATE du schéma et des 3 tables, plus le journal des chargements."""
    schema = _verifier_nom(schema)
    parties = [f"CREATE SCHEMA IF NOT EXISTS {schema};"]
    for table in TABLES:
        colonnes = [f"    {c} {TYPES[c]}{' NOT NULL' if c in NON_NULS else ''}" for c in COLONNES[table]]
        colonnes.append(f"    PRIMARY KEY ({', '.join(CLES[table])})")
        parties.append(f"CREATE TABLE IF NOT EXISTS {schema}.{table} (\n" + ",\n".join(colonnes) + "\n);")
    parties.append(
        f"CREATE TABLE IF NOT EXISTS {schema}.chargements (\n"
        "    table_gold TEXT NOT NULL,\n    jours INTEGER NOT NULL,\n    lignes BIGINT NOT NULL,\n"
        "    charge_le TIMESTAMPTZ NOT NULL DEFAULT now()\n);"
    )
    return "\n\n".join(parties)


def sql_role_lecture(schema: str = SCHEMA, role: str = ROLE_LECTURE) -> str:
    """Droits du rôle de Superset : lire le schéma entrepot, rien d'autre."""
    schema, role = _verifier_nom(schema), _verifier_nom(role)
    return "\n".join([
        f"REVOKE ALL ON SCHEMA public FROM {role};",
        f"GRANT USAGE ON SCHEMA {schema} TO {role};",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT ON TABLES TO {role};",
    ])


def preparer_role(conn, mot_de_passe: str, schema: str = SCHEMA, role: str = ROLE_LECTURE) -> None:
    """Crée (ou met à jour) le rôle en lecture seule de Superset."""
    from psycopg import sql

    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (_verifier_nom(role),))
        action = "ALTER" if cur.fetchone() else "CREATE"
        cur.execute(sql.SQL(f"{action} ROLE {{}} LOGIN PASSWORD {{}}").format(sql.Identifier(role),
                                                                            sql.Literal(mot_de_passe)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(conn.info.dbname),
                                                                        sql.Identifier(role)))
        cur.execute(sql_role_lecture(schema, role))


def _valeurs(df, colonnes):
    """Lignes prêtes pour PostgreSQL : NaN et <NA> deviennent NULL."""
    import pandas as pd

    propre = df[colonnes].astype(object).where(df[colonnes].notna(), None)
    for ligne in propre.itertuples(index=False, name=None):
        yield tuple(v.to_pydatetime() if isinstance(v, pd.Timestamp) else v for v in ligne)


def charger_table(conn, table: str, df, schema: str = SCHEMA) -> int:
    """Remplace dans PostgreSQL les jours présents dans df (par banque), dans une seule transaction."""
    schema = _verifier_nom(schema)
    if table not in TABLES:
        raise ValueError(f"table inconnue : {table}")
    if df is None or df.empty:
        return 0
    colonnes = COLONNES[table]
    jours = df[["tenant_id", "event_date"]].drop_duplicates()
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(f"DELETE FROM {schema}.{table} WHERE tenant_id = %s AND event_date = %s",
                        list(jours.itertuples(index=False, name=None)))
        with cur.copy(f"COPY {schema}.{table} ({', '.join(colonnes)}) FROM STDIN") as copie:
            for ligne in _valeurs(df, colonnes):
                copie.write_row(ligne)
        cur.execute(f"INSERT INTO {schema}.chargements (table_gold, jours, lignes) VALUES (%s, %s, %s)",
                    (table, len(jours), len(df)))
    return len(df)


def main(argv=None) -> int:
    from ingestion.simulator import charger_env

    p = argparse.ArgumentParser(description="Copie les indicateurs Gold dans PostgreSQL pour Superset (M3-10)")
    p.add_argument("--tables", default=",".join(TABLES), help="tables séparées par des virgules")
    p.add_argument("--jour", help="ne charger que ce jour, AAAA-MM-JJ (défaut : tout Gold)")
    p.add_argument("--racine", help="dossier local du Data Lake, avec gold/ (défaut : s3://<bucket>)")
    p.add_argument("--dsn", help="connexion PostgreSQL (défaut : variables POSTGRES_* du .env)")
    p.add_argument("--schema", default=SCHEMA, help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    if not tables or any(t not in TABLES for t in tables):
        print(f"Erreur : tables possibles : {', '.join(TABLES)}", file=sys.stderr)
        return 2
    charger_env()

    from quality.controles import charger

    filesystem, racine = None, args.racine
    if not racine:
        from batch.s3 import config
        from quality.controles import systeme_fichiers

        try:
            cfg = config()
        except ValueError as e:
            print(f"Erreur : {e}", file=sys.stderr)
            return 1
        filesystem, racine = systeme_fichiers(cfg), cfg["bucket"]

    import psycopg

    from api.depots_pg import dsn_depuis_env

    try:
        conn = psycopg.connect(args.dsn or dsn_depuis_env(), autocommit=True)
    except psycopg.OperationalError as e:
        print(f"Erreur : PostgreSQL injoignable ({e})", file=sys.stderr)
        return 1
    with conn:
        conn.execute(sql_creation(args.schema))
        for table in tables:
            df = charger(f"{racine}/gold/{table}", filesystem, args.jour)
            if df is None or df.empty:
                print(f"{table} : rien dans Gold{' pour ce jour' if args.jour else ''}")
                continue
            print(f"{table} : {charger_table(conn, table, df, args.schema)} lignes chargées dans {args.schema}.{table}")
        # Le rôle de Superset en dernier : un souci de droits n'empêche jamais le chargement des chiffres
        mot_de_passe = os.getenv("SUPERSET_DB_PASSWORD", "")
        if not mot_de_passe:
            print(f"(SUPERSET_DB_PASSWORD vide : rôle {ROLE_LECTURE} de Superset non créé)")
        else:
            try:
                preparer_role(conn, mot_de_passe, args.schema)
                print(f"Rôle {ROLE_LECTURE} prêt : lecture seule du schéma {args.schema}")
            except psycopg.errors.InsufficientPrivilege:
                utilisateur = conn.info.user
                print(f"Attention : {utilisateur} n'a pas le droit de créer le rôle {ROLE_LECTURE}. Les chiffres sont "
                      "chargés ; relancer avec un compte administrateur (ou le POSTGRES_USER de deploy/compose) "
                      "pour créer le rôle de Superset.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
