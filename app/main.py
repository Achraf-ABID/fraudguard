"""Site web FraudGuard (M4) — point d'entrée Streamlit.

Lancer depuis la racine du dépôt :
    python -m streamlit run app/main.py
Mode démo (sans Keycloak ni API) :
    FRAUDGUARD_DEMO=1 python -m streamlit run app/main.py
"""

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE) not in sys.path:  # pour `from app import …` quel que soit le dossier de lancement
    sys.path.insert(0, str(RACINE))

import streamlit as st

from app import design, session

st.set_page_config(page_title="FraudGuard", page_icon=":material/shield:", layout="wide")

VUES = RACINE / "app" / "vues"

# fichier, titre, icône Flaticon, rôle minimum. Même règle que docs/api.md § 2 ; l'API revérifie.
PAGES = {
    "Surveillance": [
        ("accueil", "Tableau de bord", "house-chimney", "tous"),
        ("alertes", "Alertes", "bell-ring", "testeur"),
        ("clients", "Clients", "users", "testeur"),
        ("reseau", "Réseau", "chart-network", "testeur"),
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
    ],
}

s = session.session_courante()
if s is None:
    session.page_connexion()
    st.stop()

# Pages autorisées pour ce rôle
menu: dict[str, list[tuple[str, str, str, st.Page]]] = {}
for section, pages in PAGES.items():
    for fichier, titre, icone, minimum in pages:
        if minimum == "tous" or s.a_le_role(minimum):
            page = st.Page(str(VUES / f"{fichier}.py"), title=titre, url_path=fichier, default=(fichier == "accueil"))
            menu.setdefault(section, []).append((fichier, titre, icone, page))

toutes = [page for liste in menu.values() for *_, page in liste]
courante = st.navigation(toutes, position="hidden")  # menu dessiné à la main, avec les icônes Flaticon

actif = next(f for liste in menu.values() for f, *_, page in liste if page.url_path == courante.url_path)
design.appliquer_style(
    menu_actif=f"nav_{actif}",
    icones_menu={f"nav_{f}": icone for liste in menu.values() for f, _, icone, _ in liste},
)

with st.sidebar:
    st.html(
        '<div class="fg-marque"><div class="fg-marque-logo">' + design.icone("shield-check", solide=True)
        + '</div><div><div class="fg-marque-nom">FraudGuard</div>'
        '<div class="fg-marque-sous">Détection de fraude en temps réel</div></div></div>'
    )
    for section, liste in menu.items():
        st.html(f'<div class="fg-section-menu">{section}</div>')
        for fichier, titre, _, page in liste:
            if st.button(titre, key=f"nav_{fichier}", use_container_width=True):
                st.switch_page(page)
    session.carte_utilisateur(s)
    design.pied_de_page()

design.bandeau_donnees_fictives(session.config().demo)
courante.run()
