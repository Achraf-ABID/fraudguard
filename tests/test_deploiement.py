"""Cohérence de la mise en ligne (M2-13) sans cluster : chart Helm, Dockerfiles, workflow.

helm lint et kubeconform tournent dans .github/workflows/deploiement.yml ; ici, ce qu'aucun outil ne voit :
un secret lu par le chart mais jamais créé, un module importé mais absent de l'image.
"""

import ast
import re
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]
CHART = RACINE / "deploy" / "helm" / "fraudguard"
WORKFLOW = RACINE / ".github" / "workflows" / "deploiement.yml"
PAQUETS_LOCAUX = {p.name for p in RACINE.iterdir() if (p / "__init__.py").exists()}


def secrets_lus_par_le_chart() -> set[str]:
    texte = "\n".join(f.read_text(encoding="utf-8") for f in (CHART / "templates").glob("*"))
    cles = set(re.findall(r'"key" "([A-Z0-9_]+)"', texte)) | set(re.findall(r"key: ([A-Z0-9_]+)", texte))
    liste = re.search(r'range list ((?:"[A-Z0-9_]+" ?)+)', texte)
    return cles | set(re.findall(r'"([A-Z0-9_]+)"', liste.group(1)))


def secrets_crees_par_le_workflow() -> set[str]:
    etapes = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deployer"]["steps"]
    etape = next(e for e in etapes if e.get("name", "").startswith("Secrets"))
    boucle = re.search(r"for cle in ([A-Z0-9_ ]+); do", etape["run"]).group(1).split()
    assert set(boucle) == set(etape["env"]), "chaque secret de la boucle doit venir d'un secret GitHub"
    return set(boucle)


def test_chaque_secret_lu_est_cree():
    assert secrets_lus_par_le_chart() == secrets_crees_par_le_workflow()


def imports_locaux(dossier: str) -> set[str]:
    trouves = set()
    for fichier in (RACINE / dossier).rglob("*.py"):
        for noeud in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
            if isinstance(noeud, ast.ImportFrom) and noeud.module and noeud.level == 0:
                trouves.add(noeud.module.split(".")[0])
            elif isinstance(noeud, ast.Import):
                trouves |= {a.name.split(".")[0] for a in noeud.names}
    return trouves & PAQUETS_LOCAUX


def copies(dockerfile: str) -> set[str]:
    texte = (RACINE / "deploy" / "docker" / dockerfile).read_text(encoding="utf-8")
    return {m.split("/")[0] for m in re.findall(r"^COPY (\S+)", texte, flags=re.MULTILINE)}


def test_image_python_contient_tout_ce_que_ses_services_importent():
    besoin = {"api", "alerts", "ingestion"}
    besoin |= imports_locaux("api") | imports_locaux("alerts") | imports_locaux("ingestion")
    besoin -= {"batch"}  # ml.donnees n'importe batch que pour lire le S3 (entraînement), jamais dans l'API
    assert besoin <= copies("python.Dockerfile"), besoin - copies("python.Dockerfile")


def test_image_app_contient_tout_ce_que_le_site_importe():
    besoin = {"app"} | imports_locaux("app")
    assert besoin <= copies("app.Dockerfile"), besoin - copies("app.Dockerfile")


def test_dependances_de_production_sans_outils_de_test():
    prod = (RACINE / "api" / "requirements.txt").read_text(encoding="utf-8")
    assert not re.search(r"^(httpx|mongomock|fakeredis|pytest)", prod, flags=re.MULTILINE)
    assert "scikit-learn" in prod  # détecteur d'anomalie du modèle v1 (joblib) : sinon règles en secours


def test_valeurs_du_chart():
    valeurs = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    for image in ("python", "app"):
        assert valeurs["images"][image]["depot"] == valeurs["images"][image]["depot"].lower()  # exigé par ghcr.io
    assert "password" not in (CHART / "values.yaml").read_text(encoding="utf-8").lower().replace("_password", "")
