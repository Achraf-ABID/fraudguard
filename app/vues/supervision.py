"""Supervision technique (M4-15) : le tableau Grafana de M2-14, intégré au site.

Trois questions pendant la démo : l'API tient-elle 200 ms au p95 ? combien de paiements décidons-nous ?
le consommateur suit-il le flux Kafka ? Aucune donnée client : ouvert à tous les rôles, admin compris.
Grafana est en lecture sans compte et autorise l'intégration (GF_SECURITY_ALLOW_EMBEDDING).
"""

import streamlit as st
import streamlit.components.v1 as components

from app import design, session

cfg = session.config()
design.entete("dashboard-monitor", "Supervision technique",
              "Latence, débit et retard Kafka de la plateforme, en direct depuis Grafana. Aucune donnée client.",
              "ciel")

QUESTIONS = [
    ("bolt", "L'API tient-elle l'objectif ?", "p95 < 200 ms", "latence de /score, ligne rouge à 200 ms", "menthe"),
    ("chart-line-up", "Combien de paiements ?", "Débit", "décisions par seconde, par source et par type",
     "lavande"),
    ("time-past", "Le flux Kafka est-il suivi ?", "Retard", "messages en attente du consommateur", "peche"),
]
design.grille(*(design.kpi(*question) for question in QUESTIONS))

if cfg.demo or not cfg.grafana_url:
    with st.container(key="carte_grafana_absent"):
        design.titre_carte("dashboard-monitor", "Tableau Grafana")
        if cfg.demo:
            st.html('<p class="fg-doux">En mode démo, il n\'y a ni API réelle ni Prometheus : le tableau Grafana '
                    "s'affiche ici avec la vraie plateforme (en local avec docker compose, ou en ligne sur "
                    "grafana.&lt;domaine&gt;).</p>")
        else:
            st.info("Adresse de Grafana non configurée (GRAFANA_URL dans .env).", icon=":material/info:")
        st.code("docker compose -f deploy/compose/docker-compose.yml --profile supervision up -d prometheus grafana",
                language="bash")
        st.html('<p class="fg-doux">Pour voir les courbes bouger : test de charge de M1-08, '
                "<code>locust -f tests/load/locustfile.py</code>. Détails : deploy/grafana/README.md.</p>")
    st.stop()

st.link_button("Ouvrir dans Grafana", cfg.tableau_grafana(), icon=":material/open_in_new:")
components.iframe(cfg.tableau_grafana(integre=True), height=900, scrolling=True)
st.html('<p class="fg-doux">Rafraîchi toutes les 10 secondes. Si le cadre reste vide, ouvrez Grafana dans un '
        "nouvel onglet : le navigateur bloque peut-être l'intégration.</p>")
