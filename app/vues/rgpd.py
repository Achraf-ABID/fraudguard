"""RGPD : droit d'accès (export) et droit à l'effacement (POST /rgpd/{client_id}/…). Réservé au superviseur."""

import streamlit as st

from app import session
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
st.title("🔐 Demandes RGPD")
st.caption("Chaque demande est enregistrée (table rgpd_demandes) et tracée dans le journal d'audit.")

client_id = st.text_input("Numéro client concerné", placeholder="Ex. : 102").strip()
if not client_id.isdigit():
    st.stop()

acces, effacement = st.tabs(["Droit d'accès", "Droit à l'effacement"])

with acces:
    st.markdown("Génère un fichier JSON avec **toutes** les données du client : identité, cartes, paiements, alertes. "
                "À remettre uniquement au client, par un canal sûr.")
    if st.button("Préparer l'export"):
        try:
            st.session_state["export_rgpd"] = (client_id, api.rgpd_export(int(client_id)))
        except ApiError as e:
            session.afficher_erreur(e)
    export = st.session_state.get("export_rgpd")
    if export and export[0] == client_id:
        st.download_button("Télécharger rgpd-" + client_id + ".json", export[1],
                           file_name=f"rgpd-{client_id}.json", mime="application/json", type="primary")

with effacement:
    st.markdown("Supprime l'identité du client et le lien entre ses cartes et lui. Les paiements sont **conservés "
                "anonymisés** (obligation légale) et le journal d'audit est gardé. **Action définitive.**")
    with st.form("effacement"):
        motif = st.text_input("Motif de la demande", placeholder="Ex. : demande écrite du 30/11/2026")
        sur = st.checkbox(f"Je confirme l'effacement définitif du client n° {client_id}")
        if st.form_submit_button("Effacer", type="primary"):
            if not motif.strip() or not sur:
                st.warning("Indiquez le motif et cochez la confirmation.")
            else:
                try:
                    r = api.rgpd_effacer(int(client_id), motif.strip())
                    st.success(f"Demande n° {r['demande_id']} traitée : identité supprimée, "
                               f"{r['effets']['cartes_dissociees']} carte(s) dissociée(s).")
                    st.caption(r["conservation_legale"])
                except ApiError as e:
                    session.afficher_erreur(e)
