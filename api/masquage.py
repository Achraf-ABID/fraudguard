"""Masquage des données client selon le rôle (docs/api.md § 1.5).

Fait côté API : une donnée non autorisée ne quitte jamais le serveur.

| Champ            | testeur        | analyste        | superviseur |
|------------------|----------------|-----------------|-------------|
| nom, prénom      | J. D***        | J. D***         | complet     |
| adresse          | null           | ville seulement | complète    |
| date_naissance   | tranche d'âge  | âge             | complète    |
| métier           | null           | null            | visible     |
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from api.auth import User


def role_principal(user: User) -> str:
    """Le rôle le plus élevé de l'utilisateur (admin seulement s'il n'a que celui-là)."""
    for role in ("superviseur", "analyste", "testeur"):
        if role in user.roles:
            return role
    return "admin" if "admin" in user.roles else "aucun"


def age(date_naissance: str, aujourd_hui: date | None = None) -> int:
    naissance = date.fromisoformat(date_naissance[:10])
    jour = aujourd_hui or datetime.now(UTC).date()
    return jour.year - naissance.year - ((jour.month, jour.day) < (naissance.month, naissance.day))


def nom_affiche(client: dict, role: str) -> str:
    if role == "superviseur":
        return f"{client['prenom']} {client['nom']}"
    return f"{client['prenom'][:1]}. {client['nom'][:1]}***"


def identite(client: dict, role: str) -> dict:
    if role == "superviseur":
        return {
            "nom": client["nom"],
            "prenom": client["prenom"],
            "adresse": client.get("adresse"),
            "date_naissance": client.get("date_naissance"),
            "metier": client.get("metier"),
        }
    analyste = role == "analyste"
    naissance = client.get("date_naissance")
    return {
        "nom": nom_affiche(client, role),
        "prenom": None,
        "adresse": client.get("ville") if analyste else None,
        "date_naissance": (f"{age(naissance)} ans" if analyste and naissance else client.get("tranche_age")),
        "metier": None,
    }


def numero_carte(derniers_4: str) -> str:
    return f"**** {derniers_4}"


def niveau_risque(alertes_ouvertes: int) -> str:
    return "eleve" if alertes_ouvertes >= 3 else "moyen" if alertes_ouvertes >= 1 else "faible"
