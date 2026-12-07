"""Petites fonctions d'affichage partagées par les pages (sans Streamlit, testées en CI)."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")

DECISIONS = {"accepter": "Accepté", "3ds": "3D Secure", "refuser": "Refusé"}
STATUTS_ALERTE = {"ouverte": "À traiter", "confirmee": "Fraude confirmée", "fausse_alerte": "Fausse alerte"}
RISQUES = {"faible": "Faible", "moyen": "Moyen", "eleve": "Élevé"}
ROLES = {"testeur": "Testeur", "analyste": "Analyste", "superviseur": "Superviseur", "admin": "Administrateur"}

CATEGORIES = {
    "entertainment": "Loisirs", "food_dining": "Restaurant", "gas_transport": "Carburant / transport",
    "grocery_net": "Courses en ligne", "grocery_pos": "Courses en magasin", "health_fitness": "Santé / sport",
    "home": "Maison", "kids_pets": "Enfants / animaux", "misc_net": "Divers en ligne", "misc_pos": "Divers en magasin",
    "personal_care": "Soins", "shopping_net": "Shopping en ligne", "shopping_pos": "Shopping en magasin",
    "travel": "Voyage",
}


def montant(valeur: float | None) -> str:
    if valeur is None:
        return "—"
    return f"{valeur:,.2f} $".replace(",", " ")


def pourcentage(valeur: float | None, decimales: int = 1) -> str:
    return "—" if valeur is None else f"{valeur * 100:.{decimales}f} %"


def date_ms(ms: int | None) -> str:
    """event_time (ms) → « 30/11/2026 23:05 », SANS conversion de fuseau.

    Convention de l'équipe (docs/donnees.md § 5) : event_time porte l'heure LOCALE du porteur, rangée telle
    quelle dans un horodatage « UTC ». La convertir en heure de Paris décalerait les paiements de nuit.
    Les vrais instants (création d'alerte, audit…) passent par date_iso, eux convertis en heure de Paris.
    """
    if ms is None:
        return "—"
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%d/%m/%Y %H:%M")


def date_iso(texte: str | None) -> str:
    """Vrai instant de l'API (« 2026-11-30T14:05:00Z » : création, traitement, audit) → heure de Paris."""
    if not texte:
        return "—"
    dt = datetime.fromisoformat(texte)
    return dt.astimezone(PARIS).strftime("%d/%m/%Y %H:%M")


def carte_courte(card_id: str | None) -> str:
    """Le card_id est un HMAC de 64 caractères : on n'en montre que le début et la fin."""
    if not card_id:
        return "—"
    return card_id if len(card_id) <= 12 else f"{card_id[:6]}…{card_id[-4:]}"


def categorie(code: str | None) -> str:
    return CATEGORIES.get(code or "", code or "—")


# Champs d'identité visibles par rôle (docs/api.md § 1.5). Sert seulement à choisir le bon mot quand
# l'API renvoie null : « masqué » (le rôle n'y a pas droit) ou « non renseigné » (absent de la base).
VISIBLE_PAR_ROLE = {
    "nom": {"testeur", "analyste", "superviseur"},
    "adresse": {"analyste", "superviseur"},
    "date_naissance": {"testeur", "analyste", "superviseur"},
    "metier": {"superviseur"},
}


def champ_identite(valeur, champ: str, role: str) -> str:
    if valeur not in (None, ""):
        return str(valeur)
    return "non renseigné" if role in VISIBLE_PAR_ROLE.get(champ, set()) else "masqué"


# Actions du journal d'audit (docs/api.md § 1.6, M2-10), dans l'ordre du filtre de la page Audit
ACTIONS_AUDIT = {
    "recherche_client": "Recherche de client",
    "lecture_fiche": "Lecture de fiche",
    "lecture_carte": "Lecture de carte",
    "lecture_reseau": "Lecture du réseau",
    "lecture_audit": "Lecture de l'audit",
    "import_fichier": "Import de fichier",
    "blocage_carte": "Blocage de carte",
    "traitement_alerte": "Traitement d'alerte",
    "modification_seuils": "Modification des seuils",
    "export_rgpd": "Export RGPD",
    "effacement_rgpd": "Effacement RGPD",
}


def action_audit(code: str | None) -> str:
    """Libellé d'une action d'audit ; une action inconnue reste lisible plutôt que de disparaître."""
    if not code:
        return "—"
    return ACTIONS_AUDIT.get(code, code.replace("_", " ").capitalize())


def resume_export_rgpd(doc: dict) -> list[tuple[str, str, str]]:
    """Ce que contient l'export RGPD (POST /rgpd/{id}/export), pour l'afficher avant de le remettre au client."""
    return [
        ("document-signed", "Demande", f"n° {doc.get('demande_id', '—')}"),
        ("credit-card", "Cartes", str(len(doc.get("cartes") or []))),
        ("receipt", "Paiements", str(len(doc.get("transactions") or []))),
        ("bell-ring", "Alertes", str(len(doc.get("alertes") or []))),
        ("time-past", "Généré le", date_iso(doc.get("genere_le"))),
    ]


def effets_effacement(reponse: dict) -> list[str]:
    """Les effets d'un effacement (POST /rgpd/{id}/erase), en phrases."""
    e = reponse.get("effets") or {}
    lignes = [f"{e.get('cartes_dissociees', 0)} carte(s) dissociée(s) du client"]
    if "cles_redis_supprimees" in e:
        lignes.append(f"{e['cles_redis_supprimees']} profil(s) de carte supprimé(s) du cache (Redis)")
    if "commentaires_effaces" in e:
        lignes.append(f"{e['commentaires_effaces']} commentaire(s) d'analyste effacé(s) dans les alertes")
    if e.get("graphe"):
        lignes.append("client retiré du graphe (Neo4j)")
    if reponse.get("conservation_legale"):
        lignes.append(reponse["conservation_legale"][:1].upper() + reponse["conservation_legale"][1:])
    return lignes


def est_conforme(decision: str, attendu: str | None) -> bool:
    """Décision conforme au scénario de M5-06 : « alerte » = 3ds ou refuser, « accepter » = accepter."""
    if attendu is None:
        return True
    return (decision != "accepter") == (attendu == "alerte")
