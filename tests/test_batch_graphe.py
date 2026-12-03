"""Tests de l'export du graphe vers Neo4j (M3-09).

La construction du graphe (pandas) et les requêtes envoyées sont testées partout. Le test sur un vrai
Neo4j ne tourne que si FG_TEST_NEO4J_URI et FG_TEST_NEO4J_AUTH (neo4j/mot-de-passe) sont définis.
"""

import json
import math
import os
import uuid

import pytest

pd = pytest.importorskip("pandas")

from batch.graphe import (
    COLONNES,
    NETTOYAGE,
    ORDRE,
    REQUETES,
    construire,
    ecrire,
    identifiants_neo4j,
    lignes,
    main,
    risque,
)

IDENTITES = {"cc_num", "first", "last", "street", "city", "zip", "lat", "long", "dob", "job", "gender", "nom",
             "prenom", "adresse"}


def _tx(tid, carte, marchand, montant=10.0, quand="2020-06-21 23:10:00", banque="banque-demo", cat="grocery_pos"):
    return {"tenant_id": banque, "transaction_id": tid, "card_id": carte, "merchant": marchand, "category": cat,
            "amount": montant, "event_time": pd.Timestamp(quand, tz="UTC")}


def jeu():
    tx = pd.DataFrame([
        _tx("t1", "c1", "fraud_A", 10.0, "2020-06-21 23:10:00"),
        _tx("t2", "c1", "fraud_A", 20.0, "2020-06-22 01:00:00"),
        _tx("t3", "c2", "fraud_A", 500.0),
        _tx("t4", "c2", "fraud_B", 5.0, cat="travel"),
        _tx("t5", "c3", "fraud_B", 7.0, cat="travel"),          # carte sans client dans la base clients
        _tx("t6", "c9", "fraud_A", 1.0, banque="banque-2"),     # même marchand, autre banque
        _tx("t1", "c1", "fraud_A", 10.0, "2020-06-21 23:10:00"),  # doublon : ignoré
    ])
    cartes = pd.DataFrame({"tenant_id": ["banque-demo", "banque-demo", "banque-demo", "banque-2"],
                           "card_id": ["c1", "c2", "c4", "c9"], "client_id": [102, 102, 7, 55]})
    etiquettes = pd.DataFrame({"tenant_id": ["banque-demo"] * 3, "transaction_id": ["t2", "t3", "t4"],
                               "is_fraud": [1, 1, 0]})
    taux = pd.DataFrame({"tenant_id": ["banque-demo"] * 3, "merchant": ["fraud_A", "fraud_B", "fraud_A"],
                         "taux_fraude": [0.08, 0.004, 0.02], "date_calcul": ["2020-07-20", "2020-07-20", "2020-07-19"]})
    return tx, cartes, etiquettes, taux


@pytest.fixture
def graphe():
    return construire(*jeu())


def test_colonnes_et_aucune_identite(graphe):
    assert set(graphe) == set(COLONNES) == set(ORDRE)
    for nom, df in graphe.items():
        assert list(df.columns) == COLONNES[nom]
        assert not IDENTITES & set(df.columns)


def test_liens_carte_marchand(graphe):
    a = graphe["a_paye"].set_index(["carte_cle", "marchand_cle"])
    lien = a.loc[("banque-demo|c1", "banque-demo|fraud_A")]
    assert lien["nb"] == 2  # le doublon t1 n'est compté qu'une fois
    assert lien["montant_total"] == 30.0
    assert lien["fraudes_connues"] == 1
    assert lien["premier"] == "2020-06-21T23:10:00"  # heure gardée telle quelle
    assert lien["dernier"] == "2020-06-22T01:00:00"
    assert len(a) == 5


def test_marchands_et_risque(graphe):
    m = graphe["marchands"].set_index("cle")
    a = m.loc["banque-demo|fraud_A"]
    assert a["nb_paiements"] == 3 and a["fraudes_connues"] == 2
    assert a["taux_fraude"] == 0.08 and a["risque"] == "eleve"  # dernière nuit de calcul seulement
    assert m.loc["banque-demo|fraud_B", "risque"] == "faible"
    assert m.loc["banque-demo|fraud_B", "categorie"] == "travel"
    assert pd.isna(m.loc["banque-2|fraud_A", "risque"])  # pas de taux pour cette banque


def test_banques_separees(graphe):
    """Un même commerçant dans deux banques donne deux nœuds distincts."""
    m = graphe["marchands"]
    assert set(m.loc[m["marchand_id"] == "fraud_A", "cle"]) == {"banque-demo|fraud_A", "banque-2|fraud_A"}
    for nom in ORDRE:
        for _, r in graphe[nom].iterrows():
            for col in ("cle", "carte_cle", "marchand_cle", "client_cle"):
                if col in r and isinstance(r[col], str):
                    assert r[col].startswith(r["tenant_id"] + "|")


def test_clients_et_cartes(graphe):
    cl = graphe["clients"].set_index("cle")
    assert cl.loc["banque-demo|102", "nb_cartes"] == 2
    c = graphe["cartes"].set_index("cle")
    assert c.loc["banque-demo|c1", "client_cle"] == "banque-demo|102"
    assert pd.isna(c.loc["banque-demo|c3", "client_cle"])  # a payé mais inconnue de la base clients
    assert c.loc["banque-demo|c4", "client_cle"] == "banque-demo|7"  # dans la base clients, sans paiement


def test_sans_etiquettes_ni_taux():
    tx, cartes, _, _ = jeu()
    g = construire(tx, cartes)
    assert g["a_paye"]["fraudes_connues"].sum() == 0
    assert g["marchands"]["risque"].isna().all()


def test_risque():
    assert [risque(x) for x in (None, float("nan"), 0.001, 0.01, 0.049, 0.05, 0.9)] == [
        None, None, "faible", "moyen", "moyen", "eleve", "eleve"]


def test_lignes_pretes_pour_neo4j(graphe):
    for nom in ORDRE:
        donnees = lignes(graphe[nom])
        json.dumps(donnees)  # que des types simples : str, int, float, None
        for d in donnees:
            assert not any(isinstance(v, float) and math.isnan(v) for v in d.values())  # pas de NaN
        if nom == "cartes":
            assert any(d["client_cle"] is None for d in donnees)  # carte sans client -> null dans Neo4j


class SessionEnregistreuse:
    def __init__(self, journal):
        self.journal = journal

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, requete, **params):
        self.journal.append((requete.strip(), params))
        return self

    def consume(self):
        return None

    def execute_write(self, fonction):
        return fonction(self)


class PiloteEnregistreur:
    def __init__(self):
        self.journal = []

    def session(self, database=None):
        return SessionEnregistreuse(self.journal)


def test_requetes_envoyees(graphe):
    pilote = PiloteEnregistreur()
    volumes = ecrire(pilote, graphe, maj="2026-12-03T10:00:00Z", lot=2)
    assert volumes == {nom: len(graphe[nom]) for nom in ORDRE}
    requetes = [q for q, _ in pilote.journal]
    assert all(q.startswith(("CREATE CONSTRAINT", "CREATE INDEX")) for q in requetes[:6])
    # chaque table est envoyée par paquets de 2, dans l'ordre : nœuds avant liens
    envois = [(q, p) for q, p in pilote.journal if "lignes" in p]
    noms = [next(n for n in ORDRE if REQUETES[n].strip() == q) for q, _ in envois]
    assert noms == sorted(noms, key=ORDRE.index)
    for nom in ORDRE:
        envoyes = [ligne for (q, p) in envois if q == REQUETES[nom].strip() for ligne in p["lignes"]]
        assert len(envoyes) == len(graphe[nom])
        assert all(len(p["lignes"]) <= 2 for q, p in envois)
    # nettoyage : une fois par banque, avec la date de l'export
    nettoyages = [(q, p) for q, p in pilote.journal if "tenant" in p]
    assert len(nettoyages) == 2 * len(NETTOYAGE)
    assert {p["tenant"] for _, p in nettoyages} == {"banque-demo", "banque-2"}
    assert all(p["maj"] == "2026-12-03T10:00:00Z" for _, p in pilote.journal if "maj" in p)


def test_requetes_filtrees_par_banque():
    for q in NETTOYAGE:
        assert "tenant_id: $tenant" in q  # le nettoyage ne touche jamais une autre banque


def test_identifiants(monkeypatch):
    monkeypatch.setenv("NEO4J_AUTH", "neo4j/mot/de/passe")
    monkeypatch.delenv("GRAPHE_URI", raising=False)
    assert identifiants_neo4j() == ("bolt://localhost:7687", ("neo4j", "mot/de/passe"))
    monkeypatch.setenv("NEO4J_AUTH", "")
    with pytest.raises(ValueError, match="NEO4J_AUTH"):
        identifiants_neo4j()


def test_main_sans_identifiants(monkeypatch, capsys):
    monkeypatch.setenv("NEO4J_AUTH", "")
    assert main([]) == 1
    assert "NEO4J_AUTH" in capsys.readouterr().err


# ---------- avec un vrai Neo4j ----------

URI, AUTH = os.getenv("FG_TEST_NEO4J_URI"), os.getenv("FG_TEST_NEO4J_AUTH", "")


@pytest.mark.skipif(not URI or "/" not in AUTH, reason="FG_TEST_NEO4J_URI / FG_TEST_NEO4J_AUTH non définis")
def test_vrai_neo4j():
    neo4j = pytest.importorskip("neo4j")
    from batch.graphe import verifier

    tx, cartes, etiquettes, taux = jeu()
    banque = f"test-{uuid.uuid4().hex[:8]}"
    tx["tenant_id"], cartes["tenant_id"] = banque, banque
    etiquettes["tenant_id"], taux["tenant_id"] = banque, banque
    with neo4j.GraphDatabase.driver(URI, auth=tuple(AUTH.split("/", 1))) as driver:
        try:
            g = construire(tx.drop_duplicates(["transaction_id"]), cartes, etiquettes, taux)
            ecrire(driver, g, maj="1")
            ecrire(driver, g, maj="2")  # relance : pas de doublon
            v = verifier(driver, banque)
            assert {r["type"]: r["nb"] for r in v["noeuds"]} == {"Carte": 5, "Client": 3, "Marchand": 2}
            assert {r["type"]: r["nb"] for r in v["liens"]} == {"A_PAYE": 5}
            assert v["marchands_a_risque"][0] == {"marchand": "fraud_A", "risque": "eleve", "cartes_fraudees": 2}
            # effacement RGPD du client 102 : il disparaît, ses cartes restent sans propriétaire
            ecrire(driver, construire(tx, cartes[cartes["client_id"] != 102], etiquettes, taux), maj="3")
            with driver.session() as s:
                assert s.run("MATCH (c:Client {tenant_id: $b, client_id: 102}) RETURN count(c) AS n",
                             b=banque).single()["n"] == 0
                assert s.run("MATCH (c:Carte {cle: $k}) WHERE NOT ()-[:POSSEDE]->(c) RETURN count(c) AS n",
                             k=f"{banque}|c1").single()["n"] == 1
        finally:
            with driver.session() as s:
                s.run("MATCH (n {tenant_id: $b}) DETACH DELETE n", b=banque).consume()
