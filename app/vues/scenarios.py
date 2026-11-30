"""Scénarios : quelques paiements typiques rejoués d'un clic, pour montrer le modèle en démo (POST /score)."""

import html
import uuid
from datetime import datetime, timedelta

import streamlit as st

from app import design, session, ui
from app.client import ApiError

session.exiger("testeur")
api = session.api()
design.entete("clapperboard-play", "Scénarios", "Une suite de paiements sur une carte de test, "
              "rejouée d'un clic, pour voir comment le modèle réagit.", "beurre")


def paiement(carte, montant, categorie, heures_avant=0.0, distance=10.0, heure=None):
    quand = datetime.now().astimezone() - timedelta(hours=heures_avant)
    if heure is not None:
        quand = quand.replace(hour=heure, minute=12)
    return {"transaction_id": uuid.uuid4().hex, "card_id": carte, "event_time": int(quand.timestamp() * 1000),
            "amount": montant, "category": categorie, "merchant": "Kirlin and Sons", "merch_lat": 48.62,
            "merch_long": 2.44, "distance_km": distance, "city_pop": 52_000, "schema_version": 1}


SCENARIOS = {
    "normal": ("coffee", "menthe", "Une journée normale",
               "Courses, essence, restaurant : des montants habituels, près de chez soi.",
               lambda c: [paiement(c, 54.3, "grocery_pos", 6), paiement(c, 38.0, "gas_transport", 4),
                          paiement(c, 27.9, "food_dining", 1)]),
    "nuit": ("moon-stars", "lavande", "Achat de nuit en ligne",
             "Après quelques petits achats, un gros paiement en ligne à 3 h du matin.",
             lambda c: [paiement(c, 22.0, "grocery_pos", 30), paiement(c, 18.5, "food_dining", 26),
                        paiement(c, 949.0, "shopping_net", heure=3)]),
    "loin": ("plane", "rose", "Carte utilisée loin de chez soi",
             "Plusieurs paiements rapprochés à plus de 800 km du domicile.",
             lambda c: [paiement(c, 120.0, "shopping_pos", 0.5, distance=850),
                        paiement(c, 310.0, "shopping_pos", 0.3, distance=860),
                        paiement(c, 480.0, "misc_pos", 0.1, distance=870)]),
}

lancer = None
for col, (cle, (icone, teinte, titre, texte, _)) in zip(st.columns(3), SCENARIOS.items(), strict=True):
    with col, st.container(key=f"carte_scenario_{cle}"):
        fond, encre = design.TEINTES[teinte]
        st.html(f'<div class="fg-entete-icone" style="background:{fond};color:{encre};margin-bottom:.9rem">'
                f'{design.icone(icone)}</div><div style="font-weight:700;font-size:1.02rem">{html.escape(titre)}</div>'
                f'<p class="fg-doux" style="min-height:3.2em">{html.escape(texte)}</p>')
        if st.button("Lancer", key=f"lancer_{cle}", type="primary", use_container_width=True, icon=":material/play_arrow:"):
            lancer = cle

if lancer is None:
    st.stop()

icone, teinte, titre, _, fabrique = SCENARIOS[lancer]
carte = f"scenario-{uuid.uuid4().hex[:8]}"
etapes = []
for tx in fabrique(carte):
    try:
        etapes.append((tx, api.score(tx)))
    except ApiError as e:
        session.afficher_erreur(e)
        st.stop()

with st.container(key="carte_resultat_scenario"):
    design.titre_carte(icone, f"Résultat · {titre}")
    for tx, r in etapes:
        teinte_d = design.TEINTE_DECISION.get(r["decision"], "gris")
        g, m, d = st.columns([2, 3, 2], vertical_alignment="center")
        g.html(f'<div style="font-weight:700">{html.escape(ui.montant(tx["amount"]))}</div>'
               f'<div class="fg-doux">{html.escape(ui.date_ms(tx["event_time"]))} · {html.escape(ui.categorie(tx["category"]))}'
               f' · {tx["distance_km"]:.0f} km</div>')
        m.html(design.raisons(r["raisons"][:1]))
        d.html('<div style="text-align:right">' + design.pastille(
            f'{ui.DECISIONS.get(r["decision"], r["decision"])} · {r["score"]:.2f}', teinte_d) + "</div>")
    st.caption(f"Carte de test : {carte}")
