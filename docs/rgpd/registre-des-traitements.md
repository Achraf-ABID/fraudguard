# Registre des traitements (article 30)

Responsable du traitement : la banque cliente (tenant), ex. `banque-demo`.
Sous-traitant : l'éditeur de FraudGuard (l'équipe), qui traite pour le compte de la banque.
Contact : le DPO de la banque. Pour le POC : l'équipe M4 / M2.
Transferts hors Union européenne : aucun. Tout est hébergé dans l'UE.

Les durées marquées « à valider » sont des propositions à confirmer avec l'encadrant.

---

## Traitement 1 — Détection de la fraude en temps réel

Finalité : décider pour chaque paiement par carte s'il est accepté, s'il demande une
authentification 3D Secure, ou s'il est refusé.

Bases légales :
- obligation légale (art. 6.1.c) : authentification forte et surveillance des opérations
  imposées aux banques par la directive sur les services de paiement (DSP2) ;
- intérêt légitime (art. 6.1.f) : protéger les clients et la banque contre la fraude.

Personnes concernées : les titulaires de carte de la banque.

Données :
- carte pseudonymisée (`card_id` = HMAC-SHA256 du numéro, avec un sel secret) ;
- montant, date et heure, catégorie et nom du commerçant, position du commerçant ;
- distance entre le domicile et le commerçant (calculée, la position du client n'est pas transmise) ;
- taille de la ville du client ;
- profil de la carte : nombre de paiements récents, montant moyen.

Données exclues : nom, prénom, adresse, date de naissance, métier, sexe, numéro de carte en clair
(contrat `contracts/transaction.avsc`).

Où : topics Kafka `transactions` et `decisions`, cache Redis, Data Lake S3 (Bronze, Silver, Gold).

Destinataires : le moteur de décision (API), les analystes fraude de la banque via les alertes.

Durée de conservation :
- Kafka : quelques jours (rétention technique du topic) — à valider ;
- Redis : le profil de la carte tant que la carte est active ;
- Data Lake : 5 ans après l'opération, durée de conservation des opérations imposée aux banques
  par la réglementation anti-blanchiment — à valider.

---

## Traitement 2 — Gestion des alertes et enquête

Finalité : permettre aux analystes de vérifier les paiements suspects, de confirmer une fraude
ou de classer une fausse alerte, et de bloquer une carte.

Bases légales : intérêt légitime (art. 6.1.f) et obligation légale (art. 6.1.c), comme le traitement 1.

Personnes concernées : titulaires de carte ayant une alerte ; analystes (traçabilité de leurs actions).

Données : le document d'alerte (`contracts/alert.schema.json`) — paiement, score, raisons, statut,
analyste qui a traité, commentaire. Pas d'identité dans l'alerte.

Où : MongoDB, collection `alerts` (service `alerts/`, M4-04, PR #14).

Destinataires : analystes et superviseurs de la banque concernée uniquement (isolation par `tenant_id`).

Durée de conservation — à valider :
- fausse alerte : 6 mois après le classement ;
- fraude confirmée : 5 ans après la clôture du dossier.

---

## Traitement 3 — Base clients

Finalité : relier une carte à son titulaire quand une enquête le justifie, et répondre aux
demandes RGPD.

Base légale : exécution du contrat de carte (art. 6.1.b).

Données : prénom, nom, adresse, date de naissance, métier (chiffrés) ; ville et tranche d'âge (en clair) ;
cartes (`card_id`, 4 derniers chiffres, statut).

Où : PostgreSQL (`oltp/schema.sql`). C'est la seule base qui contient des identités.

Destinataires : l'API uniquement ; l'affichage est masqué selon le rôle.

Durée de conservation : durée de la relation bancaire, puis effacement de l'identité
(les opérations restent conservées sous forme pseudonymisée, voir traitement 1).

---

## Traitement 4 — Journal d'audit

Finalité : savoir qui a consulté une fiche, bloqué une carte, traité une alerte, importé un fichier,
réglé les seuils ou répondu à une demande RGPD — et pour quel motif.

Base légale : obligation légale de sécurité (art. 32) et intérêt légitime (contrôle des accès).

Personnes concernées : les utilisateurs du site (analystes, superviseurs, testeurs).

Données : identifiant, rôle, action, objet, numéro de client, motif, date, adresse IP.

Où : PostgreSQL, table `audit_log`, en ajout seul.

Destinataires : superviseurs de la banque.

Durée de conservation : 1 an glissant — à valider. Les lignes sur des demandes RGPD sont gardées
5 ans comme preuve de la réponse — à valider.

---

## Traitement 5 — Demandes d'exercice des droits

Finalité : enregistrer et suivre les demandes d'accès et d'effacement.

Base légale : obligation légale (art. 6.1.c, articles 12 à 22 du RGPD).

Données : numéro de client, type de demande, statut, dates.

Où : PostgreSQL, table `rgpd_demandes`.

Durée de conservation : 5 ans après la réponse (preuve) — à valider.

---

## Traitement 6 — Test du modèle par import de fichier

Finalité : mesurer la qualité du modèle (précision, rappel) sur un fichier Sparkov.

Données : le fichier importé. Les colonnes d'identité sont ignorées et jamais stockées.

Durée de conservation : le temps du calcul. Seuls les chiffres agrégés sont renvoyés.
