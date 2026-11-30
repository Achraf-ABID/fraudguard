"""Tester un paiement : on saisit une transaction, l'API rend sa décision (POST /score).

Les champs sont ceux du contrat Avro contracts/transaction.avsc.
"""

import time
import uuid
from datetime import datetime

import streamlit as st

from app import session, ui
from app.client import ApiError

session.exiger("testeur")
api = session.api()
st.title("🧪 Tester un paiement")
st.caption("Le paiement est envoyé à l'API comme s'il venait de Kafka. Si le score dépasse le seuil, une alerte est créée.")

with st.form("paiement"):
    c1, c2 = st.columns(2)
    montant = c1.number_input("Montant ($)", min_value=0.01, value=42.50, step=10.0)
    categorie = c2.selectbox("Commerce", list(ui.CATEGORIES), format_func=ui.categorie,
                             index=list(ui.CATEGORIES).index("grocery_pos"))
    commercant = c1.text_input("Commerçant", value="Rippin, Kub and Mann")
    quand = c2.time_input("Heure du paiement", value=datetime.now().time().replace(second=0, microsecond=0))
    distance = c1.number_input("Distance domicile → commerçant (km)", min_value=0.0, value=12.0, step=5.0)
    city_pop = c2.number_input("Habitants de la ville du client", min_value=1, value=3495, step=1000)
    card_id = st.text_input("Carte (card_id)", value=st.session_state.get("dernier_card_id", "carte-de-test"),
                            help="Identifiant caché de la carte (HMAC). Une carte inconnue est notée sans historique.")
    envoyer = st.form_submit_button("Analyser", type="primary")

if not envoyer:
    st.stop()

aujourd_hui = datetime.now().astimezone()
event_time = int(aujourd_hui.replace(hour=quand.hour, minute=quand.minute, second=0, microsecond=0).timestamp() * 1000)
transaction = {
    "transaction_id": uuid.uuid4().hex, "card_id": card_id.strip(), "event_time": event_time,
    "amount": float(montant), "category": categorie, "merchant": commercant,
    "merch_lat": 48.62, "merch_long": 2.44, "distance_km": float(distance), "city_pop": int(city_pop),
    "schema_version": 1,
}
st.session_state["dernier_card_id"] = card_id.strip()

debut = time.perf_counter()
try:
    r = api.score(transaction)
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()
aller_retour_ms = (time.perf_counter() - debut) * 1000

couleur = {"accepter": "green", "3ds": "orange", "refuser": "red"}.get(r["decision"], "gray")
st.markdown(f"## :{couleur}[{ui.DECISIONS.get(r['decision'], r['decision'])}]")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Score", f"{r['score']:.2f}")
c2.metric("Seuil 3DS", f"{r['seuils']['seuil_3ds']:.2f}")
c3.metric("Seuil de refus", f"{r['seuils']['seuil_refus']:.2f}")
c4.metric("Temps de réponse", f"{r['latence_ms']} ms", help=f"Aller-retour vu du site : {aller_retour_ms:.0f} ms")
st.progress(min(max(r["score"], 0.0), 1.0))
st.markdown("**Pourquoi ?**")
for raison in r["raisons"]:
    st.markdown(f"- {raison['libelle']} _(impact {raison['impact']:+.2f})_")
st.caption(f"Modèle `{r['model_version']}` · paiement `{r['transaction_id']}`")
