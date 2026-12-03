"""Tests du tableau de bord Superset (M4-11) : indicateurs, paramètres, mise en page, installation.

Superset n'est pas lancé en CI : son API est simulée avec httpx.MockTransport. On vérifie ce que
le script envoie, et qu'une relance ne crée aucun doublon.
"""

import json
import re

import httpx
import pytest

from batch.gold import COLONNES
from dashboards.superset import installer
from dashboards.superset.indicateurs import GRAPHIQUES, SLUG_TABLEAU, TABLES

INTERDITS = {"card_id", "transaction_id", "nom", "prenom", "adresse", "cc_num", "client_id"}


def colonnes_utilisees(sql: str) -> set[str]:
    return set(re.findall(r"[a-z_][a-z0-9_]*", sql.lower())) - {"sum", "avg", "max", "min", "count", "nullif"}


# --- Les indicateurs ----------------------------------------------------------------------------


def test_au_moins_5_indicateurs():
    assert len(GRAPHIQUES) >= 5
    assert len({g.nom for g in GRAPHIQUES}) == len(GRAPHIQUES)  # noms uniques : clé de mise à jour


def test_indicateurs_lisent_les_colonnes_de_l_entrepot():
    """Chaque métrique n'utilise que des colonnes de la table Gold copiée par M3-10."""
    for g in GRAPHIQUES:
        assert g.table in TABLES
        colonnes = set(COLONNES[g.table])
        for m in g.metriques:
            assert colonnes_utilisees(m.sql) <= colonnes, (g.nom, m.sql)
        for c in (g.axe_x, *g.groupe):
            assert c is None or c in colonnes, (g.nom, c)


def test_aucune_donnee_personnelle():
    for g in GRAPHIQUES:
        utilisees = set().union(*(colonnes_utilisees(m.sql) for m in g.metriques), {g.axe_x}, g.groupe)
        assert not utilisees & INTERDITS, g.nom


# --- Paramètres et mise en page -----------------------------------------------------------------


def test_parametres_chiffre_cle():
    g = next(g for g in GRAPHIQUES if g.type_superset == "big_number_total")
    p = installer.parametres(g, 7)
    assert p["datasource"] == "7__table"
    assert p["metric"]["sqlExpression"] == g.metriques[0].sql


def test_parametres_serie_temporelle():
    g = next(g for g in GRAPHIQUES if g.axe_x == "event_date" and g.type_superset != "big_number_total")
    p = installer.parametres(g, 3)
    assert p["x_axis"] == "event_date" and p["time_grain_sqla"] == "P1D"
    assert [m["label"] for m in p["metrics"]] == [m.libelle for m in g.metriques]


def test_mise_en_page_lignes_de_12_colonnes():
    graphiques = [(i + 1, g) for i, g in enumerate(GRAPHIQUES)]
    position = installer.mise_en_page(graphiques)
    lignes = position["GRID_ID"]["children"]
    for ligne in lignes:
        assert sum(position[c]["meta"]["width"] for c in position[ligne]["children"]) <= 12
    places = [c for ligne in lignes for c in position[ligne]["children"]]
    assert places == [f"CHART-{i}" for i, _ in graphiques]  # tous les graphiques, dans l'ordre


def test_uri_lecture_seule_et_mot_de_passe_obligatoire():
    assert installer.uri_entrepot({"SUPERSET_DB_PASSWORD": "x", "POSTGRES_DB": "fg"}).startswith(
        "postgresql+psycopg2://superset_lecture:x@postgres:5432/fg")
    with pytest.raises(installer.ErreurSuperset):
        installer.uri_entrepot({})


# --- Installation contre une fausse API Superset ------------------------------------------------


class FauxSuperset:
    """Mémorise les objets créés, comme le ferait Superset."""

    def __init__(self):
        self.objets = {"database": [], "dataset": [], "dashboard": [], "chart": []}
        self.appels = []

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        chemin, methode = requete.url.path, requete.method
        self.appels.append((methode, chemin))
        if chemin == "/api/v1/security/login":
            return httpx.Response(200, json={"access_token": "jeton"})
        if chemin == "/api/v1/security/csrf_token/":
            return httpx.Response(200, json={"result": "csrf"})
        assert requete.headers["Authorization"] == "Bearer jeton"
        ressource = chemin.split("/")[3]
        if methode == "GET":
            return httpx.Response(200, json={"result": self.objets[ressource]})
        corps = json.loads(requete.content)
        if methode == "POST":
            objet = {"id": len(self.objets[ressource]) + 1, **corps}
            if ressource == "dataset":
                objet["database"] = {"id": corps["database"]}
            self.objets[ressource].append(objet)
            return httpx.Response(201, json={"id": objet["id"]})
        objet = next(o for o in self.objets[ressource] if o["id"] == int(chemin.split("/")[4]))
        objet.update(corps)
        return httpx.Response(200, json={"id": objet["id"]})


@pytest.fixture
def faux():
    return FauxSuperset()


def connecte(faux):
    s = installer.Superset("http://superset:8088", http=httpx.Client(base_url="http://superset:8088",
                                                                      transport=httpx.MockTransport(faux)))
    s.connecter("admin", "secret")
    return s


def test_installation_complete(faux):
    adresse = installer.installer(connecte(faux), "postgresql+psycopg2://superset_lecture:x@postgres/fg")
    assert adresse.endswith(f"/superset/dashboard/{SLUG_TABLEAU}/")
    assert len(faux.objets["database"]) == 1 and faux.objets["database"][0]["allow_dml"] is False
    assert {d["table_name"] for d in faux.objets["dataset"]} == set(TABLES)
    assert {d["schema"] for d in faux.objets["dataset"]} == {"entrepot"}
    assert len(faux.objets["chart"]) == len(GRAPHIQUES)
    tableau = faux.objets["dashboard"][0]
    assert all(c["dashboards"] == [tableau["id"]] for c in faux.objets["chart"])
    position = json.loads(tableau["position_json"])
    assert {f"CHART-{c['id']}" for c in faux.objets["chart"]} <= set(position)


def test_relancer_ne_cree_pas_de_doublon(faux):
    uri = "postgresql+psycopg2://superset_lecture:x@postgres/fg"
    installer.installer(connecte(faux), uri)
    installer.installer(connecte(faux), uri)
    assert [len(faux.objets[r]) for r in ("database", "dataset", "dashboard", "chart")] == \
        [1, len(TABLES), 1, len(GRAPHIQUES)]


def test_erreur_superset_lisible(faux):
    def refus(requete):
        return httpx.Response(401, json={"message": "Not authorized"})

    s = installer.Superset("http://superset:8088", http=httpx.Client(base_url="http://superset:8088",
                                                                      transport=httpx.MockTransport(refus)))
    with pytest.raises(installer.ErreurSuperset, match="401"):
        s.connecter("admin", "mauvais")
