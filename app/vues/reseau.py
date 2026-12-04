"""Réseau : qui a payé où, autour d'un client ou d'un commerçant (GET /graph/{id}, M2-12).

Utile pour repérer un commerçant compromis : on part d'un client suspect, ou d'un commerçant.
"""

import streamlit as st

from app import design, session
from app.client import ApiError

session.exiger("testeur")
api = session.api()
design.entete("chart-network", "Réseau", "Clients et commerçants reliés par leurs paiements. "
              "Les noms des clients sont masqués selon votre rôle.", "ciel")

with st.container(key="carte_reseau_filtres"):
    c0, c1, c2 = st.columns([1, 2, 1], vertical_alignment="bottom")
    type_noeud = c0.segmented_control("Partir de", ["client", "marchand"], default="client",
                                      format_func=lambda t: "Un client" if t == "client" else "Un commerçant") or "client"
    if type_noeud == "client":
        saisie = c1.text_input("Numéro client", placeholder="Ex. : 102").strip()
    else:
        saisie = c1.text_input("Nom du commerçant", placeholder="Nom exact, ex. : Kirlin and Sons").strip()
    profondeur = c2.segmented_control(
        "Profondeur", [1, 2], default=1, format_func=lambda p: "Direct" if p == 1 else "Élargi",
        help="Direct : les paiements du point de départ. Élargi : un niveau de plus (les autres clients de ces "
             "commerçants, ou les autres commerçants de ces clients).")
if not saisie or (type_noeud == "client" and not saisie.isdigit()):
    design.vide("chart-network", "Entrez un numéro de client ou un nom de commerçant pour dessiner le réseau.")
    st.stop()

try:
    g = api.reseau(saisie, type_noeud, profondeur or 1)
except ApiError as e:
    session.afficher_erreur(e)
    st.stop()
centre = f"{type_noeud}:{saisie}"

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
    gras = ", penwidth=3" if n["id"] == centre else ""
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
