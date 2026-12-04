"""Clients, cartes et journal d'audit dans PostgreSQL (schéma oltp/schema.sql).

Les identités sont déchiffrées par pgcrypto avec PGCRYPTO_KEY, dans la requête :
la clé ne quitte pas l'API et les colonnes restent chiffrées sur disque.
"""

from __future__ import annotations

import os

_COLONNES_CLIENT = """
    c.client_id, c.tenant_id, c.ville, c.tranche_age,
    pgp_sym_decrypt(c.prenom_chiffre, %(cle)s) AS prenom,
    pgp_sym_decrypt(c.nom_chiffre, %(cle)s) AS nom,
    CASE WHEN c.adresse_chiffre IS NULL THEN NULL ELSE pgp_sym_decrypt(c.adresse_chiffre, %(cle)s) END AS adresse,
    CASE WHEN c.date_naissance_chiffre IS NULL THEN NULL
         ELSE pgp_sym_decrypt(c.date_naissance_chiffre, %(cle)s) END AS date_naissance,
    CASE WHEN c.metier_chiffre IS NULL THEN NULL ELSE pgp_sym_decrypt(c.metier_chiffre, %(cle)s) END AS metier
"""


def dsn_depuis_env() -> str:
    return (
        f"host={os.getenv('POSTGRES_HOST', 'localhost')} port={os.getenv('POSTGRES_PORT', '5432')} "
        f"dbname={os.getenv('POSTGRES_DB', 'fraudguard')} user={os.getenv('POSTGRES_USER', 'fraudguard')} "
        f"password={os.getenv('POSTGRES_PASSWORD', '')}"
    )


class Postgres:
    """Implémente DepotClients et JournalAudit (api/depots.py)."""

    def __init__(self, dsn: str | None = None, cle: str | None = None) -> None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        self.cle = cle if cle is not None else os.getenv("PGCRYPTO_KEY", "")
        self.pool = ConnectionPool(dsn or dsn_depuis_env(), min_size=1, max_size=5,
                                   kwargs={"row_factory": dict_row}, open=True)

    def _lire(self, sql: str, params: dict) -> list[dict]:
        with self.pool.connection() as conn:
            return conn.execute(sql, {"cle": self.cle, **params}).fetchall()

    # DepotClients
    def rechercher(self, tenant_id: str, q: str) -> list[dict]:
        sql = f"""
            SELECT * FROM (SELECT {_COLONNES_CLIENT} FROM clients c WHERE c.tenant_id = %(t)s) x
            WHERE (x.prenom || ' ' || x.nom) ILIKE %(motif)s OR x.ville ILIKE %(motif)s
               OR x.client_id::text = %(q)s
            ORDER BY x.client_id LIMIT 500
        """
        return self._lire(sql, {"t": tenant_id, "q": q, "motif": f"%{q}%"})

    def client(self, tenant_id: str, client_id: int) -> dict | None:
        lignes = self._lire(f"SELECT {_COLONNES_CLIENT} FROM clients c WHERE c.tenant_id = %(t)s AND c.client_id = %(id)s",
                            {"t": tenant_id, "id": client_id})
        return lignes[0] if lignes else None

    def cartes(self, tenant_id: str, client_id: int) -> list[dict]:
        return self._lire("SELECT card_id, client_id, tenant_id, derniers_4, statut FROM cartes "
                          "WHERE tenant_id = %(t)s AND client_id = %(id)s ORDER BY card_id",
                          {"t": tenant_id, "id": client_id})

    def carte(self, tenant_id: str, card_id: str) -> dict | None:
        lignes = self._lire("SELECT card_id, client_id, tenant_id, derniers_4, statut FROM cartes "
                            "WHERE tenant_id = %(t)s AND card_id = %(c)s", {"t": tenant_id, "c": card_id})
        return lignes[0] if lignes else None

    def clients_par_ids(self, tenant_id: str, client_ids) -> dict[int, dict]:
        ids = sorted({int(i) for i in client_ids})
        if not ids:
            return {}
        lignes = self._lire(f"SELECT {_COLONNES_CLIENT} FROM clients c "
                            "WHERE c.tenant_id = %(t)s AND c.client_id = ANY(%(ids)s)", {"t": tenant_id, "ids": ids})
        return {r["client_id"]: r for r in lignes}

    def cartes_par_clients(self, tenant_id: str, client_ids) -> dict[int, list[str]]:
        ids = sorted({int(i) for i in client_ids})
        resultat: dict[int, list[str]] = {}
        if ids:
            for r in self._lire("SELECT client_id, card_id FROM cartes WHERE tenant_id = %(t)s "
                                "AND client_id = ANY(%(ids)s) ORDER BY card_id", {"t": tenant_id, "ids": ids}):
                resultat.setdefault(r["client_id"], []).append(r["card_id"])
        return resultat

    def bloquer(self, tenant_id: str, card_id: str):
        """Blocage atomique : un seul appel concurrent passe de « active » à « bloquee »."""
        from api.depots import DEJA_FAIT, FAIT

        with self.pool.connection() as conn:
            ligne = conn.execute(
                "UPDATE cartes SET statut = 'bloquee', modifie_le = now() "
                "WHERE tenant_id = %s AND card_id = %s AND statut = 'active' "
                "RETURNING card_id, client_id, tenant_id, derniers_4, statut, modifie_le",
                (tenant_id, card_id)).fetchone()
        if ligne:
            return FAIT, ligne
        carte = self.carte(tenant_id, card_id)
        return (DEJA_FAIT, carte) if carte else None

    def demande_rgpd(self, tenant_id: str, client_id: int, type_: str) -> int:
        with self.pool.connection() as conn:
            return conn.execute(
                "INSERT INTO rgpd_demandes (tenant_id, client_id, type, statut, traitee_le) "
                "VALUES (%s, %s, %s, 'traitee', now()) RETURNING demande_id", (tenant_id, client_id, type_),
            ).fetchone()["demande_id"]

    def effacer_client(self, tenant_id: str, client_id: int):
        """Une seule transaction : si une étape échoue, rien n'est effacé et la demande n'existe pas."""
        with self.pool.connection() as conn, conn.transaction():
            existe = conn.execute("SELECT 1 FROM clients WHERE tenant_id = %s AND client_id = %s FOR UPDATE",
                                  (tenant_id, client_id)).fetchone()
            if not existe:
                return None
            demande = conn.execute(
                "INSERT INTO rgpd_demandes (tenant_id, client_id, type, statut) "
                "VALUES (%s, %s, 'effacement', 'en_cours') RETURNING demande_id", (tenant_id, client_id),
            ).fetchone()["demande_id"]
            cartes = [r["card_id"] for r in conn.execute(
                "SELECT card_id FROM cartes WHERE tenant_id = %s AND client_id = %s ORDER BY card_id",
                (tenant_id, client_id))]
            conn.execute("DELETE FROM clients WHERE tenant_id = %s AND client_id = %s", (tenant_id, client_id))
            conn.execute("UPDATE rgpd_demandes SET statut = 'traitee', traitee_le = now() WHERE demande_id = %s",
                         (demande,))
        return demande, cartes

    # JournalAudit
    def tracer(self, tenant_id, utilisateur, role, action, client_id=None, motif=None, objet=None,
               objet_id=None, ip=None) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO audit_log (tenant_id, utilisateur, role, action, objet, objet_id, client_id, motif, ip) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::inet)",
                (tenant_id, utilisateur, role, action, objet, objet_id, client_id, motif, ip),
            )

    def lister(self, tenant_id, utilisateur=None, action=None, client_id=None, depuis=None, jusqua=None) -> list[dict]:
        conditions, params = ["tenant_id = %(t)s"], {"t": tenant_id}
        for colonne, valeur in (("utilisateur", utilisateur), ("action", action), ("client_id", client_id)):
            if valeur is not None:
                conditions.append(f"{colonne} = %({colonne})s")
                params[colonne] = valeur
        if depuis:
            conditions.append("fait_le >= %(depuis)s::date")
            params["depuis"] = depuis
        if jusqua:
            conditions.append("fait_le < %(jusqua)s::date + 1")
            params["jusqua"] = jusqua
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT audit_id, utilisateur, role, action, objet, objet_id, client_id, motif, host(ip) AS ip, "
                "to_char(fait_le AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS fait_le "
                f"FROM audit_log WHERE {' AND '.join(conditions)} ORDER BY audit_id DESC LIMIT 5000",
                params).fetchall()
