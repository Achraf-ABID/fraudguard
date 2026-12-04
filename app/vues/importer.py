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
if r.get("model_version"):
    st.caption(f"Décisions prises par le modèle {r['model_version']}.")
for avertissement in r.get("avertissements") or []:
    if avertissement not in rapport.avertissements:  # déjà affichés après la vérification locale
        st.warning(avertissement, icon=":material/info:")

m = r.get("metriques")
if not m:
    st.caption("Pas de colonne is_fraud : pas de métriques de qualité.")
    st.stop()

design.grille(
    design.kpi("bullseye-arrow", "Précision", ui.pourcentage(m["precision"], 0), "des alertes sont de vraies fraudes", "lavande"),
    design.kpi("radar", "Rappel", ui.pourcentage(m["rappel"], 0), "des fraudes sont détectées", "lavande"),
    design.kpi("piggy-bank", "Montant intercepté", ui.montant(m["montant_intercepte"]),
               "fraudes arrêtées (3DS ou refus)", "beurre"),
)
# Indicateurs complémentaires de M5 (ml/metrics.py), affichés s'ils sont fournis
complementaires = [
    ("part_montant_intercepte", "chart-pie", "Part du montant fraudé arrêtée", ui.pourcentage, "menthe"),
    ("taux_alertes", "bell-ring", "Taux d'alertes", lambda v: ui.pourcentage(v, 2), "peche"),
    ("taux_faux_positifs", "exclamation", "Taux de faux positifs", lambda v: ui.pourcentage(v, 2), "rose"),
    ("cout_trois_zones", "coins", "Coût estimé", ui.montant, "ciel"),
]
aides = {"cout_trois_zones": "fraudes laissées passer + clients dérangés + temps d'analyse (M5-05)"}
if m.get("cout_trois_zones") is None:  # ancienne réponse de l'API : coût sans distinguer 3DS et refus
    complementaires[-1] = ("cout_total", "coins", "Coût total estimé", ui.montant, "ciel")
    aides = {"cout_total": "fraudes manquées + faux positifs + temps d'analyse"}
cartes = [design.kpi(icone, libelle, formater(m[cle]), aides.get(cle, ""), teinte)
          for cle, icone, libelle, formater, teinte in complementaires if m.get(cle) is not None]
if cartes:
    design.grille(*cartes)
par_decision = m.get("par_decision")
if par_decision:
    # Où sont passées les fraudes : le 3-D Secure en arrête la plupart, le refus toutes (M5-07)
    libelles = {"accepter": "Accepté", "3ds": "3-D Secure", "refuser": "Refusé"}
    with st.container(key="carte_par_decision"):
        design.titre_carte("route", "Fraudes et paiements normaux par décision")
        st.table(pd.DataFrame(
            {"Fraudes": [v["fraudes"] for v in par_decision.values()],
             "Montant fraudé": [ui.montant(v["montant_fraude"]) for v in par_decision.values()],
             "Paiements normaux": [v["legitimes"] for v in par_decision.values()]},
            index=[libelles.get(k, k) for k in par_decision],
        ))
        st.caption("Une alerte = 3-D Secure ou refus. Les fraudes acceptées sont le montant perdu.")
mc = m["matrice_confusion"]
with st.container(key="carte_matrice"):
    design.titre_carte("chart-pie", "Matrice de confusion")
    st.table(pd.DataFrame(
        {"Alerte levée": [mc["vp"], mc["fp"]], "Pas d'alerte": [mc["fn"], mc["vn"]]},
        index=["Vraie fraude", "Paiement normal"],
    ))
