"""Clients : recherche, fiche, cartes et historique (GET /clients…, GET /cards/{id}/profile).

Le masquage est fait par l'API selon le rôle : le site affiche ce qu'il reçoit.
Chaque ouverture de fiche crée une ligne d'audit côté API.
"""

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError

s = session.exiger("testeur")
api = session.api()
st.title("👤 Clients")

q = st.text_input("Rechercher", placeholder="Nom, ville ou numéro client (2 caractères minimum)")
if len(q.strip()) < 2:
    st.stop()

try:
    resultats = api.chercher_clients(q.strip())["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not resultats:
    st.info("Aucun client trouvé.")
    st.stop()

choix = st.selectbox(
    f"{len(resultats)} résultat(s)", resultats,
    format_func=lambda c: f"n° {c['client_id']} · {c['nom_affiche']} · {c['ville']} · "
                          f"{c['nb_cartes']} carte(s) · risque {ui.RISQUES.get(c['niveau_risque'], c['niveau_risque'])}",
)

motif = None
if s.role in ("analyste", "superviseur"):
    obligatoire = s.role == "analyste"
    motif = st.text_input(
        "Motif de consultation" + (" (obligatoire)" if obligatoire else " (recommandé)"),
        placeholder="Ex. : a-8812 (numéro d'alerte)",
        help="Il est enregistré dans le journal d'audit avec votre nom.",
    ).strip() or None
    if obligatoire and not motif:
        st.caption("Indiquez un motif pour ouvrir la fiche.")
        st.stop()

if not st.toggle("Ouvrir la fiche", help="L'ouverture est tracée dans le journal d'audit."):
    st.stop()

try:
    fiche = api.fiche_client(choix["client_id"], motif=motif)
    historique = api.transactions_client(choix["client_id"], motif=motif)["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

ident = fiche["identite"]
st.subheader(f"Client n° {fiche['client_id']}")
c1, c2, c3 = st.columns(3)
c1.markdown(f"**Nom** : {' '.join(x for x in (ident.get('prenom'), ident.get('nom')) if x) or '—'}  \n"
            f"**Adresse** : {ident.get('adresse') or '_masquée_'}")
c2.markdown(f"**Âge** : {ident.get('date_naissance') or fiche.get('tranche_age') or '—'}  \n"
            f"**Métier** : {ident.get('metier') or '_masqué_'}")
c3.markdown(f"**Risque** : {ui.RISQUES.get(fiche['niveau_risque'], fiche['niveau_risque'])}  \n"
            f"**Alertes ouvertes** : {fiche['alertes_ouvertes']}")

st.markdown("**Cartes**")
for carte in fiche["cartes"]:
    with st.expander(f"{carte['numero']} · {'🔒 bloquée' if carte['statut'] == 'bloquee' else 'active'}"):
        try:
            p = api.profil_carte(carte["card_id"])
            st.markdown(f"- Paiements dernière heure : {p['nb_tx_1h']} · sur 24 h : {p['nb_tx_24h']}\n"
                        f"- Montant moyen sur 30 j : {ui.montant(p['montant_moyen_30j'])}\n"
                        f"- Dernier paiement : {ui.date_iso(p['derniere_tx'])}")
        except ApiError as e:
            session.afficher_erreur(e)

st.markdown("**Derniers paiements**")
if historique:
    st.dataframe(pd.DataFrame([{
        "Date": ui.date_ms(t["event_time"]), "Montant": ui.montant(t["amount"]),
        "Commerce": ui.categorie(t["category"]), "Commerçant": t["merchant"],
        "Décision": ui.DECISIONS.get(t["decision"], t["decision"]), "Score": t["score"],
        "Alerte": t["alert_id"] or "",
    } for t in historique]), hide_index=True, use_container_width=True)
else:
    st.caption("Aucun paiement.")
