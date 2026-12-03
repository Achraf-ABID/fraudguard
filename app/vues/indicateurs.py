"""Indicateurs (M4-11) : les mêmes indicateurs que le tableau de bord Superset.

- Avec la vraie plateforme, les chiffres sont dans Superset (entrepôt de M3-10) : la page explique
  ce qu'on y trouve et ouvre le tableau de bord. Le site ne lit jamais l'entrepôt lui-même.
- En mode démo (et dans la version de secours), ils sont calculés sur les données fictives,
  avec les mêmes colonnes que l'entrepôt (docs/datalake.md § 3.4 à 3.6).
Agrégats uniquement, aucune donnée client : ouvert à tous les rôles, admin compris.
"""

import html

import pandas as pd
import streamlit as st

from app import design, session, ui
from app.client import ApiError

cfg = session.config()
design.entete("chart-histogram", "Indicateurs", "Activité, décisions et qualité du modèle, jour par jour. "
              "Agrégats seulement : aucune donnée client.", "lavande")

LIEN_SUPERSET = f"{cfg.superset_url}/superset/dashboard/fraudguard-indicateurs/" if cfg.superset_url else ""

if not cfg.demo:
    with st.container(key="carte_superset"):
        design.titre_carte("chart-histogram", "Tableau de bord Superset")
        st.html('<p class="fg-doux">Les indicateurs sont calculés chaque nuit (Gold, puis entrepôt PostgreSQL) et '
                "affichés dans Superset : paiements et décisions par jour, taux de 3DS et de refus, taux de "
                "fraude, fraude par catégorie, latence p95, précision et rappel du modèle, montants bloqués et "
                "manqués, coût total.</p>")
        if LIEN_SUPERSET:
            st.link_button("Ouvrir le tableau de bord", LIEN_SUPERSET, type="primary", icon=":material/open_in_new:")
        else:
            st.info("Adresse de Superset non configurée (SUPERSET_URL dans .env).", icon=":material/info:")
    st.stop()

try:
    donnees = session.api().indicateurs()
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

jours = pd.DataFrame(donnees["jours"])
categories = pd.DataFrame(donnees["categories"])
perf = pd.DataFrame(donnees["performance"])
if jours.empty:
    design.vide("chart-histogram", "Pas encore de paiements à analyser.")
    st.stop()

for tableau in (jours, categories, perf):
    tableau["event_date"] = pd.to_datetime(tableau["event_date"])

fraudes, total = int(jours["fraudes_connues"].sum()), int(jours["transactions"].sum())
design.grille(
    design.kpi("credit-card", "Paiements analysés", f"{total:,}".replace(",", " "),
               f"sur {len(jours)} jour(s)", "ciel"),
    design.kpi("exclamation", "Fraudes connues", str(fraudes), ui.pourcentage(fraudes / total if total else 0, 2)
               + " des paiements", "rose"),
    design.kpi("coins", "Coût total estimé", ui.montant(perf["cout_total"].sum()),
               "fraudes manquées + faux positifs + analyse", "beurre"),
    design.kpi("bolt", "Latence p95", f"{jours['latence_p95_ms'].max():.0f} ms", "objectif < 200 ms", "menthe"),
)

ROSE, PECHE, MENTHE, LAVANDE, CIEL = "#F2A7C3", "#F7C59F", "#9FD8BF", "#B9ADF5", "#9CC7F0"

gauche, droite = st.columns([3, 2], gap="medium")
with gauche, st.container(key="carte_decisions"):
    design.titre_carte("chart-histogram", "Décisions par jour")
    st.bar_chart(jours.set_index("event_date")[["decisions_accepter", "decisions_3ds", "decisions_refuser"]]
                 .rename(columns={"decisions_accepter": "Acceptés", "decisions_3ds": "3D Secure",
                                  "decisions_refuser": "Refusés"}),
                 color=[MENTHE, PECHE, ROSE], height=260)
with droite, st.container(key="carte_taux"):
    design.titre_carte("chart-line-up", "Taux de 3DS et de refus")
    st.line_chart((jours.set_index("event_date")[["taux_3ds", "taux_refus"]] * 100)
                  .rename(columns={"taux_3ds": "3D Secure", "taux_refus": "Refus"}),
                  color=[PECHE, ROSE], height=260, y_label="%")

gauche, droite = st.columns(2, gap="medium")
with gauche, st.container(key="carte_categories"):
    design.titre_carte("shop", "Où se trouve la fraude")
    par_cat = (categories.groupby("category")["fraudes_connues"].sum().sort_values()
               .rename(index=ui.categorie).rename("Fraudes connues"))
    st.bar_chart(par_cat, horizontal=True, color=LAVANDE, height=260)
with droite, st.container(key="carte_modele"):
    design.titre_carte("bullseye-arrow", "Précision et rappel du modèle")
    qualite = perf.set_index("event_date")[["precision", "rappel"]].dropna(how="all") * 100
    if qualite.empty:
        design.vide("bullseye-arrow", "Pas encore d'alerte traitée : précision et rappel inconnus.")
    else:
        st.line_chart(qualite.rename(columns={"precision": "Précision", "rappel": "Rappel"}),
                      color=[LAVANDE, CIEL], height=260, y_label="%")

with st.container(key="carte_montants"):
    design.titre_carte("piggy-bank", "Montants de fraude bloqués et manqués")
    st.bar_chart(perf.set_index("event_date")[["montant_fraude_bloque", "montant_fraude_manque"]]
                 .rename(columns={"montant_fraude_bloque": "Bloqué ($)", "montant_fraude_manque": "Manqué ($)"}),
                 color=[MENTHE, ROSE], height=240)

st.html('<p class="fg-doux">' + html.escape(
    "Démo : une alerte confirmée par un analyste compte comme fraude connue, une fausse alerte comme paiement "
    "honnête. Avec la vraie plateforme, ces indicateurs viennent de l'entrepôt et s'affichent dans Superset.")
    + "</p>")
