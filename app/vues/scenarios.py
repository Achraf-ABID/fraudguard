"""Scénarios : quelques paiements typiques rejoués d'un clic, pour montrer le modèle en démo (POST /score)."""

import uuid
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError

session.exiger("testeur")
api = session.api()
st.title("🎬 Scénarios")
st.caption("Chaque scénario envoie une suite de paiements sur une carte de test, puis montre les décisions.")


def paiement(carte, montant, categorie, heures_avant=0, distance=10.0, heure=None):
    quand = datetime.now().astimezone() - timedelta(hours=heures_avant)
    if heure is not None:
        quand = quand.replace(hour=heure, minute=12)
    return {"transaction_id": uuid.uuid4().hex, "card_id": carte, "event_time": int(quand.timestamp() * 1000),
            "amount": montant, "category": categorie, "merchant": "Kirlin and Sons", "merch_lat": 48.62,
            "merch_long": 2.44, "distance_km": distance, "city_pop": 52_000, "schema_version": 1}


SCENARIOS = {
    "Une journée normale": (
        "Courses, essence, restaurant : des montants habituels, près de chez soi.",
        lambda c: [paiement(c, 54.3, "grocery_pos", 6), paiement(c, 38.0, "gas_transport", 4),
                   paiement(c, 27.9, "food_dining", 1)],
    ),
    "Achat de nuit en ligne": (
        "Après quelques petits achats, un gros paiement en ligne à 3 h du matin.",
        lambda c: [paiement(c, 22.0, "grocery_pos", 30), paiement(c, 18.5, "food_dining", 26),
                   paiement(c, 949.0, "shopping_net", heure=3)],
    ),
    "Carte utilisée loin de chez soi": (
        "Plusieurs paiements rapprochés à plus de 800 km du domicile.",
        lambda c: [paiement(c, 120.0, "shopping_pos", 0.5, distance=850),
                   paiement(c, 310.0, "shopping_pos", 0.3, distance=860),
                   paiement(c, 480.0, "misc_pos", 0.1, distance=870)],
    ),
}

nom = st.radio("Scénario", list(SCENARIOS), horizontal=True)
st.write(SCENARIOS[nom][0])
if not st.button("Lancer", type="primary"):
    st.stop()

carte = f"scenario-{uuid.uuid4().hex[:8]}"
lignes = []
for tx in SCENARIOS[nom][1](carte):
    try:
        r = api.score(tx)
    except ApiError as e:
        session.afficher_erreur(e)
        st.stop()
    lignes.append({"Heure": ui.date_ms(tx["event_time"]), "Montant": ui.montant(tx["amount"]),
                   "Commerce": ui.categorie(tx["category"]), "Distance": f"{tx['distance_km']:.0f} km",
                   "Décision": ui.DECISIONS.get(r["decision"], r["decision"]), "Score": r["score"],
                   "Raison principale": r["raisons"][0]["libelle"] if r["raisons"] else ""})

st.dataframe(pd.DataFrame(lignes), hide_index=True, use_container_width=True,
             column_config={"Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1, format="%.2f")})
st.caption(f"Carte de test : `{carte}`")
