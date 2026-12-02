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

from app import design, navigation, session

st.set_page_config(page_title="FraudGuard", page_icon=":material/shield:", layout="wide")

VUES = RACINE / "app" / "vues"

s = session.session_courante()
if s is None:
    session.page_connexion()
    st.stop()

# Pages autorisées pour ce rôle (et limitées aux pages 1 à 4 dans la version de secours)
menu: dict[str, list[tuple[str, str, str, st.Page]]] = {
    section: [(f, titre, icone, st.Page(str(VUES / f"{f}.py"), title=titre, url_path=f, default=(f == "accueil")))
              for f, titre, icone in pages]
    for section, pages in navigation.pages_visibles(s.a_le_role, session.config().secours).items()
}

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

design.bandeau_donnees_fictives(session.config().demo, session.config().secours)
courante.run()
