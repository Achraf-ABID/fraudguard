"""Tester un paiement : on saisit une transaction, l'API rend sa décision (POST /score).

Les champs sont ceux du contrat Avro contracts/transaction.avsc.
"""

import html
import time
import uuid
from datetime import UTC, datetime

import streamlit as st

from app import design, session, ui
from app.client import ApiError

session.exiger("testeur")
api = session.api()
# POST /score ne publie pas dans Kafka : sur la vraie plateforme, seul le flux « decisions » crée des alertes (M4-04)
design.entete("flask", "Tester un paiement",
              "Mode démo : une règle simple note le paiement. Au-dessus du seuil, une alerte est créée."
              if session.config().demo else
              "Le paiement est noté par le même modèle que le flux réel. C'est un test : il ne crée pas d'alerte.",
              "ciel")

formulaire, resultat = st.columns([1, 1], gap="medium")

with formulaire, st.container(key="carte_formulaire"), st.form("paiement", border=False):
    design.titre_carte("credit-card", "Le paiement")
    c1, c2 = st.columns(2)
    montant = c1.number_input("Montant ($)", min_value=0.01, value=42.50, step=10.0)
    # Heure par défaut figée à l'ouverture : si elle suivait l'horloge, Streamlit effacerait l'heure saisie
    heure = st.session_state.setdefault("heure_par_defaut",
                                        datetime.now(ui.PARIS).time().replace(second=0, microsecond=0))
    quand = c2.time_input("Heure", value=heure)
    categorie = st.selectbox("Commerce", list(ui.CATEGORIES), format_func=ui.categorie,
                             index=list(ui.CATEGORIES).index("grocery_pos"))
    commercant = st.text_input("Commerçant", value="Rippin, Kub and Mann")
    c1, c2 = st.columns(2)
    distance = c1.number_input("Distance du domicile (km)", min_value=0.0, value=12.0, step=5.0)
    city_pop = c2.number_input("Habitants de la ville", min_value=1, value=3495, step=1000)
    card_id = st.text_input("Carte (card_id)", value=st.session_state.get("dernier_card_id", "carte-de-test"),
                            help="Identifiant caché de la carte (HMAC). Une carte inconnue est notée sans historique.")
    envoyer = st.form_submit_button("Analyser le paiement", type="primary", use_container_width=True)

with resultat:
    if not envoyer and "dernier_score" not in st.session_state:
        design.vide("sparkles", "La décision du modèle apparaîtra ici.")
        st.stop()

    if envoyer:
        # Heure saisie = heure locale du porteur, envoyée telle quelle (docs/donnees.md § 5) : pas de conversion
        moment = datetime.combine(datetime.now(ui.PARIS).date(), quand.replace(second=0, microsecond=0), tzinfo=UTC)
        transaction = {
            "transaction_id": uuid.uuid4().hex, "card_id": card_id.strip(),
            "event_time": int(moment.timestamp() * 1000),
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
        st.session_state["dernier_score"] = (r, (time.perf_counter() - debut) * 1000)

    r, aller_retour_ms = st.session_state["dernier_score"]
    teinte = design.TEINTE_DECISION.get(r["decision"], "gris")
    fond, encre = design.TEINTES[teinte]
    icone = {"accepter": "check-circle", "3ds": "fingerprint", "refuser": "ban"}.get(r["decision"], "info")
    with st.container(key="carte_decision"):
        st.html(
            f'<div class="fg-ligne" style="gap:1rem"><div class="fg-entete-icone" style="background:{fond};color:{encre}">'
            f'{design.icone(icone)}</div><div><div class="fg-doux">Décision</div>'
            f'<div style="font-size:1.7rem;font-weight:800;color:{encre}">'
            f'{html.escape(ui.DECISIONS.get(r["decision"], r["decision"]))}</div></div></div>'
            + design.jauge(r["score"], r["seuils"]["seuil_3ds"], r["seuils"]["seuil_refus"])
        )
        design.grille(
            design.kpi("bullseye-arrow", "Score", f"{r['score']:.2f}", teinte=teinte),
            design.kpi("bolt", "Réponse API", f"{r['latence_ms']} ms", f"aller-retour {aller_retour_ms:.0f} ms", "menthe"),
        )
        st.html(f'<div class="fg-titre-carte">{design.icone("sparkles")}Pourquoi ?</div>' + design.raisons(r["raisons"])
                + f'<div class="fg-doux" style="margin-top:.8rem">Modèle {html.escape(r["model_version"])}</div>')
