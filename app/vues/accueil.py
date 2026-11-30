"""Accueil : les chiffres du jour (GET /stats/today). Ouvert à tous, admin compris (aucune donnée client)."""

import streamlit as st

from app import session, ui
from app.client import ApiError

s = session.session()
st.title("Bonjour 👋")
st.caption(f"Connecté en tant que {ui.ROLES.get(s.role, s.role)} · banque `{s.tenant_id}`")

try:
    stats = session.api().stats_today()
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

st.subheader(f"Aujourd'hui · {stats['date']}")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Paiements analysés", f"{stats['transactions']:,}".replace(",", " "))
c2.metric("Alertes à traiter", stats["alertes_ouvertes"])
c3.metric("Taux de refus", ui.pourcentage(stats["taux_fraude"], 2))
c4.metric("Latence p95", f"{stats['latence_p95_ms']} ms")

st.divider()
if s.role == "admin":
    st.info("Votre rôle **administrateur** donne accès à la supervision technique et aux comptes, "
            "sans aucune donnée client. Les tableaux de bord techniques sont dans Grafana.")
else:
    a_faire = {
        "testeur": "tester le modèle sur un paiement, rejouer des scénarios, importer un fichier Sparkov, "
                   "consulter les alertes et les fiches clients (masquées).",
        "analyste": "traiter les alertes (fraude confirmée ou fausse alerte) et bloquer une carte. "
                    "Pour ouvrir une fiche client, un motif (numéro d'alerte) est demandé.",
        "superviseur": "tout ce que fait un analyste, plus les fiches complètes, le réglage des seuils, "
                       "le journal d'audit et les demandes RGPD.",
    }
    st.markdown(f"**Avec votre rôle, vous pouvez** {a_faire.get(s.role, '')}")
    if stats["alertes_ouvertes"] and s.a_le_role("analyste"):
        st.page_link("vues/alertes.py", label=f"Voir les {stats['alertes_ouvertes']} alertes à traiter", icon="🚨")
