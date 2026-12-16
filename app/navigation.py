"""Pages du site et règles d'affichage du menu (sans Streamlit, testé en CI).

Chaque page : (fichier dans app/vues/, titre, icône Flaticon, rôle minimum).
Même règle que docs/api.md § 2 ; l'API revérifie à chaque appel.
"""

from __future__ import annotations

from collections.abc import Callable

PAGES = {
    "Surveillance": [
        ("accueil", "Tableau de bord", "house-chimney", "tous"),
        ("alertes", "Alertes", "bell-ring", "testeur"),
        ("clients", "Clients", "users", "testeur"),
        ("reseau", "Réseau", "chart-network", "testeur"),
        ("indicateurs", "Indicateurs", "chart-histogram", "tous"),
    ],
    "Tester le modèle": [
        ("tester", "Tester un paiement", "flask", "testeur"),
        ("scenarios", "Scénarios", "clapperboard-play", "testeur"),
        ("importer", "Importer un fichier", "cloud-upload-alt", "testeur"),
    ],
    "Supervision": [
        ("reglages", "Réglages des seuils", "settings-sliders", "superviseur"),
        ("audit", "Journal d'audit", "document-signed", "superviseur"),
        ("rgpd", "RGPD", "user-lock", "superviseur"),
        ("supervision", "Supervision technique", "dashboard-monitor", "tous"),
    ],
    "Aide": [
        ("guide", "Guide de test", "clipboard-list-check", "tous"),
        ("apropos", "À propos", "info", "tous"),
    ],
}

# Version de secours en ligne (M4-16) : pages 1 à 4 seulement (M4-03, M4-05, M4-06, M4-08)
PAGES_SECOURS = {"accueil", "tester", "clients", "scenarios"}


def disponible(fichier: str, secours: bool) -> bool:
    return not secours or fichier in PAGES_SECOURS


def pages_visibles(a_le_role: Callable[[str], bool], secours: bool = False) -> dict[str, list[tuple[str, str, str]]]:
    """Le menu pour un utilisateur : sections non vides, pages autorisées pour son rôle."""
    menu: dict[str, list[tuple[str, str, str]]] = {}
    for section, pages in PAGES.items():
        for fichier, titre, icone, minimum in pages:
            if disponible(fichier, secours) and (minimum == "tous" or a_le_role(minimum)):
                menu.setdefault(section, []).append((fichier, titre, icone))
    return menu
