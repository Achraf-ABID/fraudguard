"""RGPD : droit d'accès (export) et droit à l'effacement (POST /rgpd/{client_id}/…, M2-11). Réservé au superviseur."""

import json

import streamlit as st

from app import design, session, ui
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
design.entete("user-lock", "Demandes RGPD", "Chaque demande est enregistrée et tracée dans le journal d'audit.", "rose")

with st.container(key="carte_rgpd_client"):
    client_id = st.text_input("Numéro du client concerné", placeholder="Ex. : 102", icon=":material/tag:").strip()
if not client_id.isdigit():
    design.vide("user-lock", "Entrez le numéro du client qui a fait la demande.")
    st.stop()

acces, effacement = st.columns(2, gap="medium")

with acces, st.container(key="carte_rgpd_acces"):
    design.titre_carte("file-export", "Droit d'accès")
    st.html('<p class="fg-doux">Un fichier JSON avec <b>toutes</b> les données du client : identité, cartes, '
            "paiements, alertes. À remettre uniquement au client, par un canal sûr.</p>")
    if st.button("Préparer l'export", icon=":material/description:"):
        try:
            st.session_state["export_rgpd"] = (client_id, api.rgpd_export(int(client_id)))
        except ApiError as e:
            session.afficher_erreur(e)
    export = st.session_state.get("export_rgpd")
    if export and export[0] == client_id:
        resume = ui.resume_export_rgpd(json.loads(export[1]))
        st.html(design.infos([(icone, libelle, valeur) for icone, libelle, valeur in resume]))
        st.download_button(f"Télécharger rgpd-{client_id}.json", export[1], file_name=f"rgpd-{client_id}.json",
                           mime="application/json", type="primary", icon=":material/download:")

with effacement, st.container(key="carte_rgpd_effacement"):
    design.titre_carte("trash", "Droit à l'effacement")
    st.html('<p class="fg-doux">Supprime l\'identité et le lien entre les cartes et le client. Les paiements restent, '
            "<b>anonymisés</b> (obligation légale), et l'audit est gardé. " + design.pastille("Définitif", "rose") + "</p>")
    with st.form("effacement", border=False):
        motif = st.text_input("Motif de la demande", placeholder="Ex. : demande écrite du 30/11/2026")
        sur = st.checkbox(f"Je confirme l'effacement définitif du client n° {client_id}")
        if st.form_submit_button("Effacer", type="primary", icon=":material/delete:"):
            if not motif.strip() or not sur:
                st.warning("Indiquez le motif et cochez la confirmation.", icon=":material/info:")
            else:
                try:
                    r = api.rgpd_effacer(int(client_id), motif.strip())
                    st.success(f"Demande n° {r['demande_id']} traitée : identité supprimée.", icon=":material/check_circle:")
                    st.html('<ul class="fg-doux">' + "".join(f"<li>{ligne}</li>" for ligne in ui.effets_effacement(r))
                            + "</ul>")
                    if r.get("a_reprendre"):
                        st.error("Attention : identité effacée, mais des copies restent à nettoyer : "
                                 + ", ".join(r["a_reprendre"]) + ". Prévenez Achraf (M2) pour relancer le nettoyage.",
                                 icon=":material/error:")
                except ApiError as e:
                    session.afficher_erreur(e)
