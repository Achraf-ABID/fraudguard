"""Réseau client – carte – marchand pour GET /graph/{id} (M2-12), lu dans Neo4j (M3-09, batch/GRAPHE.md).

Le dépôt renvoie des lignes brutes (client_id, marchand_id, risque du marchand, nb de paiements) ;
la route ajoute les libellés masqués selon le rôle et le risque des clients (alertes ouvertes).

Isolation : chaque nœud Neo4j a une clé `<banque>|<id>` et chaque requête filtre aussi par
`tenant_id` ; la banque vient toujours du jeton.
"""

from __future__ import annotations

import os

# Lignes : {"client_id": int, "marchand_id": str, "risque": str | None, "nb": int}

REQUETES = {
    ("client", 1): """
MATCH (c:Client {cle: $cle})-[:POSSEDE]->(:Carte)-[p:A_PAYE]->(m:Marchand {tenant_id: $tenant})
WITH c, m, sum(p.nb) AS nb
ORDER BY nb DESC, m.marchand_id LIMIT $limit
RETURN c.client_id AS client_id, m.marchand_id AS marchand_id, m.risque AS risque, nb""",
    ("client", 2): """
MATCH (c:Client {cle: $cle})-[:POSSEDE]->(:Carte)-[:A_PAYE]->(m:Marchand {tenant_id: $tenant})
WITH DISTINCT c, m
MATCH (m)<-[p:A_PAYE]-(:Carte)<-[:POSSEDE]-(autre:Client {tenant_id: $tenant})
WHERE autre <> c
WITH autre, m, sum(p.nb) AS nb
ORDER BY nb DESC, autre.client_id LIMIT $limit
RETURN autre.client_id AS client_id, m.marchand_id AS marchand_id, m.risque AS risque, nb""",
    ("marchand", 1): """
MATCH (m:Marchand {cle: $cle})<-[p:A_PAYE]-(:Carte)<-[:POSSEDE]-(c:Client {tenant_id: $tenant})
WITH c, m, sum(p.nb) AS nb
ORDER BY nb DESC, c.client_id LIMIT $limit
RETURN c.client_id AS client_id, m.marchand_id AS marchand_id, m.risque AS risque, nb""",
    ("marchand", 2): """
MATCH (m:Marchand {cle: $cle})<-[:A_PAYE]-(:Carte)<-[:POSSEDE]-(c:Client {tenant_id: $tenant})
WITH DISTINCT m, c
MATCH (c)-[:POSSEDE]->(:Carte)-[p:A_PAYE]->(autre:Marchand {tenant_id: $tenant})
WHERE autre <> m
WITH c, autre, sum(p.nb) AS nb
ORDER BY nb DESC, autre.marchand_id LIMIT $limit
RETURN c.client_id AS client_id, autre.marchand_id AS marchand_id, autre.risque AS risque, nb""",
}

EXISTE = {
    "client": "MATCH (n:Client {cle: $cle}) RETURN n.client_id AS id LIMIT 1",
    "marchand": "MATCH (n:Marchand {cle: $cle}) RETURN n.marchand_id AS id, n.risque AS risque LIMIT 1",
}


class GrapheIndisponible(RuntimeError):
    """Neo4j ne répond pas : GET /graph renvoie 503."""


def cle(tenant_id: str, identifiant) -> str:
    """Même clé que batch/graphe.py (M3-09)."""
    return f"{tenant_id}|{identifiant}"


class GrapheNeo4j:
    def __init__(self, driver, base: str | None = None) -> None:
        self.driver, self.base = driver, base

    @classmethod
    def depuis_env(cls) -> GrapheNeo4j:
        """GRAPHE_URI (défaut bolt://localhost:7687) et NEO4J_AUTH (neo4j/mot-de-passe), comme batch/graphe.py."""
        from neo4j import GraphDatabase

        utilisateur, _, mot_de_passe = os.getenv("NEO4J_AUTH", "").partition("/")
        driver = GraphDatabase.driver(os.getenv("GRAPHE_URI", "bolt://localhost:7687"),
                                      auth=(utilisateur, mot_de_passe), connection_timeout=5)
        return cls(driver)

    def _lire(self, requete: str, **params) -> list[dict]:
        from neo4j.exceptions import Neo4jError, ServiceUnavailable

        try:
            with self.driver.session(database=self.base, default_access_mode="READ") as session:
                return [r.data() for r in session.run(requete, **params)]
        except (ServiceUnavailable, Neo4jError, OSError) as exc:
            raise GrapheIndisponible(type(exc).__name__) from exc

    def existe(self, tenant_id: str, type_: str, identifiant) -> dict | None:
        lignes = self._lire(EXISTE[type_], cle=cle(tenant_id, identifiant))
        return lignes[0] if lignes else None

    def voisinage(self, tenant_id: str, type_: str, identifiant, profondeur: int, limit: int) -> list[dict]:
        lignes = []
        for p in range(1, profondeur + 1):
            lignes += self._lire(REQUETES[(type_, p)], cle=cle(tenant_id, identifiant), tenant=tenant_id, limit=limit)
        return lignes

    def effacer_client(self, tenant_id: str, client_id: int) -> bool:
        """RGPD : retire tout de suite le nœud Client (ses cartes deviennent anonymes) sans attendre l'export."""
        from neo4j.exceptions import Neo4jError, ServiceUnavailable

        try:
            with self.driver.session(database=self.base, default_access_mode="WRITE") as session:
                resume = session.run("MATCH (c:Client {cle: $cle, tenant_id: $tenant}) DETACH DELETE c",
                                     cle=cle(tenant_id, client_id), tenant=tenant_id).consume()
                return resume.counters.nodes_deleted > 0
        except (ServiceUnavailable, Neo4jError, OSError) as exc:
            raise GrapheIndisponible(type(exc).__name__) from exc

    def ping(self) -> bool:
        try:
            self._lire("RETURN 1 AS ok")
            return True
        except GrapheIndisponible:
            return False


class GrapheMemoire:
    """Même comportement, à partir de paiements agrégés (tests, démonstration sans Neo4j)."""

    def __init__(self) -> None:
        self.cartes: dict[tuple[str, str], int | None] = {}  # (banque, card_id) -> client_id
        self.paiements: dict[tuple[str, str, str], int] = {}  # (banque, card_id, marchand) -> nb
        self.marchands: dict[tuple[str, str], str | None] = {}  # (banque, marchand) -> risque

    def ajouter(self, tenant_id: str, client_id: int | None, card_id: str, marchand_id: str, nb: int = 1,
                risque: str | None = None) -> None:
        self.cartes[(tenant_id, card_id)] = client_id
        self.marchands.setdefault((tenant_id, marchand_id), risque)
        cle_p = (tenant_id, card_id, marchand_id)
        self.paiements[cle_p] = self.paiements.get(cle_p, 0) + nb

    def _liens(self, tenant_id: str) -> dict[tuple[int, str], int]:
        liens: dict[tuple[int, str], int] = {}
        for (t, card, m), nb in self.paiements.items():
            client = self.cartes.get((t, card))
            if t == tenant_id and client is not None:
                liens[(client, m)] = liens.get((client, m), 0) + nb
        return liens

    def existe(self, tenant_id, type_, identifiant) -> dict | None:
        if type_ == "client":
            ok = any(t == tenant_id and c == int(identifiant) for (t, _), c in self.cartes.items())
            return {"id": int(identifiant)} if ok else None
        if (tenant_id, identifiant) in self.marchands:
            return {"id": identifiant, "risque": self.marchands[(tenant_id, identifiant)]}
        return None

    def voisinage(self, tenant_id, type_, identifiant, profondeur, limit) -> list[dict]:
        liens = self._liens(tenant_id)

        def ligne(c, m, nb):
            return {"client_id": c, "marchand_id": m, "risque": self.marchands.get((tenant_id, m)), "nb": nb}

        def tri(lignes, cle_secondaire):
            return sorted(lignes, key=lambda x: (-x["nb"], x[cle_secondaire]))[:limit]

        if type_ == "client":
            centre = int(identifiant)
            directs = tri([ligne(c, m, nb) for (c, m), nb in liens.items() if c == centre], "marchand_id")
            resultat = directs
            if profondeur >= 2:
                marchands = {x["marchand_id"] for x in self._tous(liens, client=centre)}
                resultat = directs + tri([ligne(c, m, nb) for (c, m), nb in liens.items()
                                          if m in marchands and c != centre], "client_id")
            return resultat
        directs = tri([ligne(c, m, nb) for (c, m), nb in liens.items() if m == identifiant], "client_id")
        resultat = directs
        if profondeur >= 2:
            clients = {c for (c, m) in liens if m == identifiant}
            resultat = directs + tri([ligne(c, m, nb) for (c, m), nb in liens.items()
                                      if c in clients and m != identifiant], "marchand_id")
        return resultat

    def effacer_client(self, tenant_id, client_id) -> bool:
        cartes = [k for k, c in self.cartes.items() if k[0] == tenant_id and c == client_id]
        for k in cartes:
            self.cartes[k] = None  # la carte reste, sans propriétaire : anonyme
        return bool(cartes)

    @staticmethod
    def _tous(liens, client):
        return [{"marchand_id": m} for (c, m) in liens if c == client]

    def ping(self) -> bool:
        return True
