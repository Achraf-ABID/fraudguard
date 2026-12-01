"""Importer un fichier Sparkov : vérification locale (M1-06), puis décisions et métriques (POST /upload)."""

import pandas as pd
import streamlit as st

from app import design, session, ui
from app.client import ApiError
from ingestion.validation import valider_csv

session.exiger("testeur")
api = session.api()
design.entete("cloud-upload-alt", "Importer un fichier", "Un CSV au format Sparkov, 100 000 lignes et 20 Mo maximum. "
              "Les colonnes d'identité sont ignorées et jamais stockées.", "menthe")

with st.container(key="carte_depot"):
    fichier = st.file_uploader("Fichier CSV", type=["csv"], label_visibility="collapsed")
    st.html('<div class="fg-ligne">' + design.pastille("Vérifié avant envoi", "lavande", "shield-check")
            + design.pastille("Avec is_fraud : précision et rappel", "menthe", "bullseye-arrow") + "</div>")
if fichier is None:
    st.stop()

contenu = fichier.getvalue()
if len(contenu) > 20 * 1024 * 1024:
    st.error("Fichier trop gros : 20 Mo maximum.", icon=":material/error:")
    st.stop()

rapport = valider_csv(contenu)
if not rapport.valide:
    st.error(rapport.resume(), icon=":material/error:")
    with st.expander(f"Voir les {len(rapport.erreurs)} erreur(s)"):
        for erreur in rapport.erreurs:
            st.markdown(f"- {erreur}")
    st.stop()

st.success(rapport.resume(), icon=":material/check_circle:")
for avertissement in rapport.avertissements:
    st.warning(avertissement, icon=":material/info:")

if not st.button("Analyser le fichier", type="primary", icon=":material/play_arrow:"):
    st.stop()

with st.spinner("Analyse en cours…"):
    try:
        r = api.importer(fichier.name, contenu)
    except ApiError as e:
        session.afficher_erreur(e)
        st.stop()

d = r["decisions"]
design.grille(
    design.kpi("receipt", "Paiements", str(r["lignes"]), f"{r['rejetees']} ligne(s) rejetée(s)", "ciel"),
    design.kpi("check-circle", "Acceptés", str(d["accepter"]), teinte="menthe"),
    design.kpi("fingerprint", "3D Secure", str(d["3ds"]), teinte="peche"),
    design.kpi("ban", "Refusés", str(d["refuser"]), teinte="rose"),
)

m = r.get("metriques")
if not m:
    st.caption("Pas de colonne is_fraud : pas de métriques de qualité.")
    st.stop()

design.grille(
    design.kpi("bullseye-arrow", "Précision", ui.pourcentage(m["precision"], 0), "des alertes sont de vraies fraudes", "lavande"),
    design.kpi("radar", "Rappel", ui.pourcentage(m["rappel"], 0), "des fraudes sont détectées", "lavande"),
    design.kpi("piggy-bank", "Montant intercepté", ui.montant(m["montant_intercepte"]), "fraudes refusées", "beurre"),
)
mc = m["matrice_confusion"]
with st.container(key="carte_matrice"):
    design.titre_carte("chart-pie", "Matrice de confusion")
    st.table(pd.DataFrame(
        {"Alerte levée": [mc["vp"], mc["fp"]], "Pas d'alerte": [mc["fn"], mc["vn"]]},
        index=["Vraie fraude", "Paiement normal"],
    ))
