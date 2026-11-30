"""Session Streamlit : connexion, renouvellement du jeton, inactivité, accès à l'API.

Chaque page commence par `s = session.exiger("testeur")` puis utilise `session.api()`.
"""

from __future__ import annotations

import html
import secrets
import time

import streamlit as st

from app import auth
from app.client import ApiClient, ApiError
from app.config import Config, charger
from app.demo import DemoApi
from app.ui import ROLES

DUREE_ATTENTE_CONNEXION_S = 600  # un `state` non utilisé expire après 10 min


@st.cache_resource
def config() -> Config:
    return charger()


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


def page_connexion() -> None:
    cfg = config()
    st.title("🛡️ FraudGuard")
    st.caption("Détection de fraude carte bancaire en temps réel")
    if message := st.session_state.pop("message_connexion", None):
        st.warning(message)

    if cfg.demo:
        st.info("**Mode démo** : données fictives, sans Keycloak ni API. Choisissez un rôle pour visiter le site.")
        role = st.selectbox("Rôle", list(ROLES), format_func=ROLES.get, index=1)
        if st.button("Entrer", type="primary"):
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
    st.write("Connectez-vous avec votre compte FraudGuard. Le mot de passe est saisi sur la page Keycloak, "
             "jamais sur ce site.")
    # Lien dans le même onglet (st.link_button ouvrirait un nouvel onglet)
    st.markdown(
        f'<a href="{url}" target="_self" style="display:inline-block;padding:0.5rem 1rem;border-radius:0.5rem;'
        f'background:#d6336c;color:white;text-decoration:none;font-weight:600">Se connecter</a>',
        unsafe_allow_html=True,
    )
    st.caption("Session coupée après 15 minutes sans activité.")


def barre_laterale(s: auth.Session) -> None:
    with st.sidebar:
        st.markdown(f"**{s.utilisateur}**  \n{ROLES.get(s.role, s.role)} · `{s.tenant_id}`")
        if config().demo:
            st.caption("Mode démo · données fictives")
        if st.button("Se déconnecter", use_container_width=True):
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
    (st.warning if e.status in (400, 404, 409, 429) else st.error)(texte)
