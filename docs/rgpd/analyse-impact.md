# Analyse d'impact (AIPD, article 35) — synthèse

Pourquoi une AIPD : FraudGuard évalue de façon systématique les paiements de nombreuses personnes
et peut refuser un paiement automatiquement. Ce type de traitement (profilage à grande échelle
avec effet important) fait partie de ceux pour lesquels une analyse d'impact est attendue.

Cette synthèse est une base de travail pour le POC, à compléter avec le DPO de la banque.

## Description

Flux : paiement → Kafka (pseudonymisé) → décision de l'API → alerte (MongoDB) → analyste.
Données : voir le registre. Pas de données sensibles au sens de l'article 9.

## Nécessité et proportionnalité

- Finalités précises (détecter la fraude, enquêter) et bases légales identifiées.
- Données limitées au nécessaire : pas d'identité dans les flux, position remplacée par une distance.
- Identité consultée seulement avec un motif, et tracée.
- Durées de conservation définies (registre).
- Droits des personnes organisés (page RGPD, procédure).

## Risques et mesures

Risque 1 — Accès illégitime à l'identité d'un client (curiosité d'un employé).
Gravité : importante. Mesures : masquage par rôle, motif obligatoire, audit en ajout seul,
déconnexion après 15 min. Risque résiduel : faible.

Risque 2 — Fuite du Data Lake ou de Kafka.
Gravité : limitée, car pas d'identité ni de numéro de carte. Mesures : pseudonymisation HMAC,
chiffrement en transit et au repos (production), accès réservés. Risque résiduel : faible,
à condition que le sel `CARD_SALT` ne fuite pas en même temps.

Risque 3 — Ré-identification par le `card_id`.
Gravité : importante si le sel fuite, car on peut alors relier un `card_id` à un numéro de carte.
Mesures : sel hors de Git, dans un coffre de secrets en production, changement du sel en cas de doute.
À prévoir : rotation du sel et durée de vie limitée des données pseudonymisées. Risque résiduel : modéré.

Risque 4 — Refus injustifié d'un paiement (faux positif).
Gravité : importante pour la personne (paiement bloqué, gêne). Mesures : zone 3D Secure avant le refus,
revue humaine des alertes, raisons expliquées, réglage des seuils avec simulation, suivi de la précision
et du rappel (page Importer). Risque résiduel : modéré, à suivre avec les mesures du modèle (M5).

Risque 5 — Biais du modèle (certaines personnes plus souvent refusées).
Gravité : importante. Mesures : le modèle n'utilise ni sexe, ni nom, ni métier ; la tranche d'âge et
la taille de la ville sont à surveiller. À prévoir : comparer les taux de refus par tranche d'âge et par
taille de ville avant toute mise en production (M5). Risque résiduel : à mesurer.

Risque 6 — Mélange des données de deux banques.
Gravité : importante. Mesures : `tenant_id` pris dans le jeton uniquement, filtre sur chaque requête,
réponse 404 pour une autre banque, index MongoDB par banque. Risque résiduel : faible.

## Conclusion

Avec les mesures en place, les risques sont acceptables pour un POC sur données fictives.
Avant une mise en production, il faut : valider les durées de conservation, mettre le sel et les clés
dans un coffre de secrets, mesurer les biais du modèle, et faire relire cette analyse par le DPO.
