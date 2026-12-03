"""Tests de l'entrepôt PostgreSQL pour Superset (M3-10).

Les tests de chargement ont besoin d'un vrai PostgreSQL : ils sont lancés si FG_TEST_PG_DSN est défini
(service postgres de la CI, ou base locale), comme tests/test_api_depots_pg.py.
"""

import os
import uuid

import pytest

from batch.entrepot import CLES, TABLES, TYPES, _verifier_nom, sql_creation
from batch.gold import COLONNES

DSN = os.getenv("FG_TEST_PG_DSN")
avec_pg = pytest.mark.skipif(not DSN, reason="FG_TEST_PG_DSN non défini")
IDENTITES = {"card_id", "cc_num", "first", "last", "street", "city", "zip", "dob", "job", "gender", "transaction_id"}


def test_schema_conforme_au_contrat_gold():
    sql = sql_creation("entrepot")
    for table in TABLES:
        assert f"entrepot.{table}" in sql
        for colonne in COLONNES[table]:
            assert colonne in TYPES, colonne
        assert set(CLES[table]) <= set(COLONNES[table])
        assert not IDENTITES & set(COLONNES[table])  # que des agrégats


def test_noms_refuses():
    for nom in ("entrepot; DROP TABLE clients", "Entrepot", "a-b", ""):
        with pytest.raises(ValueError):
            _verifier_nom(nom)


# ---------- avec PostgreSQL ----------

@pytest.fixture
def pg():
    psycopg = pytest.importorskip("psycopg")
    schema = f"entrepot_test_{uuid.uuid4().hex[:8]}"
    conn = psycopg.connect(DSN, autocommit=True)
    yield conn, schema
    conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.close()


@pytest.fixture(scope="module")
def lac(tmp_path_factory):
    """Un Data Lake local avec Gold calculé sur le petit jeu de tests/test_batch_gold.py."""
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from batch.gold import PARTITION, calculer, ecrire
    from tests.test_batch_gold import (
        CALCULE_LE,
        DATE_CALCUL,
        decisions,
        reference,
        silver,
    )

    ref = reference()
    tx = silver(ref)
    gold = calculer(tx, decisions(tx), ref, DATE_CALCUL, tables=TABLES, calcule_le=CALCULE_LE)
    racine = tmp_path_factory.mktemp("lac")
    for table, df in gold.items():
        ecrire(df, str(racine / "gold" / table), PARTITION[table])
    assert all(len(df) for df in gold.values())
    return racine, gold, pd


def _compter(conn, schema, table, jour=None):
    sql = f"SELECT count(*) FROM {schema}.{table}" + (" WHERE event_date = %s" if jour else "")
    return conn.execute(sql, (jour,) if jour else ()).fetchone()[0]


@avec_pg
def test_chargement_complet_et_relance(pg, lac):
    from batch.entrepot import main

    conn, schema = pg
    racine, gold, _ = lac
    args = ["--racine", str(racine), "--dsn", DSN, "--schema", schema]
    assert main(args) == 0
    assert main(args) == 0  # relance : aucun doublon
    for table in TABLES:
        assert _compter(conn, schema, table) == len(gold[table]), table
    assert conn.execute(f"SELECT count(*) FROM {schema}.chargements").fetchone()[0] == 2 * len(TABLES)


@avec_pg
def test_valeurs_identiques_a_gold(pg, lac):
    from batch.entrepot import charger_table, sql_creation

    conn, schema = pg
    _, gold, _ = lac
    conn.execute(sql_creation(schema))
    ind = gold["indicateurs_jour"]
    charger_table(conn, "indicateurs_jour", ind, schema)
    lignes = conn.execute(f"SELECT event_date::text, transactions, montant_total, latence_p95_ms, taux_fraude "
                          f"FROM {schema}.indicateurs_jour ORDER BY event_date").fetchall()
    attendu = ind.sort_values("event_date")
    assert [r[0] for r in lignes] == list(attendu["event_date"])
    assert [r[1] for r in lignes] == list(attendu["transactions"])
    assert [r[2] for r in lignes] == pytest.approx(list(attendu["montant_total"]))
    assert [r[3] for r in lignes] == pytest.approx(list(attendu["latence_p95_ms"]))


@avec_pg
def test_vide_devient_null(pg, lac):
    from batch.entrepot import charger_table, sql_creation

    conn, schema = pg
    _, gold, pd = lac
    conn.execute(sql_creation(schema))
    ind = gold["indicateurs_jour"].head(1).copy()
    ind["taux_fraude"] = float("nan")
    ind["latence_p95_ms"] = pd.NA
    charger_table(conn, "indicateurs_jour", ind, schema)
    assert conn.execute(f"SELECT taux_fraude, latence_p95_ms FROM {schema}.indicateurs_jour").fetchone() == (None,
                                                                                                           None)


@avec_pg
def test_un_seul_jour_remplace(pg, lac):
    from batch.entrepot import main

    conn, schema = pg
    racine, gold, _ = lac
    args = ["--racine", str(racine), "--dsn", DSN, "--schema", schema]
    assert main(args) == 0
    jour = gold["indicateurs_jour"]["event_date"].iloc[0]
    conn.execute(f"UPDATE {schema}.indicateurs_jour SET transactions = -1")
    assert main([*args, "--jour", jour, "--tables", "indicateurs_jour"]) == 0
    assert conn.execute(f"SELECT transactions FROM {schema}.indicateurs_jour WHERE event_date = %s",
                        (jour,)).fetchone()[0] > 0  # ce jour est rechargé
    autres = conn.execute(f"SELECT count(*) FROM {schema}.indicateurs_jour WHERE transactions = -1").fetchone()[0]
    assert autres == len(gold["indicateurs_jour"]) - 1  # les autres jours n'ont pas bougé


@avec_pg
def test_role_superset_en_lecture_seule(pg, lac):
    psycopg = pytest.importorskip("psycopg")
    from batch.entrepot import charger_table, preparer_role, sql_creation

    conn, schema = pg
    _, gold, _ = lac
    role, mdp = f"lecture_{uuid.uuid4().hex[:8]}", "test-lecture"
    conn.execute(sql_creation(schema))
    charger_table(conn, "indicateurs_jour", gold["indicateurs_jour"], schema)
    conn.execute(f"CREATE TABLE public.{schema}_secret (nom TEXT)")  # une table hors entrepôt, comme la base clients
    try:
        preparer_role(conn, mdp, schema, role)
        params = psycopg.conninfo.conninfo_to_dict(DSN)
        params.update(user=role, password=mdp)
        with psycopg.connect(**params) as lecteur:
            assert lecteur.execute(f"SELECT count(*) FROM {schema}.indicateurs_jour").fetchone()[0] > 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                lecteur.execute(f"SELECT * FROM public.{schema}_secret")
            lecteur.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                lecteur.execute(f"DELETE FROM {schema}.indicateurs_jour")
    finally:
        conn.execute(f"DROP TABLE IF EXISTS public.{schema}_secret")
        conn.execute(f"DROP OWNED BY {role}")
        conn.execute(f"DROP ROLE IF EXISTS {role}")


@avec_pg
def test_compte_sans_droit_de_creer_un_role(pg, lac, monkeypatch, capsys):
    """Un compte ordinaire charge quand même les chiffres ; seul le rôle de Superset est reporté."""
    psycopg = pytest.importorskip("psycopg")
    from batch.entrepot import main

    conn, schema = pg
    racine, gold, _ = lac
    compte, mdp = f"chargeur_{uuid.uuid4().hex[:8]}", "test-chargeur"
    base = conn.info.dbname
    conn.execute(f"CREATE ROLE {compte} LOGIN PASSWORD '{mdp}'")
    conn.execute(f'GRANT CREATE ON DATABASE "{base}" TO {compte}')
    try:
        params = psycopg.conninfo.conninfo_to_dict(DSN)
        params.update(user=compte, password=mdp)
        monkeypatch.setenv("SUPERSET_DB_PASSWORD", "x")
        assert main(["--racine", str(racine), "--dsn", psycopg.conninfo.make_conninfo(**params),
                     "--schema", schema]) == 0
        assert _compter(conn, schema, "indicateurs_jour") == len(gold["indicateurs_jour"])
        assert "n'a pas le droit de créer le rôle" in capsys.readouterr().err
    finally:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.execute(f'REVOKE CREATE ON DATABASE "{base}" FROM {compte}')
        conn.execute(f"DROP ROLE IF EXISTS {compte}")


def test_arguments():
    from batch.entrepot import main

    assert main(["--tables", "clients"]) == 2
