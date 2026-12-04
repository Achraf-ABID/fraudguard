"""Endpoints M2-08 : clients, historique, profil de carte, chiffres du jour, import de fichier.

Règles communes (docs/api.md § 1) :
- le tenant_id vient du jeton ; une ressource d'une autre banque renvoie 404 ;
- le masquage est fait ici (api/masquage.py), selon le rôle le plus élevé ;
- motif obligatoire pour l'analyste sur la fiche et l'historique (400 sinon) ;
- toute consultation est tracée dans audit_log avant la réponse (api/audit.py, M2-10).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile

from api import audit, masquage
from api.auth import User, require_role, require_role_ou_admin
from api.cartes import EtatIndisponible
from api.depots import decoder_curseur, page, stats_decisions
from api.import_csv import TAILLE_MAX, FichierRefuse, importer

router = APIRouter()

Testeur = Annotated[User, Depends(require_role("testeur"))]
TesteurOuAdmin = Annotated[User, Depends(require_role_ou_admin("testeur"))]
Limite = Annotated[int, Query(ge=1, le=200, description="50 par défaut, 200 au plus")]
Curseur = Annotated[str | None, Query(description="valeur next_cursor de la page précédente")]
Motif = Annotated[str | None, Query(max_length=200, description="numéro d'alerte, ex. ALERTE-42")]


def _position(cursor: str | None) -> int:
    try:
        return decoder_curseur(cursor)
    except ValueError as exc:
        raise HTTPException(400, "Curseur invalide") from exc


def _client_ou_404(request: Request, user: User, client_id: int) -> dict:
    client = request.app.state.clients.client(user.tenant_id, client_id)
    if client is None:
        raise HTTPException(404, f"Client {client_id} introuvable")
    return client


def _exiger_motif(user: User, motif: str | None) -> str | None:
    motif = (motif or "").strip() or None
    if masquage.role_principal(user) == "analyste" and motif is None:
        raise HTTPException(400, "Le paramètre motif (numéro d'alerte) est obligatoire pour un analyste")
    return motif


def _ms(jour: date) -> int:
    return int(datetime.combine(jour, time(), tzinfo=UTC).timestamp() * 1000)


# --- Chiffres du jour ----------------------------------------------------------

@router.get("/stats/today", tags=["indicateurs"])
def stats_today(request: Request, user: TesteurOuAdmin) -> dict:
    """Agrégats du jour (UTC), sans aucune donnée client : ouvert à l'admin."""
    jour = datetime.now(UTC).date()
    decisions = request.app.state.decisions.du_jour(user.tenant_id, _ms(jour), _ms(jour + timedelta(days=1)))
    return {"date": jour.isoformat(), **stats_decisions(decisions),
            "alertes_ouvertes": request.app.state.alertes.ouvertes(user.tenant_id)}


# --- Clients -------------------------------------------------------------------

@router.get("/clients", tags=["clients"])
def chercher_clients(request: Request, user: Testeur,
                     q: Annotated[str, Query(max_length=100, description="nom, ville ou identifiant (2 caractères min.)")],
                     limit: Limite = 50, cursor: Curseur = None) -> dict:
    if len(q.strip()) < 2:
        raise HTTPException(400, "La recherche demande au moins 2 caractères")
    role = masquage.role_principal(user)
    depot, alertes = request.app.state.clients, request.app.state.alertes
    resultat = page(depot.rechercher(user.tenant_id, q.strip()), _position(cursor), limit)
    items = []
    for c in resultat["items"]:
        cartes = [k["card_id"] for k in depot.cartes(user.tenant_id, c["client_id"])]
        ouvertes = alertes.ouvertes(user.tenant_id, cartes) if cartes else 0
        items.append({"client_id": c["client_id"], "nom_affiche": masquage.nom_affiche(c, role),
                      "ville": c.get("ville"), "nb_cartes": len(cartes),
                      "niveau_risque": masquage.niveau_risque(ouvertes)})
    audit.tracer(request, user, "recherche_client")  # le texte cherché n'est pas gardé : il peut être un nom
    return {"items": items, "next_cursor": resultat["next_cursor"]}


@router.get("/clients/{client_id}", tags=["clients"])
def fiche_client(request: Request, user: Testeur, client_id: int, motif: Motif = None) -> dict:
    motif = _exiger_motif(user, motif)
    client = _client_ou_404(request, user, client_id)
    role = masquage.role_principal(user)
    cartes = request.app.state.clients.cartes(user.tenant_id, client_id)
    ouvertes = request.app.state.alertes.ouvertes(user.tenant_id, [k["card_id"] for k in cartes]) if cartes else 0
    audit.tracer(request, user, "lecture_fiche", objet_id=client_id, client_id=client_id, motif=motif)
    return {
        "client_id": client_id,
        "identite": masquage.identite(client, role),
        "ville": client.get("ville"),
        "tranche_age": client.get("tranche_age"),
        "cartes": [{"card_id": k["card_id"], "numero": masquage.numero_carte(k["derniers_4"]), "statut": k["statut"]}
                   for k in cartes],
        "alertes_ouvertes": ouvertes,
        "niveau_risque": masquage.niveau_risque(ouvertes),
    }


@router.get("/clients/{client_id}/transactions", tags=["clients"])
def transactions_client(request: Request, user: Testeur, client_id: int, motif: Motif = None,
                        depuis: Annotated[date | None, Query(description="date ISO, incluse")] = None,
                        jusqua: Annotated[date | None, Query(description="date ISO, incluse")] = None,
                        limit: Limite = 50, cursor: Curseur = None) -> dict:
    motif = _exiger_motif(user, motif)
    _client_ou_404(request, user, client_id)
    position = _position(cursor)
    cartes = [k["card_id"] for k in request.app.state.clients.cartes(user.tenant_id, client_id)]
    lignes = request.app.state.decisions.par_cartes(
        user.tenant_id, cartes,
        depuis_ms=_ms(depuis) if depuis else None,
        jusqua_ms=_ms(jusqua + timedelta(days=1)) if jusqua else None,
    ) if cartes else []
    resultat = page(lignes, position, limit)
    alertes = request.app.state.alertes.par_transactions(
        user.tenant_id, [d["transaction_id"] for d in resultat["items"]]) if resultat["items"] else {}
    audit.tracer(request, user, "lecture_fiche", objet="transactions", objet_id=client_id, client_id=client_id,
                 motif=motif)
    champs = ("transaction_id", "card_id", "event_time", "amount", "category", "merchant", "decision", "score")
    items = [{**{k: d.get(k) for k in champs}, "alert_id": alertes.get(d["transaction_id"])}
             for d in resultat["items"]]
    return {"items": items, "next_cursor": resultat["next_cursor"]}


# --- Carte ---------------------------------------------------------------------

@router.get("/cards/{card_id}/profile", tags=["clients"])
def profil_carte(request: Request, user: Testeur, card_id: str) -> dict:
    """Profil de la carte, calculé depuis Redis à l'instant de son dernier paiement (docs/redis_keys.md § 3.2).

    Le statut vient de PostgreSQL (source de vérité) quand la carte y est connue.
    """
    carte = request.app.state.clients.carte(user.tenant_id, card_id)
    try:
        profil = request.app.state.cartes.profil(user.tenant_id, card_id)
    except EtatIndisponible as exc:
        raise HTTPException(503, "État des cartes indisponible : réessayez") from exc
    except ValueError as exc:  # card_id impossible (ex. « : ») : n'existe pas
        raise HTTPException(404, "Carte introuvable") from exc
    if carte is None and profil is None:
        raise HTTPException(404, "Carte introuvable")
    profil = profil or {}
    client = request.app.state.clients.client(user.tenant_id, carte["client_id"]) if carte else None
    audit.tracer(request, user, "lecture_carte", objet_id=card_id, client_id=(carte or {}).get("client_id"))
    return {
        "card_id": card_id,
        "statut": (carte or {}).get("statut") or profil.get("statut", "active"),
        "nb_tx_1h": profil.get("nb_tx_1h", 0),
        "nb_tx_24h": profil.get("nb_tx_24h", 0),
        "montant_moyen_30j": profil.get("montant_moyen_30j"),
        "derniere_tx": profil.get("derniere_tx"),
        "tranche_age": (client or {}).get("tranche_age") or profil.get("tranche_age"),
    }


# --- Import de fichier -----------------------------------------------------------

def taux_du_batch(cartes, tenant_id: str) -> dict | None:
    """Taux de fraude des commerçants et catégories (Redis, clés 3 et 4) ; None si indisponibles."""
    if not hasattr(cartes, "lire_taux"):
        return None
    try:
        return {t: cartes.lire_taux(tenant_id, t) for t in ("commercant", "categorie")}
    except EtatIndisponible:
        return None  # l'import reste possible : le modèle prend alors son a priori


@router.post("/upload", tags=["décision"])
async def upload(request: Request, user: Testeur,
                 fichier: Annotated[UploadFile, File(description="CSV au format Sparkov, 20 Mo au plus")]) -> dict:
    contenu = await fichier.read(TAILLE_MAX + 1)
    if len(contenu) > TAILLE_MAX:
        raise HTTPException(413, "Fichier trop gros : 20 Mo au plus")
    try:
        from api.routes_operations import seuils_actuels

        seuils = {k: seuils_actuels(request, user.tenant_id)[k] for k in ("seuil_3ds", "seuil_refus")}
        resultat = importer(contenu, user.tenant_id, request.app.state.modele, seuils,
                            taux=taux_du_batch(request.app.state.cartes, user.tenant_id))
    except FichierRefuse as exc:
        raise HTTPException(422, str(exc)) from exc
    audit.tracer(request, user, "import_fichier", objet_id=fichier.filename)
    return resultat
