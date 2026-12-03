"""Crée (ou met à jour) le tableau de bord Superset « FraudGuard » à partir de dashboards/superset/indicateurs.py.

Étapes, par l'API REST de Superset :
1. connexion à la base de l'entrepôt (M3-10) avec le rôle en lecture seule `superset_lecture` ;
2. un jeu de données par table (indicateurs_jour, indicateurs_categorie_jour, performance_modele_jour) ;
3. un graphique par indicateur ;
4. le tableau de bord, avec la mise en page et les couleurs pastel du site.

Relancer ne crée pas de doublon : ce qui existe déjà (même nom) est mis à jour.
Les mots de passe viennent de l'environnement (.env), jamais de la ligne de commande.

    python -m dashboards.superset.installer                      # Superset sur http://localhost:8088
    python -m dashboards.superset.installer --url http://superset:8088
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

from dashboards.superset.indicateurs import (
    GRAPHIQUES,
    SLUG_TABLEAU,
    TABLES,
    TITRE_TABLEAU,
    Graphique,
)

NOM_BASE = "FraudGuard · entrepôt"
SCHEMA = "entrepot"

# Couleurs pastel du site (app/design.py), reprises dans Superset
COULEURS = {
    "Acceptés": "#9FD8BF", "3D Secure": "#F7C59F", "Refusés": "#F2A7C3",
    "Taux de 3DS": "#F7C59F", "Taux de refus": "#F2A7C3",
    "Précision": "#B9ADF5", "Rappel": "#9CC7F0",
    "Bloqué ($)": "#9FD8BF", "Manqué ($)": "#F2A7C3", "Fraudes connues": "#B9ADF5",
}


class ErreurSuperset(RuntimeError):
    pass


# --- Construction des objets (sans réseau, testé en CI) ---------------------------------------


def metrique(sql: str, libelle: str, rang: int = 0) -> dict:
    return {"expressionType": "SQL", "sqlExpression": sql, "label": libelle, "hasCustomLabel": True,
            "optionName": f"metrique_{rang}"}


def parametres(g: Graphique, dataset_id: int) -> dict:
    """Paramètres d'un graphique Superset (form_data), selon son type."""
    base = {"viz_type": g.type_superset, "datasource": f"{dataset_id}__table", "adhoc_filters": [],
            "time_range": "No filter", **g.options}
    if g.type_superset == "big_number_total":
        return {**base, "metric": metrique(g.metriques[0].sql, g.metriques[0].libelle),
                "header_font_size": 0.4, "subheader_font_size": 0.15, "subheader": g.description}
    params = {**base, "x_axis": g.axe_x, "metrics": [metrique(m.sql, m.libelle, i) for i, m in enumerate(g.metriques)],
              "groupby": list(g.groupe), "row_limit": 10000, "show_legend": True, "rich_tooltip": True,
              "x_axis_sort_asc": True, "truncate_metric": True}
    if g.axe_x == "event_date":
        params["time_grain_sqla"] = "P1D"
    return params


def mise_en_page(graphiques: list[tuple[int, Graphique]]) -> dict:
    """position_json du tableau de bord : des lignes de 12 colonnes remplies dans l'ordre."""
    position: dict = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
        "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
        "HEADER_ID": {"type": "HEADER", "id": "HEADER_ID", "meta": {"text": TITRE_TABLEAU}},
    }
    ligne, largeur_ligne = None, 12
    for chart_id, g in graphiques:
        if ligne is None or largeur_ligne + g.largeur > 12:
            ligne = f"ROW-{len(position['GRID_ID']['children']) + 1}"
            position[ligne] = {"type": "ROW", "id": ligne, "children": [], "parents": ["ROOT_ID", "GRID_ID"],
                               "meta": {"background": "BACKGROUND_TRANSPARENT"}}
            position["GRID_ID"]["children"].append(ligne)
            largeur_ligne = 0
        cle = f"CHART-{chart_id}"
        position[cle] = {"type": "CHART", "id": cle, "children": [], "parents": ["ROOT_ID", "GRID_ID", ligne],
                         "meta": {"width": g.largeur, "height": 25 if g.type_superset == "big_number_total" else 50,
                                  "chartId": chart_id, "sliceName": g.nom}}
        position[ligne]["children"].append(cle)
        largeur_ligne += g.largeur
    return position


def uri_entrepot(environ: dict | None = None) -> str:
    """Adresse de l'entrepôt avec le rôle en lecture seule de M3-10 (batch/ENTREPOT.md)."""
    env = os.environ if environ is None else environ
    mot_de_passe = env.get("SUPERSET_DB_PASSWORD")
    if not mot_de_passe:
        raise ErreurSuperset("SUPERSET_DB_PASSWORD manquant dans .env (rôle superset_lecture, voir batch/ENTREPOT.md).")
    hote = env.get("POSTGRES_HOST", "postgres")
    return f"postgresql+psycopg2://superset_lecture:{mot_de_passe}@{hote}:5432/{env.get('POSTGRES_DB', 'fraudguard')}"


# --- Appels à Superset --------------------------------------------------------------------------


class Superset:
    def __init__(self, url: str, http: httpx.Client | None = None) -> None:
        self.http = http or httpx.Client(base_url=url.rstrip("/"), timeout=60)
        self.url = url.rstrip("/")

    def _appel(self, methode: str, chemin: str, **kwargs) -> dict:
        r = self.http.request(methode, chemin, **kwargs)
        if r.status_code >= 400:
            raise ErreurSuperset(f"{methode} {chemin} : {r.status_code} {r.text[:300]}")
        return r.json() if r.content else {}

    def connecter(self, utilisateur: str, mot_de_passe: str) -> None:
        jeton = self._appel("POST", "/api/v1/security/login", json={
            "username": utilisateur, "password": mot_de_passe, "provider": "db", "refresh": True})["access_token"]
        self.http.headers["Authorization"] = f"Bearer {jeton}"
        self.http.headers["X-CSRFToken"] = self._appel("GET", "/api/v1/security/csrf_token/")["result"]
        self.http.headers["Referer"] = self.url

    def _lister(self, ressource: str) -> list[dict]:
        return self._appel("GET", f"/api/v1/{ressource}/", params={"q": "(page_size:100)"})["result"]

    def base(self, nom: str, uri: str) -> int:
        corps = {"database_name": nom, "sqlalchemy_uri": uri, "expose_in_sqllab": True, "allow_dml": False}
        for b in self._lister("database"):
            if b["database_name"] == nom:
                self._appel("PUT", f"/api/v1/database/{b['id']}", json=corps)
                return b["id"]
        return self._appel("POST", "/api/v1/database/", json=corps)["id"]

    def jeu_de_donnees(self, base_id: int, schema: str | None, table: str) -> int:
        for d in self._lister("dataset"):
            if d["table_name"] == table and d.get("schema") == schema and d["database"]["id"] == base_id:
                return d["id"]
        return self._appel("POST", "/api/v1/dataset/", json={"database": base_id, "schema": schema,
                                                              "table_name": table})["id"]

    def tableau(self) -> int:
        corps = {"dashboard_title": TITRE_TABLEAU, "slug": SLUG_TABLEAU, "published": True}
        for t in self._lister("dashboard"):
            if t.get("slug") == SLUG_TABLEAU:
                return t["id"]
        return self._appel("POST", "/api/v1/dashboard/", json=corps)["id"]

    def graphique(self, g: Graphique, dataset_id: int, tableau_id: int) -> int:
        corps = {"slice_name": g.nom, "viz_type": g.type_superset, "datasource_id": dataset_id,
                 "datasource_type": "table", "description": g.description,
                 "params": json.dumps(parametres(g, dataset_id)), "dashboards": [tableau_id]}
        for c in self._lister("chart"):
            if c["slice_name"] == g.nom:
                self._appel("PUT", f"/api/v1/chart/{c['id']}", json=corps)
                return c["id"]
        return self._appel("POST", "/api/v1/chart/", json=corps)["id"]

    def disposer(self, tableau_id: int, graphiques: list[tuple[int, Graphique]]) -> None:
        metadonnees = {"label_colors": COULEURS, "color_scheme": "", "refresh_frequency": 0,
                       "timed_refresh_immune_slices": [], "expanded_slices": {}, "default_filters": "{}"}
        self._appel("PUT", f"/api/v1/dashboard/{tableau_id}", json={
            "position_json": json.dumps(mise_en_page(graphiques)), "json_metadata": json.dumps(metadonnees)})


def installer(superset: Superset, uri: str, schema: str | None = SCHEMA) -> str:
    """Crée tout ; renvoie l'adresse du tableau de bord."""
    base_id = superset.base(NOM_BASE, uri)
    jeux = {table: superset.jeu_de_donnees(base_id, schema, table) for table in TABLES}
    tableau_id = superset.tableau()
    crees = [(superset.graphique(g, jeux[g.table], tableau_id), g) for g in GRAPHIQUES]
    superset.disposer(tableau_id, crees)
    return f"{superset.url}/superset/dashboard/{SLUG_TABLEAU}/"


def main(argv=None) -> int:  # pragma: no cover - nécessite Superset
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default=os.getenv("SUPERSET_URL", "http://localhost:8088"))
    parser.add_argument("--utilisateur", default=os.getenv("SUPERSET_ADMIN_USER", "admin"))
    parser.add_argument("--uri", help="autre base que l'entrepôt PostgreSQL (tests)")
    parser.add_argument("--schema", default=SCHEMA, help="vide pour une base sans schéma (SQLite)")
    args = parser.parse_args(argv)
    mot_de_passe = os.getenv("SUPERSET_ADMIN_PASSWORD")
    if not mot_de_passe:
        print("SUPERSET_ADMIN_PASSWORD manquant dans .env.", file=sys.stderr)
        return 1
    try:
        superset = Superset(args.url)
        superset.connecter(args.utilisateur, mot_de_passe)
        adresse = installer(superset, args.uri or uri_entrepot(), args.schema or None)
    except (ErreurSuperset, httpx.HTTPError) as exc:
        print(f"Échec : {exc}", file=sys.stderr)
        return 1
    print(f"Tableau de bord prêt : {adresse}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
