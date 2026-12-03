# Graphe client – carte – marchand dans Neo4j (M3-09)

`batch/graphe.py` construit le réseau des paiements et l'écrit dans Neo4j. L'API (`GET /graph/{id}`, M2-12) et la page
Réseau (M4-10) l'interrogent pour repérer un **commerçant compromis** : plusieurs cartes fraudées qui ont toutes payé
au même endroit.

```
(:Client)-[:POSSEDE]->(:Carte)-[:A_PAYE]->(:Marchand)
```

| Élément | Propriétés | Vient de |
|---|---|---|
| `Client` | `cle`, `tenant_id`, `client_id`, `nb_cartes` | base clients (table `cartes`) |
| `Carte` | `cle`, `tenant_id`, `card_id` (HMAC) | Silver + base clients |
| `Marchand` | `cle`, `tenant_id`, `marchand_id` (nom Sparkov), `categorie`, `nb_paiements`, `fraudes_connues`, `taux_fraude`, `risque` | Silver + Gold |
| `POSSEDE` | — | base clients |
| `A_PAYE` | `tenant_id`, `nb`, `montant_total`, `fraudes_connues`, `premier`, `dernier` | Silver + `gold/etiquettes` |

- `cle` = `<banque>|<identifiant>` : unique, et deux banques n'ont jamais de nœud en commun.
- `risque` du marchand, d'après son taux de fraude lissé (`gold/taux_fraude_commercant`, dernière nuit) :
  **élevé** à partir de 5 %, **moyen** à partir de 1 %, sinon **faible** (moyenne de Sparkov : 0,5 %) ; vide sans taux.
- `fraudes_connues` ne compte que les fraudes dont l'étiquette est connue (30 jours, voir `docs/datalake.md`).
- `premier` / `dernier` : heure du porteur, jamais convertie.

## RGPD

Aucun nom, aucune adresse, aucun numéro de carte dans Neo4j : un client n'est qu'un numéro, une carte qu'un code
caché. L'API masque les libellés selon le rôle. Après un **effacement RGPD**, le client disparaît de la base clients :
l'export suivant le retire du graphe et ses cartes restent sans propriétaire (anonymes).

## Lancer (depuis la racine du dépôt)

1. Ajouter dans `.env` (jamais dans Git) :

```bash
NEO4J_AUTH=neo4j/un-mot-de-passe-solide   # 8 caractères au moins
# GRAPHE_URI=bolt://localhost:7687        # seulement si Neo4j n'est pas en local
```

2. Démarrer Neo4j, installer le pilote, exporter, vérifier :

```bash
docker compose -f deploy/compose/docker-compose.yml -f deploy/compose/docker-compose.graphe.yml up -d neo4j
pip install -r batch/requirements.txt
python -m batch.graphe                         # lit Silver, Gold et la base clients, écrit le graphe
python -m batch.graphe --verifier banque-demo  # nœuds, liens et marchands les plus touchés
```

Prérequis : Silver et Gold calculés (`batch/SILVER.md`, `batch/GOLD.md`) et la base clients chargée (`oltp/`).
Navigateur Neo4j : http://localhost:7474.

Relancer ne crée pas de doublon (`MERGE` sur `cle`) ; ce qui n'existe plus dans les données (client effacé, lien
disparu) est retiré. Les données sont envoyées par paquets de 5 000.

## Requêtes utiles (pour M2-12 et M4-10)

Réseau direct d'un client (`profondeur` 1 de `docs/api.md` § 12) : ses marchands, avec le nombre de paiements.

```cypher
MATCH (c:Client {cle: $banque + '|' + $client_id})-[:POSSEDE]->(:Carte)-[p:A_PAYE]->(m:Marchand)
RETURN m.marchand_id AS marchand, m.risque AS risque, sum(p.nb) AS nb
ORDER BY nb DESC LIMIT 100
```

Réseau élargi (`profondeur` 2) : les autres clients de ces marchands.

```cypher
MATCH (c:Client {cle: $banque + '|' + $client_id})-[:POSSEDE]->(:Carte)-[:A_PAYE]->(m:Marchand)
      <-[p:A_PAYE]-(:Carte)<-[:POSSEDE]-(autre:Client)
WHERE autre <> c
RETURN m.marchand_id AS marchand, autre.client_id AS client, sum(p.nb) AS nb
ORDER BY nb DESC LIMIT 100
```

Commerçants compromis : ceux où le plus de cartes fraudées ont payé.

```cypher
MATCH (c:Carte {tenant_id: $banque})-[p:A_PAYE]->(m:Marchand)
WHERE p.fraudes_connues > 0
RETURN m.marchand_id AS marchand, m.risque AS risque, count(DISTINCT c) AS cartes_fraudees
ORDER BY cartes_fraudees DESC LIMIT 10
```

Toujours filtrer par la banque du jeton (`$banque`) : c'est la règle d'isolation de `docs/api.md`.

## Tests

`tests/test_batch_graphe.py` : construction du graphe (liens, doublons, fraudes connues, risque, banques séparées,
cartes sans client, heure non convertie), données envoyées à Neo4j (par paquets, nœuds avant liens, nettoyage par
banque). Le test sur un vrai Neo4j (`FG_TEST_NEO4J_URI`, `FG_TEST_NEO4J_AUTH`) vérifie aussi la relance sans doublon et
l'effacement RGPD :

```bash
FG_TEST_NEO4J_URI=bolt://localhost:7687 FG_TEST_NEO4J_AUTH=neo4j/<mot-de-passe> pytest tests/test_batch_graphe.py
```
