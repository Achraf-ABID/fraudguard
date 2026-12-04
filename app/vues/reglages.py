"""Réglages des seuils (GET/PUT /config/thresholds) : on simule d'abord, on applique ensuite."""

import html

import streamlit as st

from app import design, session, ui
from app.client import ApiError

session.exiger("superviseur")
api = session.api()
design.entete("settings-sliders", "Réglages des seuils", "Sous le seuil 3DS on accepte, entre les deux le client "
              "confirme, au-dessus du seuil de refus on refuse.", "peche")

try:
    actuels = api.seuils()
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

design.grille(
    design.kpi("fingerprint", "Seuil 3D Secure", f"{actuels['seuil_3ds']:.3f}", teinte="peche"),
    design.kpi("ban", "Seuil de refus", f"{actuels['seuil_refus']:.3f}", teinte="rose"),
    design.kpi("time-past", "Dernier réglage", ui.date_iso(actuels["maj_le"]).split(" ")[0],
               f"à {ui.date_iso(actuels['maj_le']).split(' ')[1]} par {actuels['maj_par']}", "lavande"),
)

with st.container(key="carte_seuils"):
    design.titre_carte("settings-sliders", "Nouveaux seuils")
    # Au millième : les seuils choisis par le coût (M5-05) peuvent être très bas, par exemple 0,004
    g, d = st.columns(2)
    seuil_3ds = g.number_input("Seuil 3D Secure", min_value=0.001, max_value=1.0, step=0.001, format="%.3f",
                               value=float(actuels["seuil_3ds"]))
    seuil_refus = d.number_input("Seuil de refus", min_value=0.001, max_value=1.0, step=0.001, format="%.3f",
                                 value=float(actuels["seuil_refus"]))
    st.caption(f"Modèle {actuels['model_version']}")
    valides = 0 < seuil_3ds < seuil_refus <= 1
    if not valides:
        st.warning("Il faut 0 < seuil 3DS < seuil de refus ≤ 1.", icon=":material/info:")
    elif st.button("Simuler sur les dernières 24 h", icon=":material/science:"):
        try:
            st.session_state["simulation"] = (seuil_3ds, seuil_refus,
                                              api.regler_seuils(seuil_3ds, seuil_refus, simuler=True))
        except ApiError as e:
            session.afficher_erreur(e)

simulation = st.session_state.get("simulation")
if not (valides and simulation and simulation[:2] == (seuil_3ds, seuil_refus)):
    st.caption("Simulez avant d'appliquer : le bouton « Appliquer » apparaît après la simulation.")
    st.stop()

sim = simulation[2]


def ecart(avant: float, apres: float, mieux_si_baisse: bool = True) -> str:
    if apres == avant:
        return design.pastille("=", "gris")
    meilleur = (apres < avant) == mieux_si_baisse
    return design.pastille(f"{apres - avant:+g}", "menthe" if meilleur else "rose")


lignes = [
    ("ban", "Refus", sim["avant"]["refus"], sim["apres"]["refus"], False),
    ("fingerprint", "3D Secure", sim["avant"]["3ds"], sim["apres"]["3ds"], True),
    # nombre attendu (M5-09) : la vérité des dernières 24 h n'est connue que pour les alertes traitées
    ("exclamation", "Fraudes manquées (attendues)", sim["avant"]["fraudes_manquees"],
     sim["apres"]["fraudes_manquees"], True),
]
with st.container(key="carte_simulation"):
    design.titre_carte("chart-histogram", "Effet estimé sur les dernières 24 h")
    corps = "".join(
        f"<tr><td>{design.icone(i)} {html.escape(lib)}</td><td>{av:g}</td><td>{ap:g}</td><td>{ecart(av, ap, baisse)}</td></tr>"
        for i, lib, av, ap, baisse in lignes
    )
    ca, cp = sim["cout_estime"]["avant"], sim["cout_estime"]["apres"]
    corps += (f"<tr><td>{design.icone('coins')} Coût estimé</td><td>{ui.montant(ca)}</td><td>{ui.montant(cp)}</td>"
              f"<td>{ecart(ca, cp)}</td></tr>")
    st.html('<table style="width:100%;border-collapse:collapse;font-size:.92rem">'
            '<thead><tr style="color:#78748F;text-align:left"><th>Indicateur</th><th>Avant</th><th>Après</th><th>Écart</th></tr></thead>'
            f"<tbody>{corps}</tbody></table>"
            "<style>.st-key-carte_simulation td,.st-key-carte_simulation th{padding:.55rem .4rem;"
            "border-bottom:1px solid #ECE8F6}</style>")
    if "verite_connue" in sim:
        st.caption(f"Sur {sim['transactions']} paiements : vérité connue pour {sim['verite_connue']} (alertes "
                   f"traitées), probabilité de fraude tirée du {sim['methode']} pour les autres. Coût attendu : "
                   "fraudes laissées passer, clients dérangés par un 3-D Secure ou un refus, temps d'analyse.")
    if st.button("Appliquer ces seuils", type="primary", icon=":material/check:"):
        try:
            api.regler_seuils(seuil_3ds, seuil_refus)
            st.session_state.pop("simulation", None)
            st.toast("Seuils appliqués. Le changement est tracé dans le journal d'audit.", icon=":material/check_circle:")
            st.rerun()
        except ApiError as e:
            session.afficher_erreur(e)
