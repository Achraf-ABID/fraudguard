# Droits des personnes (articles 12 à 22)

Les demandes sont traitées par un superviseur sur la page RGPD du site. Chaque demande est
enregistrée (`rgpd_demandes`) et tracée dans le journal d'audit.

Délai de réponse : un mois après la réception de la demande (art. 12.3), prolongeable de deux mois
si la demande est complexe, en prévenant la personne.

Avant toute réponse : vérifier l'identité du demandeur par la procédure habituelle de la banque
(espace client, agence). FraudGuard ne fait pas cette vérification.

## Droit d'accès (article 15)

1. Le superviseur ouvre la page RGPD, saisit le numéro du client, clique sur « Préparer l'export ».
2. L'API (`POST /rgpd/{client_id}/export`) renvoie un fichier JSON avec toutes les données :
   identité, cartes, paiements, alertes.
3. Le fichier est remis au client par un canal sûr (espace client), jamais par e-mail en clair.

Le client doit aussi recevoir : les finalités, les destinataires, les durées de conservation
(voir le registre) et l'explication de la décision automatisée (plus bas).

## Droit de rectification (article 16)

Les données d'identité viennent du système de la banque : la rectification se fait là-bas, puis
la base clients est mise à jour. Les paiements ne se rectifient pas (ce sont des faits).

## Droit à l'effacement (article 17)

1. Le superviseur saisit le numéro du client et le motif (ex. « demande écrite du 30/11/2026 »),
   puis confirme.
2. L'API (`POST /rgpd/{client_id}/erase`) supprime l'identité et le lien entre les cartes et le client.
3. Les paiements et les alertes restent, sans lien avec une personne nommée : la banque doit les
   garder au titre de ses obligations légales (exception de l'art. 17.3.b).
4. La demande et la ligne d'audit sont conservées comme preuve.

Limite à connaître : le `card_id` reste calculable à partir du numéro de carte tant que le sel existe.
Les données restantes sont donc pseudonymisées, pas anonymes. Voir l'analyse d'impact.

## Droit d'opposition (article 21)

La détection de fraude repose en partie sur une obligation légale : une personne ne peut pas
demander que ses paiements échappent à toute surveillance. Pour la partie fondée sur l'intérêt
légitime, la banque examine la demande au cas par cas.

## Décision automatisée (article 22)

Le score peut refuser un paiement sans intervention humaine : c'est une décision automatisée
qui a un effet important pour la personne. Elle est permise parce qu'elle est nécessaire au
contrat de carte et encadrée par la réglementation des paiements, à condition de prévoir des garanties :

- Un humain peut intervenir : un analyste revoit chaque alerte (page Alertes) et peut la classer
  en fausse alerte.
- La personne peut contester : par le service client de la banque, qui transmet à l'équipe fraude.
- La décision est expliquée : chaque alerte garde les 3 raisons principales du score, en langage
  clair (« Paiement de nuit », « Montant 6× la moyenne »), et la version du modèle.
- Le cas intermédiaire ne bloque pas : entre les deux seuils, le client confirme lui-même
  (3D Secure) au lieu d'être refusé.
- Les seuils sont réglés par un superviseur, avec simulation avant application et trace dans l'audit.
