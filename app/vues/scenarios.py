"""Scénarios (M4-06) : les 5 scénarios de fraude de M5-06 (ml/scenarios.py), rejoués d'un clic sur POST /score.

Chaque scénario envoie d'abord 30 jours de paiements ordinaires (la carte a un passé, comme une vraie carte),
puis les étapes à montrer. Seules les étapes sont affichées, avec la décision attendue par Karim (M5-06).
Les heures sont l'heure locale du porteur, sans conversion (docs/donnees.md § 5).
"""

import html

import streamlit as st

from app import design, session, ui
from app.client import ApiError
from ml.scenarios import SCENARIOS, construire

session.exiger("testeur")
api = session.api()
design.entete("clapperboard-play", "Scénarios", "Cinq situations typiques de Sparkov, rejouées sur une carte de "
              "test : le modèle a d'abord 30 jours d'historique, puis on regarde ses décisions.", "beurre")

lancer = None
noms = list(SCENARIOS)
for ligne in (noms[:3], noms[3:]):
    for col, nom in zip(st.columns(3), ligne, strict=False):
        s = SCENARIOS[nom]
        with col, st.container(key=f"carte_scenario_{nom}"):
            fond, encre = design.TEINTES.get(s["teinte"], design.TEINTES["gris"])
            nb = len(s["etapes"])
            st.html(f'<div class="fg-entete-icone" style="background:{fond};color:{encre};margin-bottom:.9rem">'
                    f'{design.icone(s["icone"])}</div><div style="font-weight:700;font-size:1.02rem">'
                    f'{html.escape(s["titre"])}</div><p class="fg-doux" style="min-height:5.4em">'
                    f'{html.escape(s["texte"])}</p>')
            if st.button(f"Lancer · {nb} paiement{'s' if nb > 1 else ''}", key=f"lancer_{nom}", type="primary",
                         use_container_width=True, icon=":material/play_arrow:"):
                lancer = nom

if lancer is None:
    st.stop()

s = SCENARIOS[lancer]
paiements = construire(lancer)
barre = st.progress(0.0, text="Historique de la carte (30 jours)…")
resultats = []
for i, p in enumerate(paiements, start=1):
    try:
        r = api.score(p["tx"])
    except ApiError as e:
        barre.empty()
        session.afficher_erreur(e)
        st.stop()
    if p["role"] == "etape":
        resultats.append((p, r))
    barre.progress(i / len(paiements), text="Historique de la carte (30 jours)…" if p["role"] == "historique"
                   else f"Étape {len(resultats)} sur {len(s['etapes'])}")
barre.empty()

conformes = sum(1 for p, r in resultats if ui.est_conforme(r["decision"], p["attendu"]))
with st.container(key="carte_resultat_scenario"):
    design.titre_carte(s["icone"], f"Résultat · {s['titre']}")
    st.html('<div class="fg-ligne" style="margin-bottom:.6rem">'
            + design.pastille(f"{conformes} étape(s) sur {len(resultats)} comme attendu",
                              "menthe" if conformes == len(resultats) else "peche", "check-circle")
            + design.pastille(f"{len(paiements) - len(resultats)} paiements d'historique envoyés", "gris", "time-past")
            + "</div>")
    for p, r in resultats:
        tx = p["tx"]
        g, m, d = st.columns([2, 3, 2], vertical_alignment="center")
        g.html(f'<div style="font-weight:700">{html.escape(ui.montant(tx["amount"]))}</div>'
               f'<div class="fg-doux">{html.escape(ui.date_ms(tx["event_time"]))} · '
               f'{html.escape(ui.categorie(tx["category"]))} · {tx["distance_km"]:.0f} km</div>')
        m.html(design.raisons(r["raisons"][:1]))
        teinte = design.TEINTE_DECISION.get(r["decision"], "gris")
        attendu = "alerte attendue" if p["attendu"] == "alerte" else "accepté attendu"
        d.html('<div style="text-align:right">'
               + design.pastille(f'{ui.DECISIONS.get(r["decision"], r["decision"])} · {r["score"]:.3f}', teinte)
               + f'<div class="fg-doux" style="margin-top:.3rem">{"✓" if ui.est_conforme(r["decision"], p["attendu"]) else "✗"} '
               f"{attendu}</div></div>")
    st.caption(f"Carte de test : {paiements[0]['tx']['card_id']} · modèle {resultats[-1][1]['model_version']}")
    if session.config().demo:
        st.caption("Mode démo : les décisions viennent d'une règle simple, pas du modèle de Karim. Les résultats "
                   "attendus sont ceux du vrai modèle (ml/resultats/scenarios.md).")
