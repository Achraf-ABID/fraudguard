"""Journal d'audit (GET /audit) : qui a consulté ou modifié quoi, et pourquoi. Lecture seule."""

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
st.title("📜 Journal d'audit")
st.caption("Chaque consultation de fiche, blocage, traitement d'alerte, import, demande RGPD ou réglage y est inscrit. "
           "Le journal est en ajout seul : rien ne peut y être modifié ni supprimé.")

ACTIONS = ["", "lecture_fiche", "blocage_carte", "traitement_alerte", "import_fichier",
           "export_rgpd", "effacement_rgpd", "reglage_seuils"]
c1, c2, c3 = st.columns(3)
utilisateur = c1.text_input("Utilisateur")
action = c2.selectbox("Action", ACTIONS, format_func=lambda x: x.replace("_", " ") or "Toutes")
client_id = c3.text_input("Numéro client")

try:
    lignes = api.audit(utilisateur=utilisateur.strip(), action=action, client_id=client_id.strip())["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not lignes:
    st.info("Aucune ligne pour ces filtres.")
    st.stop()

st.dataframe(pd.DataFrame([{
    "Date": ui.date_iso(x.get("fait_le")), "Utilisateur": x.get("utilisateur"), "Rôle": x.get("role"),
    "Action": (x.get("action") or "").replace("_", " "), "Objet": x.get("objet"),
    "Client": x.get("client_id"), "Motif": x.get("motif"), "IP": x.get("ip"),
} for x in lignes]), hide_index=True, use_container_width=True)
