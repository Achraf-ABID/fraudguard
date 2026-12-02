"""POST /upload : décider pour un fichier Sparkov et, si `is_fraud` est présent, mesurer (docs/api.md § 11).

- Validation : ingestion/validation.py (M1-06). Un fichier invalide est refusé en entier.
- Transformation : ingestion/transform.py (M1-04) : mêmes champs que le topic « transactions »,
  les colonnes d'identité sont ignorées et ne sont jamais stockées.
- Décision : le même `decider()` que /score.
- Métriques : ml/metrics.py (M5), même format que la page « Importer un fichier ».
"""

from __future__ import annotations

import csv
import io
import os

from api.cartes import EtatCartesMemoire
from api.decision import decider
from api.schemas import Transaction
from ingestion.transform import transformer
from ingestion.validation import valider_csv

TAILLE_MAX = 20 * 1024 * 1024  # 20 Mo


class FichierRefuse(ValueError):
    pass


def importer(contenu: bytes, tenant_id: str, modele, seuils: dict) -> dict:
    rapport = valider_csv(contenu)
    if not rapport.valide:
        raise FichierRefuse(rapport.resume())

    texte = contenu.decode("utf-8-sig")
    lignes = list(csv.DictReader(io.StringIO(texte, newline="")))
    sel = os.getenv("CARD_SALT", "import")
    cartes = EtatCartesMemoire()  # fichier de test : pas d'historique de carte
    decisions = {"accepter": 0, "3ds": 0, "refuser": 0}
    y, choisies, montants = [], [], []

    for ligne in lignes:
        ligne = {k.strip(): v for k, v in ligne.items() if k is not None}
        tx = Transaction(**transformer(ligne, sel, tenant_id))
        d = decider(tx, tenant_id, cartes, modele, seuils)["decision"]
        decisions[d] += 1
        if rapport.a_etiquette:
            y.append(ligne["is_fraud"].strip() == "1")
            choisies.append(d)
            montants.append(tx.amount)

    metriques = None
    if rapport.a_etiquette:
        from ml.metrics import alertes_depuis_decisions
        from ml.metrics import metriques as calculer

        metriques = calculer(y, alertes_depuis_decisions(choisies), montants)
    return {
        "lignes": len(lignes),
        "rejetees": 0,
        "decisions": decisions,
        "metriques": metriques,
        "avertissements": rapport.avertissements,
        "model_version": modele.version,
    }
