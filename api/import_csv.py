"""POST /upload : décider pour un fichier Sparkov et, si `is_fraud` est présent, mesurer (docs/api.md § 11).

- Validation : ingestion/validation.py (M1-06). Un fichier invalide est refusé en entier.
- Transformation : ingestion/transform.py (M1-04) : mêmes champs que le topic « transactions »,
  les colonnes d'identité sont ignorées et ne sont jamais stockées.
- Décision : la même que /score, paiement par paiement **dans l'ordre chronologique**
  (l'historique de chaque carte se construit au fil du fichier, comme dans le flux réel).
  Avec le modèle de M5 (`scores_lot`), les features sont calculées dans l'ordre puis notées d'un seul coup :
  mêmes valeurs que `decider()` (aucune carte n'est bloquée dans un fichier importé, et la décision ne change
  pas l'historique), environ 50 fois plus vite. Le modèle à règles de secours passe par `decider()`.
- Ce que le modèle sait en production et que le fichier peut fournir (M5-07) :
  * tranche d'âge de la carte, calculée depuis `dob` en mémoire (la date de naissance n'est ni stockée
    ni renvoyée : seule la tranche, comme dans la fiche de carte de Redis) ;
  * taux de fraude des commerçants et des catégories : les tables du batch Gold (Redis, clés 3 et 4),
    passées par l'appelant (`taux`), sinon l'a priori du modèle.
- Métriques : ml/metrics.py (M5-07), `metriques_decisions()` : même format que la page « Importer un fichier ».
"""

from __future__ import annotations

import csv
import io
import os

from api.cartes import EtatCartesMemoire
from api.decision import appliquer_seuils, decider, features_en_ligne
from api.schemas import Transaction
from ingestion.transform import transformer
from ingestion.validation import valider_csv
from oltp.clients import tranche_age

TYPES_TAUX = ("commercant", "categorie")

TAILLE_MAX = 20 * 1024 * 1024  # 20 Mo


class FichierRefuse(ValueError):
    pass


def _tranche(dob: str | None) -> str | None:
    try:
        return tranche_age(dob.strip()) if dob and dob.strip() else None
    except ValueError:
        return None


def importer(contenu: bytes, tenant_id: str, modele, seuils: dict, taux: dict | None = None,
             journal: list | None = None) -> dict:
    """taux : {"commercant": {nom: taux}, "categorie": {nom: taux}} (tables du batch Gold), facultatif.

    journal : si fourni, reçoit (transaction_id, score, décision) de chaque paiement (ml/verifier_import.py).
    """
    rapport = valider_csv(contenu)
    if not rapport.valide:
        raise FichierRefuse(rapport.resume())

    texte = contenu.decode("utf-8-sig")
    lignes = list(csv.DictReader(io.StringIO(texte, newline="")))
    sel = os.getenv("CARD_SALT", "import")
    cartes = EtatCartesMemoire()  # fichier de test : l'historique des cartes se construit au fil du fichier
    for type_ in TYPES_TAUX:
        if taux and taux.get(type_):
            cartes.definir_taux(tenant_id, type_, taux[type_])

    paiements, vues = [], set()
    for ligne in lignes:
        ligne = {k.strip(): v for k, v in ligne.items() if k is not None}
        tx = Transaction(**transformer(ligne, sel, tenant_id))
        if tx.card_id not in vues:
            vues.add(tx.card_id)
            cartes.definir(tenant_id, tx.card_id, tranche_age=_tranche(ligne.get("dob")))
        etiquette = ligne["is_fraud"].strip() == "1" if rapport.a_etiquette else None
        paiements.append((tx, etiquette))
    paiements.sort(key=lambda p: (p[0].event_time, p[0].transaction_id))  # tri stable : ordre du flux réel

    if hasattr(modele, "scores_lot"):
        valeurs = []
        for tx, _ in paiements:
            valeurs.append(features_en_ligne(tx, cartes.contexte(tenant_id, tx)))
            cartes.enregistrer(tenant_id, tx)
        notes = [float(s) for s in modele.scores_lot(valeurs)]
        choix = [appliquer_seuils(s, seuils) for s in notes]
    else:
        sorties = [decider(tx, tenant_id, cartes, modele, seuils) for tx, _ in paiements]
        notes = [s["score"] for s in sorties]
        choix = [s["decision"] for s in sorties]

    decisions = {"accepter": 0, "3ds": 0, "refuser": 0}
    for d in choix:
        decisions[d] += 1
    if journal is not None:
        journal.extend(zip((tx.transaction_id for tx, _ in paiements), notes, choix, strict=True))
    y = [etiquette for _, etiquette in paiements]
    montants = [tx.amount for tx, _ in paiements]

    metriques = None
    if rapport.a_etiquette:
        from ml.metrics import metriques_decisions

        metriques = metriques_decisions(y, choix, montants)
    return {
        "lignes": len(lignes),
        "rejetees": 0,
        "decisions": decisions,
        "metriques": metriques,
        "avertissements": rapport.avertissements,
        "model_version": modele.version,
    }
