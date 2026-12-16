"""Identité visuelle du site : palette pastel, typographie, icônes Flaticon Uicons et composants HTML.

Icônes : « Uicons by Flaticon » (https://www.flaticon.com/uicons), chargées depuis le CDN jsDelivr
(paquet @flaticon/flaticon-uicons). La licence demande un lien d'attribution visible : il est
dans le pied de page (`pied_de_page()`).

Toutes les fonctions qui renvoient du HTML échappent le texte reçu de l'API.
"""

from __future__ import annotations

from html import escape

import streamlit as st

UICONS = "https://cdn.jsdelivr.net/npm/@flaticon/flaticon-uicons@3.3.1/css"
POLICE = "https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap"

# Teintes pastel : (fond, texte/icône)
TEINTES = {
    "lavande": ("#ECE7FD", "#6A5AD1"),
    "menthe": ("#DDF5EA", "#2B8A63"),
    "peche": ("#FFE6D5", "#C2652A"),
    "rose": ("#FCE0E7", "#C23D64"),
    "ciel": ("#DFEDFC", "#3770B3"),
    "beurre": ("#FFF4CC", "#977414"),
    "gris": ("#EFEDF4", "#6E6A85"),
}

TEINTE_DECISION = {"accepter": "menthe", "3ds": "peche", "refuser": "rose"}
TEINTE_STATUT = {"ouverte": "lavande", "confirmee": "rose", "fausse_alerte": "menthe"}
TEINTE_RISQUE = {"faible": "menthe", "moyen": "peche", "eleve": "rose"}

# Codes des glyphes Uicons « regular rounded » utilisés dans le menu (pseudo-éléments CSS)
GLYPHES = {
    "house-chimney": "\\f7d5", "chart-histogram": "\\f3a2", "bell-ring": "\\f235", "users": "\\fea6", "chart-network": "\\f3a9",
    "flask": "\\f69b", "clapperboard-play": "\\f430", "cloud-upload-alt": "\\f477",
    "settings-sliders": "\\fbd1", "document-signed": "\\f579", "user-lock": "\\fe89", "sign-out-alt": "\\fc0c",
    "dashboard-monitor": "\\f521", "clipboard-list-check": "\\f43a", "info": "\\f80b",
}

CSS = """
@import url('__POLICE__');
@import url('__UICONS__/regular/rounded.css');
@import url('__UICONS__/solid/rounded.css');

:root {
  --fg-fond: #F7F5FC;
  --fg-surface: #FFFFFF;
  --fg-encre: #2B2840;
  --fg-doux: #78748F;
  --fg-trait: #ECE8F6;
  --fg-accent: #7C6CD9;
  --fg-accent-doux: #ECE7FD;
  --fg-ombre: 0 1px 2px rgba(43, 40, 64, .04), 0 8px 24px rgba(124, 108, 217, .08);
  --fg-rayon: 18px;
}

html, body, [class*="st-"], .stMarkdown, button, input, textarea, select {
  font-family: 'Plus Jakarta Sans', system-ui, sans-serif !important;
}
/* Les icônes gardent leur police (Flaticon et les icônes internes de Streamlit) */
[data-testid="stIconMaterial"], .material-symbols-rounded, span[translate="no"] {
  font-family: 'Material Symbols Rounded' !important;
}
i.fi, i.fi:before { font-family: inherit; }
i[class^="fi-rr-"]:before, i[class*=" fi-rr-"]:before { font-family: uicons-regular-rounded !important; }
i[class^="fi-sr-"]:before, i[class*=" fi-sr-"]:before { font-family: uicons-solid-rounded !important; }
i.fi { display: inline-flex; line-height: 1; }

.stApp { background: var(--fg-fond); color: var(--fg-encre); }
header[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1180px; }
h1, h2, h3, h4 { color: var(--fg-encre); letter-spacing: -0.02em; }
[data-testid="stCaptionContainer"], .stCaption { color: var(--fg-doux) !important; }

/* ---------- Barre latérale ---------- */
section[data-testid="stSidebar"] {
  background: linear-gradient(180deg, #F1ECFE 0%, #F8F5FF 55%, #FDF3F6 100%);
  border-right: 1px solid var(--fg-trait);
}
section[data-testid="stSidebar"] .block-container, section[data-testid="stSidebar"] > div { padding-top: 1rem; }
.fg-marque { display: flex; align-items: center; gap: .75rem; padding: .25rem .25rem 1.25rem; }
.fg-marque-logo {
  width: 42px; height: 42px; border-radius: 14px; display: grid; place-items: center; font-size: 20px;
  color: #fff; background: linear-gradient(135deg, #9C8CF0 0%, #F2A7C3 100%);
  box-shadow: 0 6px 16px rgba(156, 140, 240, .35);
}
.fg-marque-nom { font-weight: 800; font-size: 1.15rem; line-height: 1.1; }
.fg-marque-sous { font-size: .75rem; color: var(--fg-doux); }
.fg-section-menu {
  font-size: .68rem; font-weight: 700; letter-spacing: .09em; text-transform: uppercase;
  color: #A39FB8; margin: 1rem .5rem .35rem;
}
[class*="st-key-nav_"] button {
  justify-content: flex-start; gap: .7rem; border: 0; background: transparent; color: #4A4663;
  padding: .55rem .8rem; border-radius: 12px; font-weight: 600; min-height: 0; box-shadow: none;
}
[class*="st-key-nav_"] button:hover { background: rgba(255, 255, 255, .75); color: var(--fg-accent); }
[class*="st-key-nav_"] button p { font-size: .9rem; }
[class*="st-key-nav_"] button:before {
  font-family: uicons-regular-rounded; font-size: 1.05rem; line-height: 1; width: 1.2rem;
  display: inline-flex; justify-content: center; color: inherit;
}
[class*="st-key-nav_"] button > div { justify-content: flex-start; width: 100%; }
section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: .2rem; }
section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] { height: 1rem; min-height: 0; }
.fg-carte-utilisateur {
  display: flex; align-items: center; gap: .7rem; background: rgba(255, 255, 255, .8);
  border: 1px solid var(--fg-trait); border-radius: 16px; padding: .7rem .8rem; margin-top: 1.25rem;
}
.fg-avatar {
  width: 38px; height: 38px; border-radius: 12px; display: grid; place-items: center;
  font-weight: 800; color: var(--fg-accent); background: var(--fg-accent-doux);
}
.fg-carte-utilisateur b { display: block; font-size: .88rem; }
.st-key-deconnexion button {
  border-radius: 12px; border: 1px solid var(--fg-trait); background: #fff; color: #6E6A85; font-weight: 600;
}
.st-key-deconnexion button:hover { color: #C23D64; border-color: #F5C2D0; background: #FFF7F9; }
.st-key-deconnexion button:before { font-family: uicons-regular-rounded; content: "\\fc0c"; margin-right: .5rem; }
.fg-credit { font-size: .7rem; color: #A39FB8; margin-top: 1rem; }

/* ---------- Bandeau « données fictives » (M4-02), en haut de chaque page ---------- */
.fg-bandeau {
  display: flex; align-items: center; gap: .65rem; padding: .6rem 1rem; margin: .4rem 0 1.4rem;
  border-radius: 14px; background: #FFF4CC; color: #7A5E0E; border: 1px solid #F6E3A1;
  font-size: .85rem; line-height: 1.35;
}
.fg-bandeau i { font-size: 1rem; flex: none; }
.fg-bandeau b { font-weight: 700; }
.fg-credit a { color: #A39FB8; }

/* ---------- En-tête de page ---------- */
.fg-entete { display: flex; align-items: center; gap: 1rem; margin-bottom: 1.5rem; }
.fg-entete-icone {
  width: 56px; height: 56px; border-radius: 18px; display: grid; place-items: center; font-size: 24px; flex: none;
}
.fg-entete h1 { font-size: 1.85rem; font-weight: 800; margin: 0; padding: 0; }
.fg-entete p { margin: .15rem 0 0; color: var(--fg-doux); font-size: .95rem; }

/* ---------- Cartes ---------- */
.fg-grille { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 1rem; margin-bottom: 1.25rem; }
.fg-kpi {
  background: var(--fg-surface); border: 1px solid var(--fg-trait); border-radius: var(--fg-rayon);
  padding: 1.1rem 1.2rem; box-shadow: var(--fg-ombre); display: flex; flex-direction: column; gap: .7rem;
}
.fg-kpi-haut { display: flex; align-items: center; justify-content: space-between; }
.fg-kpi-libelle { font-size: .82rem; color: var(--fg-doux); font-weight: 600; }
.fg-kpi-icone { width: 36px; height: 36px; border-radius: 12px; display: grid; place-items: center; font-size: 16px; }
.fg-kpi-valeur { font-size: 1.85rem; font-weight: 800; letter-spacing: -0.03em; line-height: 1; }
.fg-kpi-aide { font-size: .76rem; color: var(--fg-doux); }

[class*="st-key-carte"] {
  background: var(--fg-surface); border: 1px solid var(--fg-trait); border-radius: var(--fg-rayon);
  padding: 1.25rem 1.35rem; box-shadow: var(--fg-ombre);
}
.fg-titre-carte { display: flex; align-items: center; gap: .55rem; font-weight: 700; font-size: 1rem; margin-bottom: .6rem; }
.fg-titre-carte i { color: var(--fg-accent); }

.fg-pastille {
  display: inline-flex; align-items: center; gap: .35rem; padding: .22rem .65rem; border-radius: 999px;
  font-size: .78rem; font-weight: 700; white-space: nowrap;
}
.fg-ligne { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.fg-montant { font-size: 2.1rem; font-weight: 800; letter-spacing: -0.03em; }
.fg-doux { color: var(--fg-doux); font-size: .88rem; }

.fg-raison { margin: .55rem 0; }
.fg-raison-haut { display: flex; justify-content: space-between; font-size: .88rem; gap: 1rem; }
.fg-raison-barre { height: 8px; background: #F2EFF9; border-radius: 99px; overflow: hidden; margin-top: .3rem; }
.fg-raison-barre span { display: block; height: 100%; border-radius: 99px; background: linear-gradient(90deg, #B9ADF5, #F2A7C3); }

.fg-info { display: grid; grid-template-columns: auto 1fr; gap: .5rem 1rem; font-size: .9rem; margin: 0 !important; padding: 0 !important; }
.fg-info dd { overflow-wrap: anywhere; }
.fg-info dt { color: var(--fg-doux); display: flex; align-items: center; gap: .4rem; }
.fg-info dd { margin: 0; font-weight: 600; }

.fg-vide {
  text-align: center; padding: 2.5rem 1rem; border: 1.5px dashed #DCD5F3; border-radius: var(--fg-rayon);
  color: var(--fg-doux); background: rgba(255, 255, 255, .6);
}
.fg-vide i { font-size: 2rem; color: #B9ADF5; display: block; margin-bottom: .5rem; }

.fg-jauge { height: 12px; border-radius: 99px; background: linear-gradient(90deg, #DDF5EA 0%, #FFE6D5 55%, #FCE0E7 100%); position: relative; margin: .9rem 0 .4rem; }
.fg-jauge span { position: absolute; top: -5px; width: 22px; height: 22px; border-radius: 50%; background: #fff; border: 4px solid var(--fg-accent); transform: translateX(-50%); box-shadow: 0 2px 8px rgba(124,108,217,.35); }
.fg-jauge-legende { display: flex; justify-content: space-between; font-size: .72rem; color: var(--fg-doux); }

/* ---------- Widgets Streamlit ---------- */
.stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {
  border-radius: 12px; font-weight: 700; padding: .5rem 1.1rem;
}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
  background: linear-gradient(135deg, #8E7FE6 0%, #B79BF0 100%); border: 0; box-shadow: 0 6px 16px rgba(124,108,217,.28);
}
.stButton > button[kind="primary"]:hover { filter: brightness(1.05); }
[data-testid="stTextInput"] input, [data-testid="stNumberInput"] input, textarea, [data-baseweb="select"] > div {
  border-radius: 12px !important;
}
[data-testid="stForm"] { border: 0; padding: 0; }
[data-testid="stDataFrame"] { border-radius: 14px; overflow: hidden; border: 1px solid var(--fg-trait); }
[data-testid="stExpander"] details { border-radius: 14px; border-color: var(--fg-trait); background: #fff; }
[data-testid="stAlert"] { border-radius: 14px; }
hr { border-color: var(--fg-trait) !important; }

/* ---------- Connexion ---------- */
.fg-hero {
  border-radius: 28px; padding: 2.6rem 2.4rem; min-height: 520px; position: relative; overflow: hidden;
  background: radial-gradient(circle at 15% 15%, #F9E1EC 0, transparent 45%),
              radial-gradient(circle at 85% 30%, #DCEBFB 0, transparent 45%),
              radial-gradient(circle at 50% 95%, #DDF5EA 0, transparent 50%), #EFEAFE;
}
.fg-hero h1 { font-size: 2.5rem; font-weight: 800; line-height: 1.08; margin: 1.2rem 0 .8rem; }
.fg-hero p { color: #5B5775; font-size: 1.02rem; max-width: 30rem; }
.fg-hero-liste { list-style: none; padding: 0 !important; margin: 1.6rem 0 0; display: grid; gap: .85rem; }
.fg-hero-liste li { margin: 0 !important; display: flex; align-items: center; gap: .8rem; font-weight: 600; color: #3E3A57; }
.fg-hero-liste i { width: 34px; height: 34px; border-radius: 11px; display: grid; place-items: center; background: rgba(255,255,255,.8); color: var(--fg-accent); }
.fg-bulle { position: absolute; border-radius: 50%; opacity: .6; }
.st-key-carte_connexion { margin-top: 3.5rem; }
.fg-bouton-lien {
  display: flex; align-items: center; justify-content: center; gap: .6rem; padding: .8rem 1rem;
  border-radius: 14px; font-weight: 700; color: #fff !important; text-decoration: none !important;
  background: linear-gradient(135deg, #8E7FE6 0%, #B79BF0 100%); box-shadow: 0 8px 20px rgba(124,108,217,.3);
}
.fg-bouton-lien:hover { filter: brightness(1.05); }

@media (max-width: 760px) {
  .fg-hero { min-height: 0; padding: 1.8rem 1.4rem; }
  .fg-hero h1 { font-size: 1.9rem; }
  .st-key-carte_connexion { margin-top: 0; }
}
""".replace("__POLICE__", POLICE).replace("__UICONS__", UICONS)


def appliquer_style(menu_actif: str | None = None, icones_menu: dict[str, str] | None = None) -> None:
    """Injecte le CSS global. `icones_menu` associe une clé de bouton du menu à un nom d'icône."""
    regles = []
    for cle, icone in (icones_menu or {}).items():
        regles.append(f'.st-key-{cle} button:before {{ content: "{GLYPHES[icone]}"; }}')
    if menu_actif:
        regles.append(f".st-key-{menu_actif} button {{ background: #fff; color: var(--fg-accent); "
                      "box-shadow: 0 4px 14px rgba(124,108,217,.12); }")
    st.html(f"<style>{CSS}\n{''.join(regles)}</style>")


# --- Petits composants (renvoient du HTML) ----------------------------------


def icone(nom: str, solide: bool = False) -> str:
    return f'<i class="fi fi-{"sr" if solide else "rr"}-{nom}"></i>'


def pastille(texte: str, teinte: str = "gris", nom_icone: str | None = None) -> str:
    fond, encre = TEINTES.get(teinte, TEINTES["gris"])
    ico = icone(nom_icone) if nom_icone else ""
    return f'<span class="fg-pastille" style="background:{fond};color:{encre}">{ico}{escape(texte)}</span>'


def entete(nom_icone: str, titre: str, sous_titre: str = "", teinte: str = "lavande") -> None:
    fond, encre = TEINTES[teinte]
    st.html(
        f'<div class="fg-entete"><div class="fg-entete-icone" style="background:{fond};color:{encre}">'
        f'{icone(nom_icone)}</div><div><h1>{escape(titre)}</h1>'
        f'{f"<p>{escape(sous_titre)}</p>" if sous_titre else ""}</div></div>'
    )


def kpi(nom_icone: str, libelle: str, valeur: str, aide: str = "", teinte: str = "lavande") -> str:
    fond, encre = TEINTES[teinte]
    return (
        f'<div class="fg-kpi"><div class="fg-kpi-haut"><span class="fg-kpi-libelle">{escape(libelle)}</span>'
        f'<span class="fg-kpi-icone" style="background:{fond};color:{encre}">{icone(nom_icone)}</span></div>'
        f'<div class="fg-kpi-valeur">{escape(valeur)}</div>'
        f'{f"<div class=fg-kpi-aide>{escape(aide)}</div>" if aide else ""}</div>'
    )


def grille(*cartes: str) -> None:
    st.html(f'<div class="fg-grille">{"".join(cartes)}</div>')


def titre_carte(nom_icone: str, titre: str) -> None:
    st.html(f'<div class="fg-titre-carte">{icone(nom_icone)}{escape(titre)}</div>')


def vide(nom_icone: str, texte: str) -> None:
    st.html(f'<div class="fg-vide">{icone(nom_icone)}{escape(texte)}</div>')


def raisons(liste: list[dict]) -> str:
    """Raisons SHAP sous forme de barres : la plus forte remplit la barre."""
    if not liste:
        return ""
    plus_fort = max(abs(r["impact"]) for r in liste) or 1
    lignes = "".join(
        f'<div class="fg-raison"><div class="fg-raison-haut"><span>{escape(r["libelle"])}</span>'
        f'<span class="fg-doux">{r["impact"]:+.2f}</span></div>'
        f'<div class="fg-raison-barre"><span style="width:{max(abs(r["impact"]) / plus_fort * 100, 4):.0f}%"></span></div></div>'
        for r in liste
    )
    return lignes


def jauge(score: float, seuil_3ds: float, seuil_refus: float) -> str:
    pos = min(max(score, 0.0), 1.0) * 100
    return (
        f'<div class="fg-jauge"><span style="left:{pos:.0f}%"></span></div>'
        f'<div class="fg-jauge-legende"><span>0 · accepté</span><span>3DS dès {seuil_3ds:.2f}</span>'
        f'<span>refus dès {seuil_refus:.2f}</span><span>1</span></div>'
    )


def infos(lignes: list[tuple[str, str, str]]) -> str:
    """Liste « icône · libellé : valeur » alignée."""
    contenu = "".join(f"<dt>{icone(i)}{escape(libelle)}</dt><dd>{escape(valeur)}</dd>" for i, libelle, valeur in lignes)
    return f'<dl class="fg-info">{contenu}</dl>'


def bandeau_donnees_fictives(demo: bool, secours: bool = False) -> None:
    """Rappel visible sur chaque page : aucune donnée réelle n'est utilisée dans ce POC."""
    origine = ("générées par le mode démo du site" if demo
               else "issues du jeu Sparkov, aucune personne réelle")
    suite = (" Version de secours en ligne : Tableau de bord, Tester, Clients et Scénarios." if secours
             else "")
    st.html(f'<div class="fg-bandeau" role="note">{icone("info")}<span><b>Données fictives</b> · '
            f"{escape(origine)}. FraudGuard est un prototype universitaire (M2 IMSD).{escape(suite)}</span></div>")


def pied_de_page() -> None:
    st.html('<div class="fg-credit">Icônes : <a href="https://www.flaticon.com/uicons" target="_blank" '
            'rel="noopener">Uicons by Flaticon</a></div>')


def style_cellule(valeur) -> str:
    """Fond pastel d'une cellule de tableau selon son libellé (décision, statut d'alerte, risque)."""
    from app import ui

    teintes = {
        **{ui.DECISIONS[k]: t for k, t in TEINTE_DECISION.items()},
        **{ui.STATUTS_ALERTE[k]: t for k, t in TEINTE_STATUT.items()},
        **{ui.RISQUES[k]: t for k, t in TEINTE_RISQUE.items()},
    }
    if valeur not in teintes:
        return ""
    fond, encre = TEINTES[teintes[valeur]]
    return f"background-color: {fond}; color: {encre}; font-weight: 600"
