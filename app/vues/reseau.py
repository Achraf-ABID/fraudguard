"""Réseau : qui a payé où, autour d'un client (GET /graph/{id}). Utile pour repérer un commerçant compromis."""

import streamlit as st

from app import design, session
from app.client import ApiError

session.exiger("testeur")
api = session.api()
design.entete("chart-network", "Réseau", "Clients et commerçants reliés par leurs paiements. "
              "Les noms sont masqués selon votre rôle.", "ciel")

with st.container(key="carte_reseau_filtres"):
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    client_id = c1.text_input("Numéro client", placeholder="Ex. : 102")
    profondeur = c2.segmented_control("Profondeur", [1, 2], default=1, format_func=lambda p: "Direct" if p == 1 else "Élargi",
                                      help="Direct : ses commerçants. Élargi : + les autres clients de ces commerçants.")
if not client_id.strip().isdigit():
    design.vide("chart-network", "Entrez un numéro de client pour dessiner son réseau.")
    st.stop()

try:
    g = api.reseau(client_id.strip(), "client", profondeur or 1)
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()

# Pastels : remplissage / contour selon le risque
COULEURS = {"eleve": ("#FCE0E7", "#C23D64"), "moyen": ("#FFE6D5", "#C2652A"),
            "faible": ("#DDF5EA", "#2B8A63"), None: ("#ECE7FD", "#6A5AD1")}


def _texte(x: str) -> str:
    return x.replace("\\", "\\\\").replace('"', '\\"')


dot = ['graph G {', 'layout=neato; overlap=false; splines=true; bgcolor="transparent";',
       'node [fontname="Helvetica", fontsize=10, style="filled", penwidth=1.5, fontcolor="#2B2840"];',
       'edge [color="#C9C1EE", fontcolor="#78748F", fontsize=9];']
for n in g["noeuds"]:
    fond, trait = COULEURS.get(n.get("risque"), COULEURS[None])
    forme = "ellipse" if n["type"] == "client" else "box"
    style = ', style="filled,rounded"' if forme == "box" else ""
    gras = ", penwidth=3" if n["id"] == f"client:{client_id.strip()}" else ""
    dot.append(f'"{_texte(n["id"])}" [label="{_texte(n["label"])}", shape={forme}{style}, '
               f'fillcolor="{fond}", color="{trait}"{gras}];')
for lien in g["liens"]:
    dot.append(f'"{_texte(lien["source"])}" -- "{_texte(lien["cible"])}" '
               f'[label="{lien["nb"]}", penwidth={min(1 + lien["nb"] / 3, 5):.1f}];')
dot.append("}")

nb_clients = sum(1 for n in g["noeuds"] if n["type"] == "client")
with st.container(key="carte_graphe"):
    st.graphviz_chart("\n".join(dot), use_container_width=True)
    st.html('<div class="fg-ligne">'
            + design.pastille(f"{nb_clients} client(s)", "lavande", "users")
            + design.pastille(f"{len(g['noeuds']) - nb_clients} commerçant(s)", "ciel", "shop")
            + design.pastille("risque faible", "menthe") + design.pastille("moyen", "peche")
            + design.pastille("élevé", "rose")
            + '<span class="fg-doux">· le chiffre sur un lien = nombre de paiements</span></div>')
