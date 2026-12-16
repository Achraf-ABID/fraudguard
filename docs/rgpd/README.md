# RGPD — FraudGuard

Dossier tenu par M4 (Maroua) et M2 (Achraf). Il décrit comment FraudGuard traite les données
personnelles et comment le code respecte le RGPD.

Contexte : FraudGuard est un POC universitaire. Les données utilisées (Sparkov) sont entièrement
fictives. Ces documents sont rédigés comme si le service était déployé pour une vraie banque,
pour montrer ce qu'il faudrait faire et ce qui est déjà en place dans le code.

## Les documents

1. [Registre des traitements](registre-des-traitements.md) — article 30 : quoi, pourquoi, sur quelle base légale, combien de temps.
2. [Mesures de protection](mesures-de-protection.md) — articles 25 et 32 : minimisation, chiffrement, masquage, audit, avec le fichier du dépôt qui les met en œuvre.
3. [Droits des personnes](droits-des-personnes.md) — articles 12 à 22 : accès, effacement, opposition, et décision automatisée.
4. [Analyse d'impact (AIPD)](analyse-impact.md) — article 35 : risques pour les personnes et réponses apportées.

## Ce qui reste à décider en équipe

- Les durées de conservation proposées (marquées « à valider ») avec l'encadrant.
- Le motif de consultation : obligatoire aussi pour le superviseur ? (point ouvert de `docs/api.md`)
- Qui joue le rôle de DPO pour la démonstration.

## Mettre à jour

Tout nouveau stockage de données (une table, un topic, une collection, un fichier S3) doit être
ajouté au registre et aux mesures dans la même PR.
