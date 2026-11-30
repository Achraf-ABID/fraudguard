"""Importer un fichier Sparkov : vérification locale (M1-06), puis décisions et métriques (POST /upload)."""

import pandas as pd
import streamlit as st

from app import session, ui
from app.client import ApiError
from ingestion.validation import valider_csv

session.exiger("testeur")
api = session.api()
st.title("📥 Importer un fichier")
st.markdown("Déposez un CSV au format **Sparkov** (100 000 lignes et 20 Mo maximum). "
            "Les colonnes d'identité (nom, adresse…) sont ignorées et jamais stockées. "
            "Si la colonne `is_fraud` est présente, vous verrez la précision et le rappel du modèle.")

fichier = st.file_uploader("Fichier CSV", type=["csv"])
if fichier is None:
    st.stop()

contenu = fichier.getvalue()
if len(contenu) > 20 * 1024 * 1024:
    st.error("Fichier trop gros : 20 Mo maximum.")
    st.stop()

rapport = valider_csv(contenu)
if not rapport.valide:
    st.error(rapport.resume())
    with st.expander(f"Voir les {len(rapport.erreurs)} erreur(s)"):
        for erreur in rapport.erreurs:
            st.markdown(f"- {erreur}")
    st.stop()

st.success(rapport.resume())
for avertissement in rapport.avertissements:
    st.warning(avertissement)

if not st.button("Analyser le fichier", type="primary"):
    st.stop()

with st.spinner("Analyse en cours…"):
    try:
        r = api.importer(fichier.name, contenu)
    except ApiError as e:
        session.afficher_erreur(e)
        st.stop()

st.subheader("Décisions")
d = r["decisions"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Paiements", r["lignes"], help=f"{r['rejetees']} ligne(s) rejetée(s)")
c2.metric(ui.DECISIONS["accepter"], d["accepter"])
c3.metric(ui.DECISIONS["3ds"], d["3ds"])
c4.metric(ui.DECISIONS["refuser"], d["refuser"])

m = r.get("metriques")
if not m:
    st.caption("Pas de colonne is_fraud : pas de métriques de qualité.")
    st.stop()

st.subheader("Qualité du modèle sur ce fichier")
c1, c2, c3 = st.columns(3)
c1.metric("Précision", ui.pourcentage(m["precision"], 0), help="Parmi les alertes, part de vraies fraudes.")
c2.metric("Rappel", ui.pourcentage(m["rappel"], 0), help="Parmi les fraudes, part détectée.")
c3.metric("Montant intercepté", ui.montant(m["montant_intercepte"]))
mc = m["matrice_confusion"]
st.markdown("**Matrice de confusion**")
st.table(pd.DataFrame(
    {"Alerte levée": [mc["vp"], mc["fp"]], "Pas d'alerte": [mc["fn"], mc["vn"]]},
    index=["Vraie fraude", "Paiement normal"],
))
