"""Réseau : qui a payé où, autour d'un client (GET /graph/{id}). Utile pour repérer un commerçant compromis."""

import streamlit as st

from app import session
from app.client import ApiError

session.exiger("testeur")
api = session.api()
st.title("🕸️ Réseau")
st.caption("Clients (ronds) et commerçants (carrés) reliés par leurs paiements. Les noms sont masqués selon votre rôle.")

c1, c2 = st.columns([2, 1])
client_id = c1.text_input("Numéro client", placeholder="Ex. : 102")
profondeur = c2.radio("Profondeur", [1, 2], horizontal=True,
                      help="2 = ajoute les autres clients qui ont payé chez les mêmes commerçants.")
if not client_id.strip().isdigit():
    st.stop()

try:
    g = api.reseau(client_id.strip(), "client", profondeur)
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

COULEURS = {"eleve": "#e03131", "moyen": "#f08c00", "faible": "#2f9e44", None: "#868e96"}


def _texte(x: str) -> str:
    return x.replace("\\", "\\\\").replace('"', '\\"')


dot = ['graph G {', 'layout=neato; overlap=false; splines=true;', 'node [fontname="Helvetica", fontsize=10];']
for n in g["noeuds"]:
    forme = "ellipse" if n["type"] == "client" else "box"
    couleur = COULEURS.get(n.get("risque"), "#868e96")
    gras = ', penwidth=3' if n["id"] == f"client:{client_id.strip()}" else ""
    dot.append(f'"{_texte(n["id"])}" [label="{_texte(n["label"])}", shape={forme}, color="{couleur}"{gras}];')
for lien in g["liens"]:
    dot.append(f'"{_texte(lien["source"])}" -- "{_texte(lien["cible"])}" '
               f'[label="{lien["nb"]}", penwidth={min(1 + lien["nb"] / 3, 5):.1f}];')
dot.append("}")

st.graphviz_chart("\n".join(dot), use_container_width=True)
nb_clients = sum(1 for n in g["noeuds"] if n["type"] == "client")
st.caption(f"{nb_clients} client(s), {len(g['noeuds']) - nb_clients} commerçant(s). "
           "Couleur = niveau de risque ; le chiffre sur un lien = nombre de paiements.")
