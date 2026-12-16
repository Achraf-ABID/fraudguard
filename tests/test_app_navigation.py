"""Menu du site selon le rôle, et version de secours en ligne (M4-16)."""

import pytest

from app import config, navigation
from app.auth import Session


def menu(roles, secours=False):
    s = Session(utilisateur="u", roles=frozenset(roles), tenant_id="banque-demo", access_token="x", expire_le=0)
    return {f for pages in navigation.pages_visibles(s.a_le_role, secours).values() for f, _, _ in pages}


def test_toutes_les_pages_existent():
    from pathlib import Path

    vues = Path(__file__).resolve().parents[1] / "app" / "vues"
    for pages in navigation.PAGES.values():
        for fichier, *_ in pages:
            assert (vues / f"{fichier}.py").exists(), fichier


def test_menu_selon_le_role():
    # agrégats, supervision technique et aide seulement : aucune donnée client
    assert menu({"admin"}) == {"accueil", "indicateurs", "supervision", "guide", "apropos"}
    assert "reglages" not in menu({"analyste"})
    assert {"reglages", "audit", "rgpd"} <= menu({"superviseur"})


@pytest.mark.parametrize("role", ["testeur", "analyste", "superviseur"])
def test_version_de_secours_pages_1_a_4(role):
    assert menu({role}, secours=True) == navigation.PAGES_SECOURS == {"accueil", "tester", "clients", "scenarios"}


def test_secours_force_le_mode_demo(monkeypatch):
    monkeypatch.delenv("FRAUDGUARD_DEMO", raising=False)
    monkeypatch.setenv("FRAUDGUARD_SECOURS", "1")
    cfg = config.charger()
    assert cfg.secours and cfg.demo


def test_sans_secours_par_defaut(monkeypatch):
    monkeypatch.delenv("FRAUDGUARD_SECOURS", raising=False)
    monkeypatch.delenv("FRAUDGUARD_DEMO", raising=False)
    cfg = config.charger()
    assert not cfg.secours and not cfg.demo


def test_reglages_lus_depuis_une_autre_source():
    """Streamlit Cloud : les réglages peuvent venir des secrets, pas seulement de l'environnement."""
    secrets = {"FRAUDGUARD_SECOURS": "1", "API_URL": "http://api:9000/"}
    cfg = config.charger(secrets.get)
    assert cfg.secours and cfg.demo
    assert cfg.api_url == "http://api:9000"
    assert cfg.realm == "fraudguard"  # valeur par défaut si absent
