"""Masquage des données client selon le rôle (M2-09, docs/api.md § 1.5).

Fait côté API : une donnée non autorisée ne quitte jamais le serveur.

| Champ            | testeur        | analyste         | superviseur | admin |
|------------------|----------------|------------------|-------------|-------|
| nom, prénom      | J. D***        | J. D***          | complet     | 403   |
| adresse          | null           | ville seulement  | complète    | 403   |
| date_naissance   | tranche d'âge  | âge (« 34 ans ») | complète    | 403   |
| métier           | null           | null             | visible     | 403   |
| numéro de carte  | **** 1234      | **** 1234        | **** 1234   | 403   |

Principes :
- **fermé par défaut** : un rôle hors de ce tableau (admin, rôle inconnu) lève `AccesRefuse`,
  il ne reçoit jamais une version « par défaut » ;
- **une seule source** : `TABLEAU` ci-dessous ; `identite()` et les tests le lisent ;
- **jamais d'erreur 500 à cause d'une donnée sale** (nom vide, date illisible) : le champ devient `null`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

from api.auth import User

ROLES_AVEC_DONNEES = ("testeur", "analyste", "superviseur")


class AccesRefuse(PermissionError):
    """Rôle sans droit sur les données client (admin, inconnu)."""


def role_principal(user: User) -> str:
    """Le rôle le plus élevé de l'utilisateur (admin seulement s'il n'a que celui-là)."""
    for role in ("superviseur", "analyste", "testeur"):
        if role in user.roles:
            return role
    return "admin" if "admin" in user.roles else "aucun"


def _verifier(role: str) -> None:
    if role not in ROLES_AVEC_DONNEES:
        raise AccesRefuse(f"le rôle {role!r} n'a accès à aucune donnée client")


# --- Briques -------------------------------------------------------------------------


def _texte(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def initiales(client: dict) -> str | None:
    """« Jennifer », « Banks » -> « J. B*** » (une initiale par champ, rien d'autre)."""
    prenom, nom = _texte(client.get("prenom")), _texte(client.get("nom"))
    if not nom:
        return f"{prenom[:1].upper()}." if prenom else None
    return f"{prenom[:1].upper()}. {nom[:1].upper()}***" if prenom else f"{nom[:1].upper()}***"


def nom_complet(client: dict) -> str | None:
    return " ".join(p for p in (_texte(client.get("prenom")), _texte(client.get("nom"))) if p) or None


def age(date_naissance: str, aujourd_hui: date | None = None) -> int:
    naissance = date.fromisoformat(date_naissance[:10])
    jour = aujourd_hui or datetime.now(UTC).date()
    return jour.year - naissance.year - ((jour.month, jour.day) < (naissance.month, naissance.day))


def _age_texte(client: dict) -> str | None:
    try:
        return f"{age(client['date_naissance'])} ans"
    except (KeyError, TypeError, ValueError):  # date absente ou illisible : rien plutôt qu'une erreur
        return None


def _complet(champ: str) -> Callable[[dict], object]:
    return lambda c: c.get(champ) or None


def _null(_: dict) -> None:
    return None


# --- Le tableau (docs/api.md § 1.5) ----------------------------------------------------

TABLEAU: dict[str, dict[str, Callable[[dict], object]]] = {
    "nom": {
        "testeur": initiales,
        "analyste": initiales,
        "superviseur": _complet("nom"),
    },
    "prenom": {
        "testeur": _null,
        "analyste": _null,
        "superviseur": _complet("prenom"),
    },
    "adresse": {
        "testeur": _null,
        "analyste": _complet("ville"),
        "superviseur": _complet("adresse"),
    },
    "date_naissance": {
        "testeur": _complet("tranche_age"),
        "analyste": _age_texte,
        "superviseur": _complet("date_naissance"),
    },
    "metier": {
        "testeur": _null,
        "analyste": _null,
        "superviseur": _complet("metier"),
    },
}


def identite(client: dict, role: str) -> dict:
    """Bloc `identite` de GET /clients/{id}, champ par champ selon TABLEAU."""
    _verifier(role)
    return {champ: regles[role](client) for champ, regles in TABLEAU.items()}


def nom_affiche(client: dict, role: str) -> str | None:
    """Nom dans les listes (GET /clients) : complet pour le superviseur, initiales sinon."""
    _verifier(role)
    return nom_complet(client) if role == "superviseur" else initiales(client)


def numero_carte(derniers_4) -> str:
    """Toujours `**** 1234`, quel que soit le rôle : au plus les 4 derniers chiffres sortent."""
    chiffres = "".join(ch for ch in str(derniers_4 or "") if ch.isdigit())[-4:]
    return f"**** {chiffres}" if len(chiffres) == 4 else "****"


def niveau_risque(alertes_ouvertes: int) -> str:
    return "eleve" if alertes_ouvertes >= 3 else "moyen" if alertes_ouvertes >= 1 else "faible"
