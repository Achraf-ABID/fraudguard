"""À propos (M4-15) : le projet, l'équipe, l'architecture et les crédits. Ouvert à tous."""

import streamlit as st

from app import design

design.entete("info", "À propos de FraudGuard",
              "Détection de fraude carte en temps réel · prototype universitaire, M2 IMSD", "lavande")

design.grille(
    design.kpi("bolt", "Décision", "< 200 ms", "objectif au p95, avec trois raisons lisibles", "menthe"),
    design.kpi("bullseye-arrow", "Fraudes retrouvées", "99,5 %", "contre 67 % pour les règles, à alertes égales",
               "lavande"),
    design.kpi("coins", "Coût total", "−62 %", "seuils choisis par le coût plutôt qu'à 0,5", "peche"),
    design.kpi("shield-check", "Données", "Fictives", "jeu Sparkov, aucune personne réelle", "ciel"),
)

EQUIPE = [
    ("M1", "Elyes", "Ingestion : simulateur Kafka, base clients chiffrée, Debezium, test de charge", "ciel"),
    ("M2", "Achraf", "API de décision, sécurité Keycloak, masquage, audit, déploiement et supervision", "lavande"),
    ("M3", "Manel", "Data Lake Bronze, Silver, Gold, DAG Airflow, entrepôt, graphe Neo4j", "menthe"),
    ("M4", "Marwa", "Site web, alertes MongoDB, tableaux de bord Superset, dossier RGPD", "rose"),
    ("M5", "Karim", "Modèle LightGBM, explications SHAP, seuils par le coût, scénarios, dérive", "peche"),
]

gauche, droite = st.columns([3, 2], gap="medium")
with gauche, st.container(key="carte_equipe"):
    design.titre_carte("users", "L'équipe")
    st.html("".join(
        f'<div class="fg-ligne" style="margin:.35rem 0">{design.pastille(code, teinte)}'
        f"<span><b>{nom}</b> · {role}</span></div>"
        for code, nom, role, teinte in EQUIPE
    ))
with droite, st.container(key="carte_chaine"):
    design.titre_carte("chart-network", "Le chemin d'un paiement")
    st.html(design.infos([
        ("credit-card", "Paiement", "Kafka, schéma Avro"),
        ("bolt", "Décision", "API FastAPI, features Redis, LightGBM"),
        ("bell-ring", "Alerte", "MongoDB, page Alertes"),
        ("database", "Historique", "Data Lake, puis entrepôt"),
        ("chart-histogram", "Pilotage", "Superset et Grafana"),
    ]))

with st.container(key="carte_liens"):
    design.titre_carte("book-open-reader", "Pour aller plus loin")
    st.markdown(
        "- Code source et documentation : "
        "[github.com/Achraf-ABID/fraudguard](https://github.com/Achraf-ABID/fraudguard)\n"
        "- Hypothèses et résultats : `docs/hypotheses.md`, `ml/resultats/`\n"
        "- Protection des données : `docs/rgpd/` (registre des traitements, analyse d'impact)\n"
        "- Tester le site pas à pas : page **Guide de test** dans le menu Aide"
    )
    st.html('<p class="fg-doux">Données : jeu Sparkov (Kaggle), entièrement simulé. Icônes : Uicons by Flaticon. '
            "FraudGuard est un prototype : il n'est pas destiné à traiter de vrais paiements.</p>")
