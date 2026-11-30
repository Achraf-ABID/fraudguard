"""Alertes : la file à traiter, le détail et les actions (GET/PATCH /alerts, POST /cards/{id}/block).

Le document affiché suit contracts/alert.schema.json (M4-01).
"""

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError

s = session.exiger("testeur")
api = session.api()
st.title("🚨 Alertes")

filtre = st.segmented_control(
    "Afficher", ["ouverte", "confirmee", "fausse_alerte", "toutes"], default="ouverte",
    format_func=lambda x: {"toutes": "Toutes"}.get(x, ui.STATUTS_ALERTE.get(x, x)),
) or "ouverte"

try:
    alertes = api.alertes(statut=filtre)["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not alertes:
    st.success("Aucune alerte ici. 🎉")
    st.stop()

tableau = pd.DataFrame([{
    "Alerte": a["alert_id"],
    "Score": a["score"],
    "Décision": ui.DECISIONS.get(a["decision"], a["decision"]),
    "Montant": ui.montant(a["amount"]),
    "Commerce": ui.categorie(a["category"]),
    "Paiement le": ui.date_ms(a["event_time"]),
    "Carte": ui.carte_courte(a["card_id"]),
    "Statut": ui.STATUTS_ALERTE.get(a["statut"], a["statut"]),
} for a in alertes])
st.caption(f"{len(alertes)} alerte(s), les plus suspectes en premier. Cliquez sur une ligne pour l'ouvrir.")
choix = st.dataframe(
    tableau, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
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

st.divider()
st.subheader(f"Alerte {a['alert_id']} · {ui.DECISIONS.get(a['decision'], a['decision'])}")
gauche, droite = st.columns([3, 2])
with gauche:
    st.markdown(
        f"**{ui.montant(a['amount'])}** chez **{a['merchant']}** ({ui.categorie(a['category'])})  \n"
        f"le {ui.date_ms(a['event_time'])} · carte `{ui.carte_courte(a['card_id'])}`"
    )
    st.markdown(f"**Score {a['score']:.2f}** (3DS dès {a['seuils']['seuil_3ds']:.2f}, "
                f"refus dès {a['seuils']['seuil_refus']:.2f}) · modèle `{a['model_version']}`")
    st.markdown("**Pourquoi ?**")
    for r in a["raisons"]:
        st.markdown(f"- {r['libelle']} _(impact {r['impact']:+.2f})_")
with droite:
    ctx = a.get("contexte_carte") or {}
    st.markdown("**La carte à ce moment-là**")
    st.markdown(
        f"- Statut : {'🔒 bloquée' if ctx.get('statut') == 'bloquee' else 'active'}\n"
        f"- Paiements sur 24 h : {ctx.get('nb_tx_24h', '—')}\n"
        f"- Montant moyen sur 30 j : {ui.montant(ctx.get('montant_moyen_30j'))}"
    )
    st.markdown(f"**Statut** : {ui.STATUTS_ALERTE.get(a['statut'], a['statut'])}")
    if a["traitee_par"]:
        st.caption(f"Traitée par {a['traitee_par']} le {ui.date_iso(a['traitee_le'])}")
        if a["commentaire"]:
            st.caption(f"« {a['commentaire']} »")

if not s.a_le_role("analyste"):
    st.info("Le traitement des alertes est réservé aux analystes.")
    st.stop()

if a["statut"] == "ouverte":
    with st.form(f"traiter-{a['alert_id']}"):
        st.markdown("**Traiter l'alerte**")
        verdict = st.radio("Verdict", ["confirmee", "fausse_alerte"], format_func=ui.STATUTS_ALERTE.get,
                           horizontal=True)
        commentaire = st.text_area("Commentaire", placeholder="Ex. : client joint, il ne reconnaît pas le paiement. "
                                   "Pas de nom ni d'adresse ici.", max_chars=1000)
        if st.form_submit_button("Enregistrer", type="primary"):
            try:
                api.traiter_alerte(a["alert_id"], verdict, commentaire)
                st.toast(f"Alerte {a['alert_id']} enregistrée.", icon="✅")
                st.rerun()
            except ApiError as e:
                session.afficher_erreur(e)

if (a.get("contexte_carte") or {}).get("statut") != "bloquee":
    with st.expander("🔒 Bloquer la carte"):
        st.caption("Action séparée du traitement, avec sa propre ligne d'audit. Le motif est le numéro d'alerte.")
        commentaire_blocage = st.text_input("Commentaire", key=f"blocage-{a['alert_id']}")
        if st.button("Bloquer la carte", type="primary", key=f"bouton-blocage-{a['alert_id']}"):
            try:
                api.bloquer_carte(a["card_id"], motif=a["alert_id"], commentaire=commentaire_blocage)
                st.success("Carte bloquée. Les prochains paiements seront refusés.")
            except ApiError as e:
                session.afficher_erreur(e)
