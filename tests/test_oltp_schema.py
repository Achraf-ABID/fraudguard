"""Tests du schéma de la base clients oltp/schema.sql (M1-02)."""

import re
from pathlib import Path

SQL = (Path(__file__).resolve().parents[1] / "oltp" / "schema.sql").read_text(
    encoding="utf-8"
)


def _bloc_table(nom):
    match = re.search(rf"CREATE TABLE {nom} \((.*?)\n\);", SQL, re.DOTALL)
    assert match, f"table {nom} absente"
    return match.group(1)


def test_cinq_tables():
    tables = set(re.findall(r"CREATE TABLE (\w+)", SQL))
    assert tables == {"tenants", "clients", "cartes", "audit_log", "rgpd_demandes"}


def test_extension_pgcrypto():
    assert "CREATE EXTENSION IF NOT EXISTS pgcrypto" in SQL


def test_identites_chiffrees():
    clients = _bloc_table("clients")
    for colonne in ("prenom_chiffre", "nom_chiffre", "adresse_chiffre"):
        assert re.search(rf"{colonne}\s+BYTEA", clients), colonne
    # aucune identité en clair
    for colonne in ("prenom ", "nom ", "adresse "):
        assert f"\n    {colonne}" not in clients


def test_statut_carte_limite():
    assert "CHECK (statut IN ('active', 'bloquee'))" in _bloc_table("cartes")
