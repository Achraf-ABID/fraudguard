"""Endpoints M2-12 : blocage de carte, alertes, réseau, audit, seuils (docs/api.md § 7 à 10, 12, 13, 16, 17).

Règles communes : banque prise dans le jeton (404 pour une autre banque), rôle minimum de
docs/api.md § 2, une ligne d'audit avant la réponse pour chaque action et chaque lecture de
données client (api/audit.py), libellés de clients masqués selon le rôle (api/masquage.py).
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from api import audit, masquage
from api.auth import User, require_role
from api.cartes import EtatIndisponible
from api.depots import DEJA_FAIT, decoder_curseur, maintenant_iso, page
from api.graphe import GrapheIndisponible
from ml.metrics import COUT_ALERTE, COUT_FAUX_POSITIF

log = logging.getLogger("fraudguard.api")
router = APIRouter()

Testeur = Annotated[User, Depends(require_role("testeur"))]
Analyste = Annotated[User, Depends(require_role("analyste"))]
Superviseur = Annotated[User, Depends(require_role("superviseur"))]
Limite = Annotated[int, Query(ge=1, le=200, description="50 par défaut, 200 au plus")]
Curseur = Annotated[str | None, Query(description="valeur next_cursor de la page précédente")]


def _position(cursor: str | None) -> int:
    try:
        return decoder_curseur(cursor)
    except ValueError as exc:
        raise HTTPException(400, "Curseur invalide") from exc


def _texte(v: str | None) -> str | None:
    return (v or "").strip() or None


# --- Seuils effectifs d'une banque ---------------------------------------------------------

def seuils_actuels(request: Request, tenant_id: str) -> dict:
    """Seuils réglés par la banque (stockés avec l'état des cartes), sinon ceux par défaut de l'API."""
    try:
        regles = request.app.state.cartes.seuils(tenant_id)
    except EtatIndisponible as exc:
        raise HTTPException(503, "Configuration indisponible : réessayez") from exc
    if regles:
        return regles
    return {**request.app.state.seuils, "maj_le": None, "maj_par": None}


# --- 7. POST /cards/{id}/block -------------------------------------------------------------

class Blocage(BaseModel):
    motif: str | None = Field(None, max_length=200, description="numéro d'alerte, ex. ALERTE-42 (obligatoire)")
    commentaire: str | None = Field(None, max_length=500, description="non conservé (peut contenir des données "
                                                                       "personnelles) ; le motif suffit à l'audit")


@router.post("/cards/{card_id}/block", tags=["alertes"])
def bloquer_carte(request: Request, user: Analyste, card_id: str, corps: Blocage) -> dict:
    motif = _texte(corps.motif)
    if motif is None:
        raise HTTPException(400, "Le motif (numéro d'alerte) est obligatoire pour bloquer une carte")
    resultat = request.app.state.clients.bloquer(user.tenant_id, card_id)  # PostgreSQL : source de vérité
    if resultat is None:
        raise HTTPException(404, "Carte introuvable")
    etat, carte = resultat
    if etat == DEJA_FAIT:
        raise HTTPException(409, "La carte est déjà bloquée")
    audit.tracer(request, user, "blocage_carte", objet_id=card_id, client_id=carte.get("client_id"), motif=motif)
    # Effet immédiat sur /score, sans attendre Debezium (M1-07), qui écrira la même valeur ensuite
    try:
        request.app.state.cartes.definir(user.tenant_id, card_id, statut="bloquee")
    except (EtatIndisponible, ValueError):
        log.warning("Redis non mis à jour au blocage : Debezium propagera le statut")
    return {"card_id": card_id, "statut": "bloquee", "bloquee_le": maintenant_iso(), "par": user.username}


# --- 8 à 10. Alertes -------------------------------------------------------------------------

StatutFiltre = Literal["ouverte", "confirmee", "fausse_alerte", "toutes"]


@router.get("/alerts", tags=["alertes"])
def lister_alertes(request: Request, user: Testeur, statut: StatutFiltre = "ouverte", card_id: str | None = None,
                   depuis: Annotated[date | None, Query(description="date ISO de création, incluse")] = None,
                   limit: Limite = 50, cursor: Curseur = None) -> dict:
    alertes = request.app.state.alertes.lister(user.tenant_id, statut, _texte(card_id),
                                               depuis.isoformat() if depuis else None)
    resultat = page(alertes, _position(cursor), limit)
    return {"items": [_sans_interne(a) for a in resultat["items"]], "next_cursor": resultat["next_cursor"]}


def _sans_interne(alerte: dict) -> dict:
    return {k: v for k, v in alerte.items() if k not in ("_id", "tenant_id")}


@router.get("/alerts/{alert_id}", tags=["alertes"])
def detail_alerte(request: Request, user: Testeur, alert_id: str) -> dict:
    alerte = request.app.state.alertes.alerte(user.tenant_id, alert_id)
    if alerte is None:
        raise HTTPException(404, "Alerte introuvable")
    return _sans_interne(alerte)


class Traitement(BaseModel):
    statut: Literal["confirmee", "fausse_alerte"]
    commentaire: str | None = Field(None, max_length=500)


@router.patch("/alerts/{alert_id}", tags=["alertes"])
def traiter_alerte(request: Request, user: Analyste, alert_id: str, corps: Traitement) -> dict:
    """Bloquer la carte est un appel séparé (POST /cards/{id}/block) : chaque action a sa ligne d'audit."""
    depot = request.app.state.alertes
    avant = depot.alerte(user.tenant_id, alert_id)
    if avant is None:
        raise HTTPException(404, "Alerte introuvable")
    if avant["statut"] != "ouverte":
        raise HTTPException(409, "Cette alerte a déjà été traitée")
    carte = request.app.state.clients.carte(user.tenant_id, avant["card_id"]) or {}
    # Trace d'abord : si l'audit est en panne, l'alerte n'est pas modifiée
    audit.tracer(request, user, "traitement_alerte", objet_id=alert_id, client_id=carte.get("client_id"),
                 motif=corps.statut)
    resultat = depot.traiter(user.tenant_id, alert_id, corps.statut, _texte(corps.commentaire), user.username)
    if resultat is None:
        raise HTTPException(404, "Alerte introuvable")
    etat, alerte = resultat
    if etat == DEJA_FAIT:  # un autre analyste l'a traitée entre-temps
        raise HTTPException(409, "Cette alerte a déjà été traitée")
    return _sans_interne(alerte)


# --- 12. GET /graph/{id} ---------------------------------------------------------------------

@router.get("/graph/{noeud_id:path}", tags=["réseau"])
def reseau(request: Request, user: Testeur, noeud_id: str,
           type_: Annotated[Literal["client", "marchand"], Query(alias="type", description="type du nœud de départ")]
           = "client",
           profondeur: Annotated[int, Query(ge=1, le=2)] = 1,
           limit: Annotated[int, Query(ge=1, le=500, description="liens au plus par niveau")] = 100) -> dict:
    """Accepte `102` ou `client:102`, `fraud_Kirlin` ou `marchand:fraud_Kirlin`."""
    role = masquage.role_principal(user)
    brut = unquote(noeud_id)
    if ":" in brut and brut.split(":", 1)[0] in ("client", "marchand"):
        type_, brut = brut.split(":", 1)
    identifiant: int | str = brut
    if type_ == "client":
        try:
            identifiant = int(brut)
        except ValueError as exc:
            raise HTTPException(400, "Identifiant de client invalide") from exc
    graphe = request.app.state.graphe
    try:
        centre = graphe.existe(user.tenant_id, type_, identifiant)
        lignes = graphe.voisinage(user.tenant_id, type_, identifiant, profondeur, limit) if centre else []
    except GrapheIndisponible as exc:
        raise HTTPException(503, "Graphe indisponible : réessayez") from exc
    if centre is None:
        raise HTTPException(404, "Nœud introuvable")

    clients_ids = {ligne["client_id"] for ligne in lignes} | ({identifiant} if type_ == "client" else set())
    depot = request.app.state.clients
    fiches = depot.clients_par_ids(user.tenant_id, clients_ids)
    cartes = depot.cartes_par_clients(user.tenant_id, clients_ids)
    toutes = [k for ks in cartes.values() for k in ks]
    ouvertes = request.app.state.alertes.ouvertes_par_cartes(user.tenant_id, toutes) if toutes else {}

    noeuds: dict[str, dict] = {}

    def noeud_client(cid: int) -> None:
        fiche = fiches.get(cid)
        nb = sum(ouvertes.get(k, 0) for k in cartes.get(cid, []))
        noeuds.setdefault(f"client:{cid}", {
            "id": f"client:{cid}", "type": "client",
            "label": masquage.nom_affiche(fiche, role) if fiche else f"Client {cid}",
            "risque": masquage.niveau_risque(nb) if fiche else None})

    def noeud_marchand(mid: str, risque: str | None) -> None:
        noeuds.setdefault(f"marchand:{mid}", {"id": f"marchand:{mid}", "type": "marchand", "label": mid,
                                              "risque": risque})

    if type_ == "client":
        noeud_client(identifiant)
    else:
        noeud_marchand(identifiant, centre.get("risque"))
    liens = []
    for ligne in lignes:
        noeud_client(ligne["client_id"])
        noeud_marchand(ligne["marchand_id"], ligne["risque"])
        liens.append({"source": f"client:{ligne['client_id']}", "cible": f"marchand:{ligne['marchand_id']}",
                      "type": "a_paye", "nb": int(ligne["nb"])})
    audit.tracer(request, user, "lecture_reseau", objet_id=f"{type_}:{identifiant}",
                 client_id=identifiant if type_ == "client" else None)
    return {"noeuds": list(noeuds.values()), "liens": liens}


# --- 13. GET /audit -------------------------------------------------------------------------

@router.get("/audit", tags=["supervision"])
def journal_audit(request: Request, user: Superviseur, utilisateur: str | None = None, action: str | None = None,
                  client_id: int | None = None,
                  depuis: Annotated[date | None, Query(description="date ISO, incluse")] = None,
                  jusqua: Annotated[date | None, Query(description="date ISO, incluse")] = None,
                  limit: Limite = 50, cursor: Curseur = None) -> dict:
    position = _position(cursor)
    try:
        lignes = request.app.state.audit.lister(user.tenant_id, _texte(utilisateur), _texte(action), client_id,
                                                depuis.isoformat() if depuis else None,
                                                jusqua.isoformat() if jusqua else None)
    except Exception as exc:
        log.exception("Journal d'audit illisible (%s)", type(exc).__name__)
        raise HTTPException(503, "Journal d'audit indisponible : réessayez") from exc
    resultat = page(lignes, position, limit)
    audit.tracer(request, user, "lecture_audit")  # lire l'audit est aussi tracé (après la lecture : pas de boucle)
    return resultat


# --- 16 et 17. Seuils ------------------------------------------------------------------------

@router.get("/config/thresholds", tags=["réglages"])
def lire_seuils(request: Request, user: Superviseur) -> dict:
    return {**seuils_actuels(request, user.tenant_id), "model_version": request.app.state.modele.version}


class Seuils(BaseModel):
    seuil_3ds: float
    seuil_refus: float


def _simuler(request: Request, tenant_id: str, avant: dict, apres: dict) -> dict:
    """Effet des seuils sur les décisions des dernières 24 h (journal des décisions + alertes traitées).

    Provisoire en attendant la fonction de M5-09 : on ne connaît la vérité que pour les alertes
    traitées (confirmee = fraude, fausse_alerte = légitime). Coût = 3 € par alerte + 5 € par fausse
    alerte + montant des fraudes confirmées qui ne seraient plus arrêtées (ml/metrics.py).
    """
    fin = int(datetime.now(UTC).timestamp() * 1000)
    decisions = request.app.state.decisions.du_jour(tenant_id, fin - int(timedelta(hours=24).total_seconds() * 1000),
                                                    fin + 1)
    avec_score = [d for d in decisions if d.get("score") is not None]
    statuts = request.app.state.alertes.statuts_par_transactions(
        tenant_id, [d["transaction_id"] for d in avec_score if d.get("transaction_id")]) if avec_score else {}
    montants = {d["transaction_id"]: float(d.get("amount") or 0) for d in avec_score if d.get("transaction_id")}

    def effet(s: dict) -> tuple[dict, float]:
        refus = sum(1 for d in avec_score if d["score"] >= s["seuil_refus"])
        trois_ds = sum(1 for d in avec_score if s["seuil_3ds"] <= d["score"] < s["seuil_refus"])
        alertees = {d.get("transaction_id") for d in avec_score if d["score"] >= s["seuil_3ds"]}
        confirmees = {t for t, st in statuts.items() if st == "confirmee"}
        fausses = {t for t, st in statuts.items() if st == "fausse_alerte"}
        manquees = confirmees - alertees
        cout = (COUT_ALERTE * len(alertees) + COUT_FAUX_POSITIF * len(fausses & alertees)
                + sum(montants.get(t, 0.0) for t in manquees))
        return {"refus": refus, "3ds": trois_ds, "fraudes_manquees": len(manquees)}, round(cout, 2)

    e_avant, c_avant = effet(avant)
    e_apres, c_apres = effet(apres)
    return {"simulation": True, "transactions": len(avec_score), "avant": e_avant, "apres": e_apres,
            "cout_estime": {"avant": c_avant, "apres": c_apres}}


@router.put("/config/thresholds", tags=["réglages"])
def regler_seuils(request: Request, user: Superviseur, corps: Seuils, simuler: bool = False) -> dict:
    if not 0 < corps.seuil_3ds < corps.seuil_refus <= 1:
        raise HTTPException(400, "Il faut 0 < seuil_3ds < seuil_refus ≤ 1")
    actuels = seuils_actuels(request, user.tenant_id)
    nouveaux = {"seuil_3ds": round(corps.seuil_3ds, 4), "seuil_refus": round(corps.seuil_refus, 4)}
    if simuler:
        return _simuler(request, user.tenant_id, actuels, nouveaux)
    audit.tracer(request, user, "modification_seuils",
                 objet_id=f"{nouveaux['seuil_3ds']}/{nouveaux['seuil_refus']}",
                 motif=f"avant {actuels['seuil_3ds']}/{actuels['seuil_refus']}")
    valeurs = {**nouveaux, "maj_le": maintenant_iso(), "maj_par": user.username}
    try:
        request.app.state.cartes.definir_seuils(user.tenant_id, valeurs)
    except EtatIndisponible as exc:
        raise HTTPException(503, "Configuration indisponible : seuils non modifiés") from exc
    return {**valeurs, "model_version": request.app.state.modele.version}
