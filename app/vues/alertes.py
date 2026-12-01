"""Alertes : la file à traiter, le détail et les actions (GET/PATCH /alerts, POST /cards/{id}/block).

Le document affiché suit contracts/alert.schema.json (M4-01).
"""

import html

import pandas as pd
import streamlit as st

from app import design, session, ui
from app.client import ApiError

s = session.exiger("testeur")
api = session.api()
design.entete("bell-ring", "Alertes", "Les paiements notés 3D Secure ou refusés, les plus suspects en premier.", "rose")

filtre = st.segmented_control(
    "Afficher", ["ouverte", "confirmee", "fausse_alerte", "toutes"], default="ouverte",
    format_func=lambda x: {"toutes": "Toutes"}.get(x, ui.STATUTS_ALERTE.get(x, x)), label_visibility="collapsed",
) or "ouverte"

try:
    alertes = api.alertes(statut=filtre)["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not alertes:
    design.vide("check-circle", "Aucune alerte ici. Tout est calme.")
    st.stop()

tableau = pd.DataFrame([{
    "Alerte": a["alert_id"],
    "Score": a["score"],
    "Décision": ui.DECISIONS.get(a["decision"], a["decision"]),
    "Montant": ui.montant(a["amount"]),
    "Commerce": ui.categorie(a["category"]),
    "Paiement le": ui.date_ms(a["event_time"]),
    "Statut": ui.STATUTS_ALERTE.get(a["statut"], a["statut"]),
} for a in alertes])
st.caption(f"{len(alertes)} alerte(s) · cliquez sur une ligne pour l'ouvrir")
choix = st.dataframe(
    tableau.style.map(design.style_cellule, subset=["Décision", "Statut"]),
    hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row", height=320,
    column_config={"Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1, format="%.2f")},
)
lignes = choix.selection.rows
if not lignes:
    st.stop()

try:
    a = api.alerte(alertes[lignes[0]]["alert_id"])
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

gauche, droite = st.columns([3, 2], gap="medium")
with gauche, st.container(key="carte_alerte"):
    st.html(
        '<div class="fg-ligne">'
        + design.pastille(a["alert_id"], "gris", "bell-ring")
        + design.pastille(ui.DECISIONS.get(a["decision"], a["decision"]), design.TEINTE_DECISION.get(a["decision"], "gris"))
        + design.pastille(ui.STATUTS_ALERTE.get(a["statut"], a["statut"]), design.TEINTE_STATUT.get(a["statut"], "gris"))
        + "</div>"
        f'<div class="fg-montant" style="margin-top:.8rem">{html.escape(ui.montant(a["amount"]))}</div>'
        f'<div class="fg-doux">{html.escape(a["merchant"])} · {html.escape(ui.categorie(a["category"]))} · '
        f'{html.escape(ui.date_ms(a["event_time"]))}</div>'
        + design.jauge(a["score"], a["seuils"]["seuil_3ds"], a["seuils"]["seuil_refus"])
        + f'<div class="fg-titre-carte" style="margin-top:1.3rem">{design.icone("sparkles")}'
        f'Pourquoi un score de {a["score"]:.2f} ?</div>'
        + design.raisons(a["raisons"])
        + f'<div class="fg-doux" style="margin-top:.8rem">Modèle {html.escape(a["model_version"])}</div>'
    )

with droite:
    ctx = a.get("contexte_carte") or {}
    with st.container(key="carte_contexte"):
        design.titre_carte("credit-card", "La carte à ce moment-là")
        st.html(design.infos([
            ("fingerprint", "Carte", ui.carte_courte(a["card_id"])),
            ("lock" if ctx.get("statut") == "bloquee" else "unlock", "Statut",
             "bloquée" if ctx.get("statut") == "bloquee" else "active"),
            ("time-past", "Paiements 24 h", str(ctx.get("nb_tx_24h", "—"))),
            ("chart-line-up", "Moyenne 30 j", ui.montant(ctx.get("montant_moyen_30j"))),
        ]))
        if a["traitee_par"]:
            st.html(f'<p class="fg-doux" style="margin-top:.9rem">Traitée par {html.escape(a["traitee_par"])} '
                    f'le {html.escape(ui.date_iso(a["traitee_le"]))}'
                    + (f"<br>« {html.escape(a['commentaire'])} »" if a["commentaire"] else "") + "</p>")

    if not s.a_le_role("analyste"):
        st.info("Le traitement des alertes est réservé aux analystes.", icon=":material/info:")
        st.stop()

    if a["statut"] == "ouverte":
        with st.container(key="carte_traitement"), st.form(f"traiter-{a['alert_id']}", border=False):
            design.titre_carte("check-circle", "Traiter l'alerte")
            verdict = st.radio("Verdict", ["confirmee", "fausse_alerte"], format_func=ui.STATUTS_ALERTE.get,
                               horizontal=True, label_visibility="collapsed")
            commentaire = st.text_area("Commentaire", placeholder="Ex. : client joint, il ne reconnaît pas le paiement. "
                                       "Pas de nom ni d'adresse ici.", max_chars=1000, height=90)
            if st.form_submit_button("Enregistrer", type="primary", use_container_width=True):
                try:
                    api.traiter_alerte(a["alert_id"], verdict, commentaire)
                    st.toast(f"Alerte {a['alert_id']} enregistrée.", icon=":material/check_circle:")
                    st.rerun()
                except ApiError as e:
                    session.afficher_erreur(e)

    if ctx.get("statut") != "bloquee":
        with st.container(key="carte_blocage"):
            design.titre_carte("lock", "Bloquer la carte")
            st.caption("Action séparée, avec sa propre ligne d'audit. Le motif est le numéro d'alerte.")
            commentaire_blocage = st.text_input("Commentaire", key=f"blocage-{a['alert_id']}",
                                                label_visibility="collapsed", placeholder="Commentaire (facultatif)")
            if st.button("Bloquer la carte", key=f"bouton-blocage-{a['alert_id']}", use_container_width=True):
                try:
                    api.bloquer_carte(a["card_id"], motif=a["alert_id"], commentaire=commentaire_blocage)
                    st.success("Carte bloquée. Les prochains paiements seront refusés.", icon=":material/lock:")
                except ApiError as e:
                    session.afficher_erreur(e)
