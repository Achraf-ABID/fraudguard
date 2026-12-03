"""Journal d'audit (GET /audit) : qui a consulté ou modifié quoi, et pourquoi. Lecture seule."""

import pandas as pd
import streamlit as st

from app import design, session, ui
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
design.entete("document-signed", "Journal d'audit", "Chaque recherche, consultation de fiche ou de carte, blocage, "
              "traitement, import, demande RGPD ou réglage. En ajout seul : rien ne s'efface.", "lavande")

with st.container(key="carte_filtres_audit"):
    c1, c2, c3 = st.columns(3)
    utilisateur = c1.text_input("Utilisateur", icon=":material/person:")
    action = c2.selectbox("Action", ["", *ui.ACTIONS_AUDIT], format_func=lambda x: ui.action_audit(x) if x else "Toutes")
    client_id = c3.text_input("Numéro client", icon=":material/tag:")

try:
    lignes = api.audit(utilisateur=utilisateur.strip(), action=action, client_id=client_id.strip())["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not lignes:
    design.vide("document-signed", "Aucune ligne pour ces filtres. Les actions des utilisateurs apparaîtront ici.")
    st.stop()

st.dataframe(pd.DataFrame([{
    "Date": ui.date_iso(x.get("fait_le")), "Utilisateur": x.get("utilisateur"), "Rôle": x.get("role"),
    "Action": ui.action_audit(x.get("action")), "Objet": x.get("objet"), "Identifiant": x.get("objet_id"),
    "Client": x.get("client_id"), "Motif": x.get("motif"), "IP": x.get("ip"),
} for x in lignes]), hide_index=True, use_container_width=True)
