"""Tableau de bord : les chiffres du jour (GET /stats/today). Ouvert à tous, admin compris (aucune donnée client)."""

import html
from datetime import date

import streamlit as st

from app import design, session, ui
from app.client import ApiError

s = session.session()
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]

try:
    stats = session.api().stats_today()
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

jour = date.fromisoformat(stats["date"])
design.entete("house-chimney", f"Bonjour {s.utilisateur.split('-')[0].capitalize()}",
              f"{JOURS[jour.weekday()].capitalize()} {jour.day} {MOIS[jour.month - 1]} · voici l'activité du jour")

design.grille(
    design.kpi("credit-card", "Paiements analysés", f"{stats['transactions']:,}".replace(",", " "),
               "depuis minuit", "ciel"),
    design.kpi("bell-ring", "Alertes à traiter", str(stats["alertes_ouvertes"]), "toutes dates confondues", "rose"),
    design.kpi("ban", "Taux de refus", ui.pourcentage(stats["taux_fraude"], 2), "paiements refusés", "peche"),
    design.kpi("bolt", "Latence p95", f"{stats['latence_p95_ms']} ms", "objectif < 200 ms", "menthe"),
)

if s.role == "admin":
    with st.container(key="carte_admin"):
        design.titre_carte("user-shield", "Votre rôle : administrateur")
        st.html('<p class="fg-doux">Supervision technique et gestion des comptes, sans aucune donnée client. '
                "Les tableaux de bord techniques sont dans Grafana.</p>")
    st.stop()

RACCOURCIS = {
    "testeur": [("flask", "Tester un paiement", "Voir la décision et ses raisons", "tester", "ciel"),
                ("clapperboard-play", "Rejouer un scénario", "Nuit, montant, distance…", "scenarios", "beurre"),
                ("cloud-upload-alt", "Importer un fichier", "Mesurer précision et rappel", "importer", "menthe")],
    "analyste": [("bell-ring", "Traiter les alertes", "Confirmer, écarter, bloquer", "alertes", "rose"),
                 ("users", "Chercher un client", "Fiche masquée, avec motif", "clients", "lavande"),
                 ("chart-network", "Explorer le réseau", "Commerçants partagés", "reseau", "ciel")],
    "superviseur": [("bell-ring", "Traiter les alertes", "Confirmer, écarter, bloquer", "alertes", "rose"),
                    ("settings-sliders", "Régler les seuils", "Simuler avant d'appliquer", "reglages", "peche"),
                    ("document-signed", "Journal d'audit", "Qui a consulté quoi", "audit", "lavande")],
    "secours": [("flask", "Tester un paiement", "Voir la décision et ses raisons", "tester", "ciel"),
                ("clapperboard-play", "Rejouer un scénario", "Nuit, montant, distance…", "scenarios", "beurre"),
                ("users", "Chercher un client", "Fiche masquée selon le rôle", "clients", "lavande")],
}

st.html('<div class="fg-titre-carte" style="margin-top:.5rem">' + design.icone("magic-wand") + "Par où commencer</div>")
colonnes = st.columns(3)
# Version de secours (M4-16) : les mêmes raccourcis pour tous, vers les pages disponibles
raccourcis = RACCOURCIS["secours"] if session.config().secours else RACCOURCIS.get(s.role, [])
for col, (icone, titre, texte, page, teinte) in zip(colonnes, raccourcis, strict=False):
    with col, st.container(key=f"carte_raccourci_{page}"):
        fond, encre = design.TEINTES[teinte]
        st.html(f'<div class="fg-kpi-icone" style="background:{fond};color:{encre};margin-bottom:.8rem">'
                f'{design.icone(icone)}</div><div style="font-weight:700">{html.escape(titre)}</div>'
                f'<div class="fg-doux">{html.escape(texte)}</div>')
        if st.button("Ouvrir", key=f"ouvrir_{page}"):
            st.switch_page(f"vues/{page}.py")
