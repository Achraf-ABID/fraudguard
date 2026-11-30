"""Réglages des seuils (GET/PUT /config/thresholds) : on simule d'abord, on applique ensuite."""

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
st.title("🎚️ Réglages des seuils")

try:
    actuels = api.seuils()
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

st.markdown(f"Seuils actuels : **3DS dès {actuels['seuil_3ds']:.2f}**, **refus dès {actuels['seuil_refus']:.2f}**  \n"
            f"_Modifiés le {ui.date_iso(actuels['maj_le'])} par {actuels['maj_par']} · modèle `{actuels['model_version']}`_")
st.caption("En dessous du seuil 3DS le paiement est accepté ; entre les deux, le client confirme (3D Secure) ; "
           "au-dessus du seuil de refus, il est refusé.")

seuil_3ds, seuil_refus = st.slider(
    "Nouveaux seuils", min_value=0.0, max_value=1.0, step=0.01,
    value=(float(actuels["seuil_3ds"]), float(actuels["seuil_refus"])),
)
if not 0 < seuil_3ds < seuil_refus <= 1:
    st.warning("Il faut 0 < seuil 3DS < seuil de refus ≤ 1.")
    st.stop()

if st.button("Simuler sur les dernières 24 h"):
    try:
        st.session_state["simulation"] = (seuil_3ds, seuil_refus, api.regler_seuils(seuil_3ds, seuil_refus, simuler=True))
    except ApiError as e:
        session.afficher_erreur(e)

simulation = st.session_state.get("simulation")
if simulation and simulation[:2] == (seuil_3ds, seuil_refus):
    sim = simulation[2]
    st.table(pd.DataFrame({
        cote: [str(sim[cle]["refus"]), str(sim[cle]["3ds"]), str(sim[cle]["fraudes_manquees"]),
               ui.montant(sim["cout_estime"][cle])]
        for cote, cle in (("Avant", "avant"), ("Après", "apres"))
    }, index=["Refus", "3D Secure", "Fraudes manquées", "Coût estimé"]))
    if st.button("Appliquer ces seuils", type="primary"):
        try:
            api.regler_seuils(seuil_3ds, seuil_refus)
            st.session_state.pop("simulation", None)
            st.toast("Seuils appliqués. Le changement est tracé dans le journal d'audit.", icon="✅")
            st.rerun()
        except ApiError as e:
            session.afficher_erreur(e)
else:
    st.caption("Simulez avant d'appliquer : le bouton « Appliquer » apparaît après la simulation.")
