"""Page Supervision technique (Grafana intégré), À propos et guide de test (M4-15)."""

from pathlib import Path

import pytest

from app import config, navigation

RACINE = Path(__file__).resolve().parents[1]


def test_adresse_du_tableau_grafana():
    cfg = config.charger({"GRAFANA_URL": "https://grafana.exemple.org/"}.get)
    assert cfg.grafana_url == "https://grafana.exemple.org"
    assert cfg.tableau_grafana() == "https://grafana.exemple.org/d/fraudguard/?orgId=1&refresh=10s"
    assert cfg.tableau_grafana(integre=True).endswith("&kiosk")


def test_sans_grafana_pas_de_tableau():
    cfg = config.charger({}.get)
    assert cfg.grafana_url == "" and cfg.tableau_grafana() == ""


def test_uid_du_tableau_identique_a_m2_14():
    import json

    tableau = json.loads((RACINE / "deploy/grafana/tableaux/fraudguard.json").read_text(encoding="utf-8"))
    assert tableau["uid"] == "fraudguard"


def test_grafana_autorise_l_integration_en_local_et_en_ligne():
    assert 'GF_SECURITY_ALLOW_EMBEDDING: "true"' in (RACINE / "deploy/compose/docker-compose.yml").read_text()
    helm = (RACINE / "deploy/helm/fraudguard/templates/supervision.yaml").read_text()
    assert "GF_SECURITY_ALLOW_EMBEDDING" in helm
    configmap = (RACINE / "deploy/helm/fraudguard/templates/configmap.yaml").read_text()
    assert 'GRAFANA_URL: "https://grafana.{{ .Values.domaine }}"' in configmap


def test_pages_ouvertes_a_tous_hors_version_de_secours():
    pages = {f: minimum for liste in navigation.PAGES.values() for f, _, _, minimum in liste}
    for f in ("supervision", "guide", "apropos"):
        assert pages[f] == "tous"
        assert f not in navigation.PAGES_SECOURS


def test_icones_du_menu_connues():
    pytest.importorskip("streamlit", reason="app/design.py dessine le site ; la CI n'installe pas Streamlit")
    from app.design import GLYPHES

    for liste in navigation.PAGES.values():
        for _, _, icone, _ in liste:
            assert icone in GLYPHES, icone


def test_guide_couvre_chaque_page_du_menu():
    guide = (RACINE / "docs/guide-de-test.md").read_text(encoding="utf-8")
    titres = {titre for liste in navigation.PAGES.values() for f, titre, _, _ in liste if f not in {"guide", "apropos"}}
    manquants = {t for t in titres if t not in guide}
    assert not manquants, manquants


def test_guide_sans_mot_de_passe():
    """Les mots de passe restent dans deploy/keycloak/README.md (local) ou chez l'équipe (en ligne)."""
    guide = (RACINE / "docs/guide-de-test.md").read_text(encoding="utf-8")
    assert "-demo`" not in guide


def test_guide_present_dans_l_image_du_site():
    """La page lit docs/guide-de-test.md : sans ces deux lignes, elle plante en ligne (docs/ est exclu de l'image)."""
    dockerfile = (RACINE / "deploy/docker/app.Dockerfile").read_text(encoding="utf-8")
    assert "COPY docs/guide-de-test.md docs/guide-de-test.md" in dockerfile
    ignores = (RACINE / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "docs/" not in ignores  # un dossier exclu en entier
    assert ignores.index("docs/*") < ignores.index("!docs/guide-de-test.md")
