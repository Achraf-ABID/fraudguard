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

from app import session

st.set_page_config(page_title="FraudGuard", page_icon="🛡️", layout="wide")

VUES = RACINE / "app" / "vues"

# Page → rôle minimum. Même règle que docs/api.md § 2 ; l'API revérifie à chaque appel.
PAGES = {
    "Surveillance": [
        ("accueil.py", "Accueil", "🏠", "tous"),
        ("alertes.py", "Alertes", "🚨", "testeur"),
        ("clients.py", "Clients", "👤", "testeur"),
        ("reseau.py", "Réseau", "🕸️", "testeur"),
    ],
    "Tester le modèle": [
        ("tester.py", "Tester un paiement", "🧪", "testeur"),
        ("scenarios.py", "Scénarios", "🎬", "testeur"),
        ("importer.py", "Importer un fichier", "📥", "testeur"),
    ],
    "Supervision": [
        ("reglages.py", "Réglages des seuils", "🎚️", "superviseur"),
        ("audit.py", "Journal d'audit", "📜", "superviseur"),
        ("rgpd.py", "RGPD", "🔐", "superviseur"),
    ],
}

s = session.session_courante()
if s is None:
    session.page_connexion()
    st.stop()

menu = {}
for section, pages in PAGES.items():
    autorisees = [
        st.Page(str(VUES / fichier), title=titre, icon=icone, default=(fichier == "accueil.py"))
        for fichier, titre, icone, minimum in pages
        if minimum == "tous" or s.a_le_role(minimum)
    ]
    if autorisees:
        menu[section] = autorisees

session.barre_laterale(s)
st.navigation(menu).run()
