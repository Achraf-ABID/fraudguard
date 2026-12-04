"""RGPD technique (M2-11, docs/api.md § 14 et 15) : droit d'accès et droit à l'effacement.

Superviseur seulement. Chaque demande est enregistrée dans `rgpd_demandes` et tracée dans l'audit.

Effacement, dans cet ordre :
1. ligne d'audit (si l'audit est en panne : 503, rien n'est effacé) ;
2. PostgreSQL, en UNE transaction : demande + suppression du client et de ses cartes (source de vérité :
   après cette étape, plus rien ne relie un `card_id` à une personne) ;
3. nettoyage des copies, chacun indépendant (une panne n'annule pas l'effacement, elle est signalée) :
   Redis (fiche et historique des cartes), MongoDB (commentaires libres des analystes), Neo4j (nœud Client).

Restent, **anonymes** : les transactions et décisions (obligation légale de conservation), rattachées à un
`card_id` pseudonyme qui ne correspond plus à personne. L'audit est conservé.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from api import audit
from api.auth import User, require_role
from api.depots import maintenant_iso

log = logging.getLogger("fraudguard.api")
router = APIRouter()

Superviseur = Annotated[User, Depends(require_role("superviseur"))]
CONSERVATION = "transactions conservées anonymisées (obligation légale)"


def _client_ou_404(request: Request, user: User, client_id: int) -> dict:
    client = request.app.state.clients.client(user.tenant_id, client_id)
    if client is None:
        raise HTTPException(404, f"Client {client_id} introuvable")
    return client


# --- 14. Droit d'accès -------------------------------------------------------------------------

@router.post("/rgpd/{client_id}/export", tags=["RGPD"])
def exporter(request: Request, user: Superviseur, client_id: int) -> Response:
    """Toutes les données du client, en clair (c'est sa propre demande) : identité, cartes, transactions, alertes."""
    client = _client_ou_404(request, user, client_id)
    etat = request.app.state
    cartes = etat.clients.cartes(user.tenant_id, client_id)
    card_ids = [k["card_id"] for k in cartes]
    audit.tracer(request, user, "export_rgpd", objet_id=client_id, client_id=client_id)
    demande_id = etat.clients.demande_rgpd(user.tenant_id, client_id, "acces")
    champs_tx = ("transaction_id", "card_id", "event_time", "amount", "category", "merchant", "decision", "score",
                 "model_version")
    document = {
        "demande_id": demande_id,
        "genere_le": maintenant_iso(),
        "banque": user.tenant_id,
        "client": {
            "client_id": client_id,
            **{k: client.get(k) for k in ("prenom", "nom", "adresse", "date_naissance", "metier", "ville",
                                          "tranche_age")},
        },
        "cartes": [{"card_id": k["card_id"], "numero": f"**** {k['derniers_4']}", "statut": k["statut"]}
                   for k in cartes],
        "transactions": [{c: d.get(c) for c in champs_tx}
                         for d in (etat.decisions.par_cartes(user.tenant_id, card_ids) if card_ids else [])],
        "alertes": [{k: v for k, v in a.items() if k not in ("_id", "tenant_id")}
                    for a in (etat.alertes.alertes_par_cartes(user.tenant_id, card_ids) if card_ids else [])],
        "conservation": CONSERVATION,
    }
    return Response(
        json.dumps(document, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="rgpd-{client_id}.json"'},
    )


# --- 15. Droit à l'effacement ------------------------------------------------------------------

class Effacement(BaseModel):
    motif: str | None = Field(None, max_length=300, description="ex. « Demande écrite du 30/11/2026 »")


@router.post("/rgpd/{client_id}/erase", status_code=202, tags=["RGPD"])
def effacer(request: Request, user: Superviseur, client_id: int, corps: Effacement) -> dict:
    motif = (corps.motif or "").strip()
    if not motif:
        raise HTTPException(400, "Le motif de la demande est obligatoire")
    _client_ou_404(request, user, client_id)
    etat = request.app.state
    audit.tracer(request, user, "effacement_rgpd", objet_id=client_id, client_id=client_id, motif=motif)

    resultat = etat.clients.effacer_client(user.tenant_id, client_id)
    if resultat is None:  # effacé entre-temps par une autre demande
        raise HTTPException(404, f"Client {client_id} introuvable")
    demande_id, card_ids = resultat

    effets = {"identite_supprimee": True, "cartes_dissociees": len(card_ids)}
    copies_en_echec = []

    try:
        effets["cles_redis_supprimees"] = sum(etat.cartes.effacer_carte(user.tenant_id, k) for k in card_ids)
    except Exception:
        log.exception("RGPD : Redis non nettoyé pour la demande %s", demande_id)
        copies_en_echec.append("redis")
    try:
        effets["commentaires_effaces"] = etat.alertes.effacer_commentaires(user.tenant_id, card_ids) if card_ids else 0
    except Exception:
        log.exception("RGPD : commentaires d'alertes non effacés pour la demande %s", demande_id)
        copies_en_echec.append("mongodb")
    try:
        effets["graphe"] = bool(etat.graphe.effacer_client(user.tenant_id, client_id))
    except Exception:
        log.exception("RGPD : nœud Neo4j non supprimé pour la demande %s", demande_id)
        copies_en_echec.append("neo4j")

    reponse = {"demande_id": demande_id, "statut": "traitee", "effets": effets, "conservation_legale": CONSERVATION}
    if copies_en_echec:
        reponse["a_reprendre"] = copies_en_echec  # identité déjà effacée ; copies à nettoyer (script ou export)
    return reponse
