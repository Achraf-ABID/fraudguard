"""Session Streamlit : connexion, renouvellement du jeton, inactivité, accès à l'API.

Chaque page commence par `s = session.exiger("testeur")` puis utilise `session.api()`.
"""

from __future__ import annotations

import html
import os
import secrets
import time

import streamlit as st

from app import auth, design
from app.client import ApiClient, ApiError
from app.config import Config, charger
from app.demo import DemoApi
from app.ui import ROLES

DUREE_ATTENTE_CONNEXION_S = 600  # un `state` non utilisé expire après 10 min


def _reglage(nom: str) -> str | None:
    """Variable d'environnement, sinon secret Streamlit (Streamlit Cloud, onglet Secrets)."""
    valeur = os.getenv(nom)
    if valeur is not None:
        return valeur
    try:
        secret = st.secrets.get(nom)
    except FileNotFoundError:  # pas de fichier de secrets en local : c'est normal
        return None
    return None if secret is None else str(secret)


@st.cache_resource
def config() -> Config:
    return charger(_reglage)


@st.cache_resource
def _connexions_en_attente() -> dict[str, tuple[str, float]]:
    """state → (code_verifier, date). Partagé entre onglets : le retour de Keycloak ouvre une nouvelle session."""
    return {}


def _deconnecter(message: str | None = None) -> None:
    s = st.session_state.pop("session", None)
    if s is not None and not config().demo:
        auth.fermer_session_keycloak(config(), s)
    for cle in list(st.session_state):
        del st.session_state[cle]
    if message:
        st.session_state["message_connexion"] = message


def _retour_keycloak() -> None:
    """Termine la connexion quand Keycloak renvoie ?code=…&state=… ."""
    params = st.query_params
    code, state = params.get("code"), params.get("state")
    if not code:
        return
    attente = _connexions_en_attente().pop(state or "", None)
    st.query_params.clear()
    if attente is None:
        st.session_state["message_connexion"] = "Lien de connexion expiré. Recommencez."
        return
    try:
        st.session_state["session"] = auth.echanger_code(config(), code, attente[0])
    except auth.ErreurConnexion as exc:
        st.session_state["message_connexion"] = str(exc)


def session_courante() -> auth.Session | None:
    """La personne connectée, ou None. Gère l'inactivité et le renouvellement du jeton."""
    _retour_keycloak()
    s: auth.Session | None = st.session_state.get("session")
    if s is None:
        return None
    maintenant = time.time()
    cfg = config()
    if s.inactive(maintenant, cfg.inactivite_max_s):
        _deconnecter("Vous avez été déconnecté après 15 minutes sans activité.")
        return None
    if not cfg.demo and s.doit_rafraichir(maintenant):
        try:
            s = auth.rafraichir(cfg, s)
        except auth.ErreurConnexion as exc:
            _deconnecter(str(exc))
            return None
    s.derniere_action = maintenant
    st.session_state["session"] = s
    return s


HERO = """
<div class="fg-hero">
  <div class="fg-bulle" style="width:180px;height:180px;right:-50px;top:-40px;background:#F9D5E3"></div>
  <div class="fg-bulle" style="width:120px;height:120px;left:-40px;bottom:30px;background:#D3E6FB"></div>
  <div class="fg-marque" style="padding:0">
    <div class="fg-marque-logo">__LOGO__</div>
    <div><div class="fg-marque-nom">FraudGuard</div><div class="fg-marque-sous">banque-demo · POC M2 IMSD</div></div>
  </div>
  <h1>Chaque paiement,<br>vérifié en quelques millisecondes.</h1>
  <p>Le modèle note chaque transaction carte. Vous voyez pourquoi, vous décidez, tout est tracé.</p>
  <ul class="fg-hero-liste">
    <li>__I1__ Score et raisons lisibles pour chaque alerte</li>
    <li>__I2__ Données clients masquées selon votre rôle</li>
    <li>__I3__ Chaque consultation inscrite au journal d'audit</li>
  </ul>
</div>
"""


def _style_connexion() -> None:
    design.appliquer_style()
    st.html("<style>section[data-testid='stSidebar'], [data-testid='stSidebarCollapsedControl'] "
            "{display:none}</style>")


def page_connexion() -> None:
    cfg = config()
    _style_connexion()
    gauche, droite = st.columns([1.25, 1], gap="large")
    with gauche:
        st.html(HERO.replace("__LOGO__", design.icone("shield-check", solide=True))
                .replace("__I1__", design.icone("sparkles"))
                .replace("__I2__", design.icone("eye-crossed"))
                .replace("__I3__", design.icone("document-signed")))

    with droite, st.container(key="carte_connexion"):
        st.html('<h2 style="margin:0 0 .25rem;font-weight:800">Bon retour</h2>'
                '<p class="fg-doux" style="margin:0 0 1.2rem">Connectez-vous pour accéder à votre espace.</p>')
        if message := st.session_state.pop("message_connexion", None):
            st.warning(message)

        if cfg.demo:
            st.html(design.pastille("Mode démo · données fictives", "beurre", "sparkles"))
            role = st.radio("Je visite le site en tant que", list(ROLES), format_func=ROLES.get, index=1)
            if st.button("Entrer dans la démo", type="primary", use_container_width=True):
                st.session_state["session"] = auth.Session(
                    utilisateur=f"{role}-demo", roles=frozenset({role}), tenant_id="banque-demo",
                    access_token="demo", expire_le=float("inf"), derniere_action=time.time())
                st.rerun()
            return

        attente = _connexions_en_attente()
        for cle, (_, depuis) in list(attente.items()):
            if time.time() - depuis > DUREE_ATTENTE_CONNEXION_S:
                attente.pop(cle, None)
        if "state" not in st.session_state:
            st.session_state["state"] = secrets.token_urlsafe(24)
            attente[st.session_state["state"]] = (auth.nouveau_verifier(), time.time())
        state = st.session_state["state"]
        if state not in attente:  # expiré entre-temps
            attente[state] = (auth.nouveau_verifier(), time.time())

        url = html.escape(auth.url_connexion(cfg, state, attente[state][0]))
        # Lien dans le même onglet (st.link_button ouvrirait un nouvel onglet)
        st.html(f'<a class="fg-bouton-lien" href="{url}" target="_self">{design.icone("fingerprint")}'
                "Se connecter avec Keycloak</a>")
        st.html('<p class="fg-doux" style="margin-top:1rem">' + design.icone("lock")
                + " Votre mot de passe est saisi sur Keycloak, jamais sur ce site. "
                "Session coupée après 15 minutes sans activité.</p>")


def carte_utilisateur(s: auth.Session) -> None:
    initiale = html.escape(s.utilisateur[:1].upper())
    teinte = {"testeur": "ciel", "analyste": "lavande", "superviseur": "rose", "admin": "beurre"}.get(s.role, "gris")
    st.html(
        f'<div class="fg-carte-utilisateur"><div class="fg-avatar">{initiale}</div><div>'
        f"<b>{html.escape(s.utilisateur)}</b>{design.pastille(ROLES.get(s.role, s.role), teinte)}"
        f'<div class="fg-doux" style="font-size:.72rem;margin-top:.2rem">{html.escape(s.tenant_id)}'
        f'{" · démo" if config().demo else ""}</div></div></div>'
    )
    if st.button("Se déconnecter", key="deconnexion", use_container_width=True):
        _deconnecter("Vous êtes déconnecté.")
        st.rerun()


def session() -> auth.Session:
    return st.session_state["session"]


def exiger(minimum: str) -> auth.Session:
    """À appeler en haut de chaque page. Le menu cache déjà les pages interdites ; c'est une sécurité en plus."""
    s = session()
    if not s.a_le_role(minimum):
        st.error(f"Cette page est réservée au rôle {ROLES.get(minimum, minimum)} et au-dessus.")
        st.stop()
    return s


def api() -> ApiClient | DemoApi:
    if config().demo:
        if "demo_api" not in st.session_state:
            s = session()
            st.session_state["demo_api"] = DemoApi(role=s.role, utilisateur=s.utilisateur)
        return st.session_state["demo_api"]
    if "api_client" not in st.session_state:
        st.session_state["api_client"] = ApiClient(config().api_url, jeton=lambda: session().access_token)
    return st.session_state["api_client"]


def afficher_erreur(e: ApiError) -> None:
    if e.status == 401:
        _deconnecter("Votre session a expiré. Reconnectez-vous.")
        st.rerun()
    texte = e.message + (f"  \n_Référence : {e.request_id}_" if e.request_id else "")
    icone = ":material/info:" if e.status in (400, 404, 409, 429) else ":material/error:"
    (st.warning if e.status in (400, 404, 409, 429) else st.error)(texte, icon=icone)
