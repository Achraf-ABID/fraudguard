"""Guide de test (M4-15) : le parcours pour l'enseignant, page par page.

Une seule source : docs/guide-de-test.md, affiché tel quel. On le modifie là, pas ici.
"""

from pathlib import Path

import streamlit as st

from app import design

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "guide-de-test.md"

design.entete("clipboard-list-check", "Guide de test",
              "Vérifier FraudGuard page par page, en une trentaine de minutes.", "menthe")

texte = GUIDE.read_text(encoding="utf-8")
corps = texte.split("\n", 1)[1] if texte.startswith("# ") else texte  # le titre est déjà dans l'en-tête
with st.container(key="carte_guide"):
    st.markdown(corps)
st.download_button("Télécharger le guide", texte, file_name="guide-de-test-fraudguard.md", mime="text/markdown",
                   icon=":material/download:")
