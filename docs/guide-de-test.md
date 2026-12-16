# Guide de test

Ce guide permet de vérifier FraudGuard page par page, en une trentaine de minutes. Toutes les données sont fictives (jeu Sparkov, aucune personne réelle).

## 1. Accès

Trois façons d'ouvrir le site, de la plus complète à la plus simple :

1. **En ligne** : `https://<domaine>`, l'adresse remise par l'équipe avec ce guide. Grafana est sur `https://grafana.<domaine>`.
2. **En local** : suivre « Lancer le projet en local » dans le README, puis `python -m streamlit run app/main.py` et ouvrir http://localhost:8501.
3. **Version de secours**, sans infrastructure : https://marouaamiri-fraudguard-appmain-featurem4-16-version-de-s-sv4eb4.streamlit.app. Elle tourne en mode démo et n'a que 4 pages : Tableau de bord, Tester un paiement, Clients et Scénarios.

Le bandeau « Données fictives » en haut de chaque page indique d'où viennent les données. En mode démo, on choisit son rôle sur la page de connexion, sans mot de passe.

## 2. Comptes

La connexion passe par Keycloak. Il y a un compte par rôle, et chaque rôle voit un menu différent :

- `testeur` : tester le modèle (Tester, Scénarios, Importer), lire les alertes, les clients et le réseau, données masquées.
- `analyste` : en plus, traiter les alertes et bloquer une carte.
- `superviseur` : en plus, Réglages des seuils, Journal d'audit et RGPD.
- `admin-tech` : Tableau de bord, Indicateurs, Supervision technique et Aide uniquement, sans aucune donnée client.

En local, les mots de passe sont dans `deploy/keycloak/README.md`. En ligne, ils sont différents et l'équipe les transmet à part.

## 3. Parcours conseillé

Chaque étape dit quoi faire, puis ce qu'on doit voir.

### Avec le compte testeur

1. **Tableau de bord** : les chiffres du jour (paiements analysés, alertes à traiter, taux de refus, latence p95).
2. **Tester un paiement** : choisir un commerce, un montant et une heure, puis « Analyser le paiement ».
   On voit la décision (accepter, 3-D Secure ou refuser), le score sur une jauge avec les deux seuils, et trois raisons en français.
   Essai parlant : 950 $ en ligne à 2 h du matin, qui doit donner au moins un 3-D Secure.
3. **Scénarios** : lancer les 5 scénarios un par un.
   Pour chaque étape, la page affiche la décision obtenue à côté de la décision attendue. Les 19 étapes sont conformes.
   L'avant-dernier scénario, « Très petits paiements de nuit », est une limite connue du modèle : c'est voulu qu'il passe.
4. **Importer un fichier** : déposer un CSV au format Sparkov (par exemple un extrait de `fraudTest.csv` de Kaggle, 100 000 lignes et 20 Mo au maximum), puis « Analyser le fichier ».
   Le fichier est vérifié avant l'envoi. On obtient la répartition des décisions et, si la colonne `is_fraud` est présente, la précision et le rappel.

### Avec le compte analyste

5. **Alertes** : ouvrir une alerte. On voit le score, les raisons et le contexte de la carte.
   Les alertes viennent du flux Kafka : si la liste est vide, le simulateur de paiements n'a pas encore tourné. Un essai sur « Tester un paiement » ne crée pas d'alerte, sauf en mode démo.
   Choisir un verdict (fraude confirmée ou fausse alerte), ajouter un commentaire, puis « Enregistrer ». L'alerte change de statut.
   « Bloquer la carte » bloque la carte tout de suite : le paiement suivant sur cette carte est refusé.
6. **Clients** : rechercher un client. Pour l'analyste, un motif de consultation est obligatoire. La fiche reste fermée tant qu'on n'active pas « Ouvrir la fiche ».
   Les données personnelles sont masquées selon le rôle. Chaque ouverture de fiche est tracée.
7. **Réseau** : partir d'un numéro client ou du nom d'un commerçant pour voir les clients et les commerçants liés (graphe Neo4j). « Élargi » ajoute un niveau de plus.

### Avec le compte superviseur

8. **Réglages des seuils** : changer les seuils, puis « Simuler sur les dernières 24 h ».
   La page montre l'effet : combien de paiements passent en 3-D Secure ou en refus, et le coût estimé.
   « Appliquer ces seuils » les met en service. La carte « Dernier réglage » affiche la date, l'heure et l'auteur.
9. **Journal d'audit** : filtrer par action. On retrouve les étapes précédentes : l'ouverture de fiche (étape 6), le verdict (étape 5) et le changement de seuils (étape 8).
   Le journal est en ajout seul : rien ne peut y être modifié.
10. **RGPD** : saisir un numéro de client, puis « Préparer l'export » pour télécharger toutes ses données.
    L'effacement demande un motif. Ensuite, le client n'existe plus (sa fiche est introuvable), ses paiements restent sans lien avec lui, et l'effacement apparaît dans l'audit.

### Avec le compte admin-tech

11. Vérifier que le menu ne propose ni Alertes, ni Clients, ni Réseau : l'admin n'a aucun accès aux données clients.
12. **Indicateurs** : en local, un bouton ouvre le tableau de bord Superset et ses 9 indicateurs (agrégats par banque et par jour). Superset n'est pas encore déployé en ligne : la page l'indique. En mode démo, les indicateurs sont calculés sur les données fictives.
13. **Supervision technique** : le tableau Grafana intégré au site (latence p95 de /score avec l'objectif de 200 ms, débit des décisions, retard Kafka).
    Pour voir les courbes bouger, lancer le test de charge : `locust -f tests/load/locustfile.py`.

## 4. Ce qu'on attend

- Objectif : 500 décisions par seconde, p95 sous 200 ms. Premières mesures sur une machine de développement à 2 processeurs, avec le modèle à règles : 548 par seconde et 150 ms avec l'API en mémoire (objectif atteint), 361 par seconde et 250 ms avec Redis (objectif manqué, machine saturée). Sur le serveur en ligne (2 processeurs pour toute la plateforme, 16/12/2026) : 64,7 par seconde, la machine est la limite ; hors charge, une décision prend 23 ms au p95 dans l'API.
- Au même nombre d'alertes, le modèle trouve 99,5 % des fraudes, contre 67 % pour les règles métier (période jamais vue).
- Seuils réglés par le coût : coût total réduit de 62 % par rapport aux seuils 0,5 / 0,85.
- Aucune page n'affiche de donnée personnelle non masquée sans que ce soit tracé.

## 5. En cas de problème

- La page affiche une erreur de l'API : vérifier que l'API répond sur `/health`, puis se reconnecter (la session expire après 15 minutes sans action).
- Le cadre Grafana reste vide : cliquer sur « Ouvrir dans Grafana » pour l'ouvrir dans un nouvel onglet.
- Si l'infrastructure ne répond pas du tout : utiliser la version de secours (point 1.3).
