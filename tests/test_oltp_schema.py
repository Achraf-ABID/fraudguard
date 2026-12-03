"""Tests des corrections de la base clients (oltp/schema.sql) : audit en ajout seul,
carte liée à un client de la même banque, migration d'une base existante, wal_level.

Lancés seulement si FG_TEST_PG_DSN est défini (CI). La base indiquée est vidée.
"""

import os
from pathlib import Path

import pytest
import yaml

DSN = os.getenv("FG_TEST_PG_DSN")
avec_pg = pytest.mark.skipif(not DSN, reason="FG_TEST_PG_DSN non défini")
SCHEMA = Path("oltp/schema.sql")
MIGRATION = Path("oltp/migrations/001_corrections_audit_cartes.sql")


def base_neuve(sql: str):
    import psycopg

    conn = psycopg.connect(DSN, autocommit=True)
    conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    conn.execute(sql)
    conn.execute("INSERT INTO tenants (tenant_id, nom) VALUES ('banque-a', 'A'), ('banque-b', 'B')")
    for tenant in ("banque-a", "banque-b"):
        conn.execute("INSERT INTO clients (tenant_id, prenom_chiffre, nom_chiffre) VALUES (%s, '\\x00', '\\x00')",
                     (tenant,))
    return conn  # client 1 -> banque-a, client 2 -> banque-b


def verifier_corrections(conn):
    import psycopg

    # 1. audit : colonnes du contrat, ajout seul
    conn.execute("INSERT INTO audit_log (tenant_id, utilisateur, role, action, client_id, objet, objet_id, motif, ip) "
                 "VALUES ('banque-a', 'u', 'analyste', 'lecture_fiche', 1, 'client', '1', 'ALERTE-1', '10.0.0.7')")
    for ordre in ("UPDATE audit_log SET motif = 'effacé'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
        with pytest.raises(psycopg.errors.RaiseException, match="ajout seul"):
            conn.execute(ordre)
    assert conn.execute("SELECT count(*), max(ip)::text FROM audit_log").fetchone() == (1, "10.0.0.7/32")

    # 2. une carte ne peut pas pointer vers le client d'une autre banque
    conn.execute("INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4) VALUES ('ok', 1, 'banque-a', '1234')")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4) "
                     "VALUES ('pirate', 2, 'banque-a', '9999')")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("UPDATE cartes SET tenant_id = 'banque-b' WHERE card_id = 'ok'")
    # effacement d'un client : ses cartes partent, l'audit reste
    conn.execute("DELETE FROM clients WHERE client_id = 1")
    assert conn.execute("SELECT count(*) FROM cartes").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM audit_log").fetchone() == (1,)


@avec_pg
def test_schema_neuf():
    with base_neuve(SCHEMA.read_text(encoding="utf-8")) as conn:
        verifier_corrections(conn)


# La base telle qu'elle était avant les corrections (schéma de M1-03)
ANCIEN_ETAT = """
DROP TRIGGER audit_log_pas_de_modification ON audit_log;
DROP TRIGGER audit_log_pas_de_vidage ON audit_log;
DROP FUNCTION audit_ajout_seul();
ALTER TABLE audit_log DROP COLUMN objet, DROP COLUMN objet_id, DROP COLUMN ip;
ALTER TABLE cartes DROP CONSTRAINT cartes_client_meme_banque;
ALTER TABLE clients DROP CONSTRAINT clients_id_tenant;
ALTER TABLE cartes ADD CONSTRAINT cartes_client_id_fkey FOREIGN KEY (client_id)
    REFERENCES clients(client_id) ON DELETE CASCADE;
"""


@avec_pg
def test_migration_d_une_base_existante_rejouable():
    with base_neuve(SCHEMA.read_text(encoding="utf-8") + ANCIEN_ETAT) as conn:
        assert conn.execute("SELECT count(*) FROM information_schema.columns "
                            "WHERE table_name = 'audit_log' AND column_name = 'ip'").fetchone() == (0,)
        conn.execute("INSERT INTO cartes (card_id, client_id, tenant_id, derniers_4) "
                     "VALUES ('existante', 1, 'banque-a', '4242')")
        conn.execute(MIGRATION.read_text(encoding="utf-8"))
        conn.execute(MIGRATION.read_text(encoding="utf-8"))  # rejouée : aucune erreur
        assert conn.execute("SELECT count(*) FROM cartes").fetchone() == (1,)  # données gardées
        conn.execute("DELETE FROM cartes")
        verifier_corrections(conn)


def test_postgres_en_wal_logical_pour_debezium():
    compose = yaml.safe_load(Path("deploy/compose/docker-compose.yml").read_text(encoding="utf-8"))
    commande = " ".join(compose["services"]["postgres"]["command"])
    assert "wal_level=logical" in commande and "max_replication_slots" in commande
