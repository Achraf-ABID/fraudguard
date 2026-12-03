-- =========================================================
-- FraudGuard - Base clients (M1)
-- Seule base du projet qui contient des identités.
-- Les colonnes qui finissent par _chiffre sont chiffrées
-- avec pgcrypto (pgp_sym_encrypt) : elles sont illisibles
-- sans la clé, qui reste hors de Git (.env).
-- =========================================================

-- Active le chiffrement dans PostgreSQL
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------
-- 1. Les banques (tenants)
-- ---------------------------------------------------------
CREATE TABLE tenants (
    tenant_id   TEXT PRIMARY KEY,              -- ex : 'banque-demo'
    nom         TEXT NOT NULL,                 -- ex : 'Banque démo'
    cree_le     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------
-- 2. Les clients
-- ---------------------------------------------------------
CREATE TABLE clients (
    client_id            SERIAL PRIMARY KEY,   -- numéro automatique
    tenant_id            TEXT NOT NULL REFERENCES tenants(tenant_id),
    prenom_chiffre       BYTEA NOT NULL,
    nom_chiffre          BYTEA NOT NULL,
    adresse_chiffre      BYTEA,
    date_naissance_chiffre BYTEA,
    metier_chiffre       BYTEA,
    ville                TEXT,                 -- en clair : l'analyste voit la ville
    tranche_age          TEXT,                 -- ex : '30-39', utile au modèle
    cree_le              TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- permet aux cartes de pointer vers (client, banque) : voir la table cartes
    CONSTRAINT clients_id_tenant UNIQUE (client_id, tenant_id)
);

-- ---------------------------------------------------------
-- 3. Les cartes
-- ---------------------------------------------------------
CREATE TABLE cartes (
    card_id      TEXT PRIMARY KEY,             -- même hachage que dans Kafka
    client_id    INT  NOT NULL,
    tenant_id    TEXT NOT NULL REFERENCES tenants(tenant_id),
    derniers_4   CHAR(4) NOT NULL,             -- pour afficher **** 1234
    statut       TEXT NOT NULL DEFAULT 'active'
                 CHECK (statut IN ('active', 'bloquee')),
    modifie_le   TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- une carte appartient à un client DE LA MÊME BANQUE (isolation jusque dans la base)
    CONSTRAINT cartes_client_meme_banque FOREIGN KEY (client_id, tenant_id)
        REFERENCES clients(client_id, tenant_id) ON DELETE CASCADE
);

-- ---------------------------------------------------------
-- 4. Journal d'audit : qui a consulté quelle fiche, et pourquoi
-- ---------------------------------------------------------
CREATE TABLE audit_log (
    audit_id     BIGSERIAL PRIMARY KEY,
    tenant_id    TEXT NOT NULL REFERENCES tenants(tenant_id),
    utilisateur  TEXT NOT NULL,                -- identifiant Keycloak
    role         TEXT NOT NULL,                -- testeur, analyste, superviseur, admin
    action       TEXT NOT NULL,                -- ex : 'lecture_fiche', 'blocage_carte'
    client_id    INT,                          -- pas de lien strict : l'audit reste après un effacement RGPD
    objet        TEXT,                         -- 'client', 'carte', 'alerte', 'fichier', 'seuils'
    objet_id     TEXT,                         -- ex : '102', card_id, 'ALERTE-42', nom du fichier
    motif        TEXT,                         -- ex : numéro d'alerte
    ip           INET,                         -- adresse de l'appel (docs/api.md § 1.6)
    fait_le      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Le journal est en AJOUT SEUL : aucune modification, aucune suppression, même par erreur.
CREATE FUNCTION audit_ajout_seul() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log est en ajout seul : % interdit', TG_OP;
END $$;

CREATE TRIGGER audit_log_pas_de_modification
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_ajout_seul();

CREATE TRIGGER audit_log_pas_de_vidage
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_ajout_seul();

-- ---------------------------------------------------------
-- 5. Demandes RGPD (accès ou effacement)
-- ---------------------------------------------------------
CREATE TABLE rgpd_demandes (
    demande_id   SERIAL PRIMARY KEY,
    tenant_id    TEXT NOT NULL REFERENCES tenants(tenant_id),
    client_id    INT,                          -- pas de lien strict : le client peut être effacé
    type         TEXT NOT NULL CHECK (type IN ('acces', 'effacement')),
    statut       TEXT NOT NULL DEFAULT 'recue'
                 CHECK (statut IN ('recue', 'en_cours', 'traitee', 'refusee')),
    demandee_le  TIMESTAMPTZ NOT NULL DEFAULT now(),
    traitee_le   TIMESTAMPTZ
);

-- ---------------------------------------------------------
-- Index pour accélérer les recherches fréquentes
-- ---------------------------------------------------------
CREATE INDEX idx_cartes_client  ON cartes(client_id);
CREATE INDEX idx_clients_tenant ON clients(tenant_id);
CREATE INDEX idx_audit_client   ON audit_log(client_id);
