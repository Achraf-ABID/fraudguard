"""Export du graphe client – carte – marchand vers Neo4j (M3-09).

Construit, à partir de Silver, de Gold et de la base clients, le réseau des paiements :

    (:Client)-[:POSSEDE]->(:Carte)-[:A_PAYE {nb, montant_total, fraudes_connues, ...}]->(:Marchand)

puis l'écrit dans Neo4j. L'API (GET /graph/{id}, M2-12) et la page Réseau (M4-10) l'interrogent
pour repérer un commerçant compromis : plusieurs cartes fraudées qui ont toutes payé au même endroit.

RGPD : aucun nom, aucune adresse, aucun numéro de carte dans Neo4j. Un client n'est qu'un numéro
(client_id), une carte qu'un code caché (card_id, HMAC) ; l'API masque les libellés selon le rôle.
Après un effacement RGPD, le client disparaît de la base clients : l'export suivant le retire du
graphe, et ses cartes restent sans propriétaire (anonymes).

Relancer ne crée pas de doublon : nœuds et liens sont fusionnés (MERGE), et ce qui n'existe plus
dans les données est supprimé. Mode d'emploi : batch/GRAPHE.md.
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd

LOT = 5000  # éléments envoyés à Neo4j par requête
SEUILS_RISQUE = ((0.05, "eleve"), (0.01, "moyen"))  # taux de fraude lissé du marchand ; en dessous : faible
COLONNES = {
    "clients": ["cle", "tenant_id", "client_id", "nb_cartes"],
    "cartes": ["cle", "tenant_id", "card_id", "client_cle"],
    "marchands": ["cle", "tenant_id", "marchand_id", "categorie", "nb_paiements", "fraudes_connues", "taux_fraude",
                  "risque"],
    "a_paye": ["carte_cle", "marchand_cle", "tenant_id", "nb", "montant_total", "fraudes_connues", "premier",
               "dernier"],
}


def cle(tenant_id, identifiant) -> str:
    """Identifiant unique d'un nœud dans Neo4j : la banque fait partie de la clé (isolation des banques)."""
    return f"{tenant_id}|{identifiant}"


def risque(taux: float | None) -> str | None:
    if taux is None or pd.isna(taux):
        return None
    for seuil, niveau in SEUILS_RISQUE:
        if taux >= seuil:
            return niveau
    return "faible"


# ------------------------------------------------------------------ construction (pandas)

def construire(tx: pd.DataFrame, cartes_clients: pd.DataFrame, etiquettes: pd.DataFrame | None = None,
               taux: pd.DataFrame | None = None) -> dict[str, pd.DataFrame]:
    """Les nœuds et les liens du graphe, en tables.

    tx : silver/transactions ; cartes_clients : (tenant_id, card_id, client_id) de la base clients ;
    etiquettes : gold/etiquettes (fraudes connues) ; taux : gold/taux_fraude_commercant (dernière nuit).
    """
    tx = tx.drop_duplicates(["tenant_id", "transaction_id"])
    p = tx[["tenant_id", "transaction_id", "card_id", "merchant", "category", "amount", "event_time"]].copy()
    p["event_time"] = pd.to_datetime(p["event_time"])
    if p["event_time"].dt.tz is not None:  # l'heure est gardée telle quelle, jamais convertie
        p["event_time"] = p["event_time"].dt.tz_convert("UTC").dt.tz_localize(None)
    if etiquettes is not None and not etiquettes.empty:
        p = p.merge(etiquettes[["tenant_id", "transaction_id", "is_fraud"]], on=["tenant_id", "transaction_id"],
                    how="left")
        p["fraude"] = p["is_fraud"].fillna(0).astype(int)
    else:
        p["fraude"] = 0

    # Liens carte -> marchand
    a = p.groupby(["tenant_id", "card_id", "merchant"], sort=True).agg(
        nb=("transaction_id", "size"), montant_total=("amount", "sum"), fraudes_connues=("fraude", "sum"),
        premier=("event_time", "min"), dernier=("event_time", "max")).reset_index()
    a["montant_total"] = a["montant_total"].round(2)
    a["carte_cle"] = [cle(t, c) for t, c in zip(a["tenant_id"], a["card_id"], strict=True)]
    a["marchand_cle"] = [cle(t, m) for t, m in zip(a["tenant_id"], a["merchant"], strict=True)]
    a["premier"] = a["premier"].dt.strftime("%Y-%m-%dT%H:%M:%S")
    a["dernier"] = a["dernier"].dt.strftime("%Y-%m-%dT%H:%M:%S")

    # Marchands
    m = p.groupby(["tenant_id", "merchant"], sort=True).agg(
        categorie=("category", lambda s: s.astype(str).mode().iat[0]), nb_paiements=("transaction_id", "size"),
        fraudes_connues=("fraude", "sum")).reset_index()
    if taux is not None and not taux.empty:
        dernier = taux[taux["date_calcul"].astype(str) == taux["date_calcul"].astype(str).max()]
        m = m.merge(dernier[["tenant_id", "merchant", "taux_fraude"]], on=["tenant_id", "merchant"], how="left")
    else:
        m["taux_fraude"] = np.nan
    m["risque"] = m["taux_fraude"].map(risque)
    m["cle"] = [cle(t, x) for t, x in zip(m["tenant_id"], m["merchant"], strict=True)]
    m = m.rename(columns={"merchant": "marchand_id"})

    # Cartes (celles qui ont payé, et celles de la base clients) et leurs propriétaires
    proprietaires = cartes_clients[["tenant_id", "card_id", "client_id"]].drop_duplicates(["tenant_id", "card_id"])
    c = pd.concat([p[["tenant_id", "card_id"]], proprietaires[["tenant_id", "card_id"]]]).drop_duplicates()
    c = c.merge(proprietaires, on=["tenant_id", "card_id"], how="left")
    c["cle"] = [cle(t, x) for t, x in zip(c["tenant_id"], c["card_id"], strict=True)]
    c["client_cle"] = [None if pd.isna(k) else cle(t, int(k))
                       for t, k in zip(c["tenant_id"], c["client_id"], strict=True)]

    cl = proprietaires.groupby(["tenant_id", "client_id"], sort=True).size().rename("nb_cartes").reset_index()
    cl["client_id"] = cl["client_id"].astype(int)
    cl["cle"] = [cle(t, k) for t, k in zip(cl["tenant_id"], cl["client_id"], strict=True)]

    return {
        "clients": cl[COLONNES["clients"]].reset_index(drop=True),
        "cartes": c.sort_values("cle")[COLONNES["cartes"]].reset_index(drop=True),
        "marchands": m[COLONNES["marchands"]].reset_index(drop=True),
        "a_paye": a[COLONNES["a_paye"]].reset_index(drop=True),
    }


def lignes(df: pd.DataFrame) -> list[dict]:
    """Lignes prêtes pour Neo4j : NaN -> null, types numpy -> types Python."""
    propre = df.astype(object).where(df.notna(), None)
    return [{k: (v.item() if isinstance(v, np.generic) else v) for k, v in r.items()}
            for r in propre.to_dict(orient="records")]


# ------------------------------------------------------------------ écriture (Neo4j)

CONTRAINTES = [
    "CREATE CONSTRAINT client_cle IF NOT EXISTS FOR (n:Client) REQUIRE n.cle IS UNIQUE",
    "CREATE CONSTRAINT carte_cle IF NOT EXISTS FOR (n:Carte) REQUIRE n.cle IS UNIQUE",
    "CREATE CONSTRAINT marchand_cle IF NOT EXISTS FOR (n:Marchand) REQUIRE n.cle IS UNIQUE",
    "CREATE INDEX client_tenant IF NOT EXISTS FOR (n:Client) ON (n.tenant_id)",
    "CREATE INDEX carte_tenant IF NOT EXISTS FOR (n:Carte) ON (n.tenant_id)",
    "CREATE INDEX marchand_tenant IF NOT EXISTS FOR (n:Marchand) ON (n.tenant_id)",
]

REQUETES = {
    "clients": """
UNWIND $lignes AS l
MERGE (n:Client {cle: l.cle})
SET n.tenant_id = l.tenant_id, n.client_id = l.client_id, n.nb_cartes = l.nb_cartes, n.maj = $maj""",
    "marchands": """
UNWIND $lignes AS l
MERGE (n:Marchand {cle: l.cle})
SET n.tenant_id = l.tenant_id, n.marchand_id = l.marchand_id, n.categorie = l.categorie,
    n.nb_paiements = l.nb_paiements, n.fraudes_connues = l.fraudes_connues, n.taux_fraude = l.taux_fraude,
    n.risque = l.risque, n.maj = $maj""",
    "cartes": """
UNWIND $lignes AS l
MERGE (n:Carte {cle: l.cle})
SET n.tenant_id = l.tenant_id, n.card_id = l.card_id, n.maj = $maj
WITH n, l
OPTIONAL MATCH (ancien:Client)-[r:POSSEDE]->(n)
WHERE ancien.cle <> l.client_cle OR l.client_cle IS NULL
DELETE r
WITH DISTINCT n, l WHERE l.client_cle IS NOT NULL
MATCH (c:Client {cle: l.client_cle})
MERGE (c)-[p:POSSEDE]->(n)
SET p.maj = $maj""",
    "a_paye": """
UNWIND $lignes AS l
MATCH (c:Carte {cle: l.carte_cle})
MATCH (m:Marchand {cle: l.marchand_cle})
MERGE (c)-[r:A_PAYE]->(m)
SET r.tenant_id = l.tenant_id, r.nb = l.nb, r.montant_total = l.montant_total,
    r.fraudes_connues = l.fraudes_connues, r.premier = l.premier, r.dernier = l.dernier, r.maj = $maj""",
}

# Ce qui n'a pas été vu lors de cet export n'existe plus dans les données : on le retire
NETTOYAGE = [
    "MATCH (:Carte {tenant_id: $tenant})-[r:A_PAYE]->() WHERE r.maj <> $maj DELETE r",
    "MATCH (n:Client {tenant_id: $tenant}) WHERE n.maj <> $maj DETACH DELETE n",
    "MATCH (n:Carte {tenant_id: $tenant}) WHERE n.maj <> $maj DETACH DELETE n",
    "MATCH (n:Marchand {tenant_id: $tenant}) WHERE n.maj <> $maj DETACH DELETE n",
]

ORDRE = ("clients", "marchands", "cartes", "a_paye")  # les liens après les nœuds qu'ils relient


def ecrire(driver, graphe: dict[str, pd.DataFrame], maj: str, lot: int = LOT, base: str | None = None) -> dict:
    """Écrit le graphe dans Neo4j par paquets, puis retire ce qui a disparu. Renvoie les volumes écrits."""
    volumes = {}
    with driver.session(database=base) as session:
        for requete in CONTRAINTES:
            session.run(requete).consume()
        for nom in ORDRE:
            donnees = lignes(graphe[nom])
            for i in range(0, len(donnees), lot):
                session.execute_write(lambda tx, d=donnees[i:i + lot], q=REQUETES[nom]:
                                      tx.run(q, lignes=d, maj=maj).consume())
            volumes[nom] = len(donnees)
        banques = sorted(set().union(*(set(graphe[n]["tenant_id"]) for n in ORDRE)))
        for tenant in banques:
            for requete in NETTOYAGE:
                session.execute_write(lambda tx, q=requete, t=tenant: tx.run(q, tenant=t, maj=maj).consume())
    return volumes


VERIFICATIONS = {
    "noeuds": "MATCH (n) WHERE n.tenant_id = $tenant RETURN labels(n)[0] AS type, count(*) AS nb ORDER BY type",
    "liens": "MATCH (:Carte {tenant_id: $tenant})-[r]->() RETURN type(r) AS type, count(*) AS nb ORDER BY type",
    "marchands_a_risque": """
MATCH (c:Carte {tenant_id: $tenant})-[r:A_PAYE]->(m:Marchand)
WHERE r.fraudes_connues > 0
RETURN m.marchand_id AS marchand, m.risque AS risque, count(DISTINCT c) AS cartes_fraudees
ORDER BY cartes_fraudees DESC LIMIT 5""",
}


def verifier(driver, tenant: str, base: str | None = None) -> dict[str, list[dict]]:
    with driver.session(database=base) as session:
        return {nom: [r.data() for r in session.run(q, tenant=tenant)] for nom, q in VERIFICATIONS.items()}


# ------------------------------------------------------------------ ligne de commande

def identifiants_neo4j() -> tuple[str, tuple[str, str]]:
    """GRAPHE_URI (défaut bolt://localhost:7687) et NEO4J_AUTH au format utilisateur/mot_de_passe.

    L'adresse ne s'appelle pas NEO4J_… : le conteneur Neo4j lit le même .env et prendrait toute
    variable NEO4J_… pour un réglage du serveur.
    """
    uri = os.getenv("GRAPHE_URI", "bolt://localhost:7687")
    auth = os.getenv("NEO4J_AUTH", "")
    if "/" not in auth:
        raise ValueError("NEO4J_AUTH manquant dans .env (format : neo4j/mot-de-passe)")
    utilisateur, mot_de_passe = auth.split("/", 1)
    return uri, (utilisateur, mot_de_passe)


def lire_cartes_clients(dsn: str) -> pd.DataFrame:
    import psycopg

    with psycopg.connect(dsn) as conn:
        rangs = conn.execute("SELECT tenant_id, card_id, client_id FROM cartes").fetchall()
    return pd.DataFrame(rangs, columns=["tenant_id", "card_id", "client_id"])


def main(argv=None) -> int:
    from ingestion.simulator import charger_env

    p = argparse.ArgumentParser(description="Exporte le graphe client – carte – marchand vers Neo4j (M3-09)")
    p.add_argument("--racine", help="dossier local du Data Lake, avec silver/ et gold/ (défaut : s3://<bucket>)")
    p.add_argument("--dsn", help="base clients PostgreSQL (défaut : variables POSTGRES_* du .env)")
    p.add_argument("--verifier", metavar="BANQUE", help="affiche ce que contient le graphe pour cette banque")
    p.add_argument("--base", help="base Neo4j (défaut : celle du serveur)")
    args = p.parse_args(argv)
    charger_env()

    try:
        uri, auth = identifiants_neo4j()
    except ValueError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    from neo4j import GraphDatabase

    if args.verifier:
        with GraphDatabase.driver(uri, auth=auth) as driver:
            for nom, rangs in verifier(driver, args.verifier, args.base).items():
                print(f"{nom} :")
                for r in rangs:
                    print("   ", r)
        return 0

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

    tx = charger(f"{racine}/silver/transactions", filesystem)
    if tx is None or tx.empty:
        print("silver/transactions : pas encore de données, rien à faire")
        return 0
    etiquettes = charger(f"{racine}/gold/etiquettes", filesystem)
    taux = charger(f"{racine}/gold/taux_fraude_commercant", filesystem)
    if taux is not None and "date_calcul" not in taux.columns:
        taux = None

    from api.depots_pg import dsn_depuis_env

    cartes_clients = lire_cartes_clients(args.dsn or dsn_depuis_env())
    graphe = construire(tx, cartes_clients, etiquettes, taux)
    maj = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with GraphDatabase.driver(uri, auth=auth) as driver:
        driver.verify_connectivity()
        volumes = ecrire(driver, graphe, maj, base=args.base)
    for nom, n in volumes.items():
        print(f"{nom} : {n} écrits")
    sans_client = int(graphe["cartes"]["client_cle"].isna().sum())
    if sans_client:
        print(f"({sans_client} cartes sans client dans la base clients : gardées, sans propriétaire)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
