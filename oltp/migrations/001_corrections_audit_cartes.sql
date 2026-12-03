-- =========================================================
-- Migration 001 : pour une base créée AVANT ces corrections
-- (une base neuve les a déjà via oltp/schema.sql).
--
--   docker exec -i fg-postgres psql -U fraudguard -d fraudguard < oltp/migrations/001_corrections_audit_cartes.sql
--
-- Rejouable sans erreur.
-- =========================================================
BEGIN;

-- 1. Journal d'audit : colonnes du contrat (docs/api.md § 1.6) + ajout seul
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS objet    TEXT;
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS objet_id TEXT;
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS ip       INET;

CREATE OR REPLACE FUNCTION audit_ajout_seul() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log est en ajout seul : % interdit', TG_OP;
END $$;

DROP TRIGGER IF EXISTS audit_log_pas_de_modification ON audit_log;
CREATE TRIGGER audit_log_pas_de_modification
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_ajout_seul();

DROP TRIGGER IF EXISTS audit_log_pas_de_vidage ON audit_log;
CREATE TRIGGER audit_log_pas_de_vidage
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_ajout_seul();

-- 2. Une carte appartient à un client de la même banque
ALTER TABLE cartes DROP CONSTRAINT IF EXISTS cartes_client_id_fkey;
ALTER TABLE cartes DROP CONSTRAINT IF EXISTS cartes_client_meme_banque;

ALTER TABLE clients DROP CONSTRAINT IF EXISTS clients_id_tenant;
ALTER TABLE clients ADD CONSTRAINT clients_id_tenant UNIQUE (client_id, tenant_id);

ALTER TABLE cartes ADD CONSTRAINT cartes_client_meme_banque FOREIGN KEY (client_id, tenant_id)
    REFERENCES clients(client_id, tenant_id) ON DELETE CASCADE;

COMMIT;

-- 3. wal_level=logical : réglage du serveur, pas du schéma. Il est dans docker-compose.yml ;
--    il suffit de relancer le conteneur : docker compose -f deploy/compose/docker-compose.yml up -d postgres
