"""Clients : recherche, fiche, cartes et historique (GET /clients…, GET /cards/{id}/profile).

Le masquage est fait par l'API selon le rôle : le site affiche ce qu'il reçoit.
Chaque ouverture de fiche crée une ligne d'audit côté API.
"""

import html

import pandas as pd
import streamlit as st

from app import design, session, ui
from app.client import ApiError

s = session.exiger("testeur")
api = session.api()
design.entete("users", "Clients", "Recherche, fiche et historique. Les données sont masquées selon votre rôle.", "lavande")

with st.container(key="carte_recherche"):
    q = st.text_input("Rechercher", placeholder="Nom, ville ou numéro client (2 caractères minimum)",
                      label_visibility="collapsed", icon=":material/search:")
if len(q.strip()) < 2:
    design.vide("search", "Tapez un nom, une ville ou un numéro de client pour commencer.")
    st.stop()

try:
    resultats = api.chercher_clients(q.strip())["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

if not resultats:
    design.vide("search", "Aucun client trouvé.")
    st.stop()

choix = st.selectbox(
    f"{len(resultats)} résultat(s)", resultats,
    format_func=lambda c: f"n° {c['client_id']} · {c['nom_affiche'] or 'nom non renseigné'} · {c['ville'] or '—'} · "
                          f"{c['nb_cartes']} carte(s) · risque {ui.RISQUES.get(c['niveau_risque'], c['niveau_risque']).lower()}",
)

motif = None
c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
if s.role in ("analyste", "superviseur"):
    obligatoire = s.role == "analyste"
    motif = c1.text_input(
        "Motif de consultation" + (" (obligatoire)" if obligatoire else " (recommandé)"),
        placeholder="Ex. : a-8812 (numéro d'alerte)", help="Enregistré dans le journal d'audit avec votre nom.",
    ).strip() or None
ouvrir = c2.toggle("Ouvrir la fiche", help="L'ouverture est tracée dans le journal d'audit.")
if s.role == "analyste" and not motif:
    st.caption("Indiquez un motif pour ouvrir la fiche.")
    st.stop()
if not ouvrir:
    st.stop()

try:
    fiche = api.fiche_client(choix["client_id"], motif=motif)
    historique = api.transactions_client(choix["client_id"], motif=motif)["items"]
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

ident = fiche["identite"]
nom = " ".join(x for x in (ident.get("prenom"), ident.get("nom")) if x) or "Nom non renseigné"
gauche, droite = st.columns([3, 2], gap="medium")
with gauche, st.container(key="carte_fiche"):
    risque = fiche["niveau_risque"]
    st.html(
        f'<div class="fg-ligne" style="justify-content:space-between"><div class="fg-ligne">'
        f'<div class="fg-avatar" style="width:52px;height:52px;font-size:1.2rem">{html.escape(nom[:1])}</div>'
        f'<div><div style="font-weight:800;font-size:1.25rem">{html.escape(nom)}</div>'
        f'<div class="fg-doux">Client n° {fiche["client_id"]}</div></div></div>'
        + design.pastille(f"Risque {ui.RISQUES.get(risque, risque).lower()}", design.TEINTE_RISQUE.get(risque, "gris"))
        + '</div><div style="height:1rem"></div>'
        + design.infos([
            ("map-marker", "Adresse", ui.champ_identite(ident.get("adresse"), "adresse", s.role)),
            ("id-badge", "Âge", ui.champ_identite(ident.get("date_naissance") or fiche.get("tranche_age"),
                                                   "date_naissance", s.role)),
            ("user", "Métier", ui.champ_identite(ident.get("metier"), "metier", s.role)),
            ("bell-ring", "Alertes ouvertes", str(fiche["alertes_ouvertes"])),
        ])
    )

with droite, st.container(key="carte_cartes"):
    design.titre_carte("credit-card", "Cartes")
    for carte in fiche["cartes"]:
        bloquee = carte["statut"] == "bloquee"
        with st.expander(f"{carte['numero']} · {'bloquée' if bloquee else 'active'}",
                         icon=":material/lock:" if bloquee else ":material/credit_card:"):
            try:
                p = api.profil_carte(carte["card_id"])
                st.html(design.infos([
                    ("clock", "Dernière heure", f"{p['nb_tx_1h']} paiement(s)"),
                    ("time-past", "24 heures", f"{p['nb_tx_24h']} paiement(s)"),
                    ("chart-line-up", "Moyenne 30 j", ui.montant(p["montant_moyen_30j"])),
                    ("marker-time", "Dernier paiement", ui.date_iso(p["derniere_tx"])),
                ]))
            except ApiError as e:
                session.afficher_erreur(e)

st.html('<div class="fg-titre-carte" style="margin-top:1rem">' + design.icone("time-past") + "Derniers paiements</div>")
if historique:
    st.dataframe(pd.DataFrame([{
        "Date": ui.date_ms(t["event_time"]), "Montant": ui.montant(t["amount"]),
        "Commerce": ui.categorie(t["category"]), "Commerçant": t["merchant"],
        "Décision": ui.DECISIONS.get(t["decision"], t["decision"]), "Score": t["score"],
        "Alerte": t["alert_id"] or "",
    } for t in historique]).style.map(design.style_cellule, subset=["Décision"]),
        hide_index=True, use_container_width=True,
        column_config={"Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1, format="%.2f")})
else:
    design.vide("credit-card", "Aucun paiement.")
