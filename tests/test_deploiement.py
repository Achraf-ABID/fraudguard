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


def _cpu(v: str) -> float:
    return float(v[:-1]) / 1000 if str(v).endswith("m") else float(v)


def _memoire(v: str) -> float:
    unites = {"Ki": 1 / 1024 ** 2, "Mi": 1 / 1024, "Gi": 1}
    return float(v[:-2]) * unites[v[-2:]]


def _fusion(base: dict, sup: dict) -> dict:
    return {k: _fusion(base.get(k, {}), v) if isinstance(v, dict) else v for k, v in {**base, **sup}.items()} | {
        k: v for k, v in base.items() if k not in sup}


def test_profil_petit_serveur_tient_dans_un_serveur_2_coeurs():
    """Serveur réel : Azure E2as_v4, 2 cœurs / 16 Go. Les CPU demandés laissent de la place à k3s (sinon des pods
    restent Pending) ; les limites mémoire laissent 4 Go au système et à k3s."""
    base = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    petit = _fusion(base, yaml.safe_load((CHART / "values-petit-serveur.yaml").read_text(encoding="utf-8")))
    pods = [(petit["api"]["ressources"], petit["api"]["replicas"]), (petit["app"]["ressources"], petit["app"]["replicas"])]
    pods += [(c["ressources"], 1) for c in petit["consommateurs"].values() if c["actif"]]
    pods += [(petit[n]["ressources"], 1) for n in ("postgres", "redis", "mongo", "kafka", "schemaRegistry", "mlflow",
                                                   "keycloak")]
    if petit["neo4j"]["actif"]:
        pods.append((petit["neo4j"]["ressources"], 1))
    if petit["supervision"]["actif"]:  # Prometheus + Grafana (M2-14)
        pods += [(petit["supervision"][n]["ressources"], 1) for n in ("prometheus", "grafana")]
    cpu = sum(_cpu(r["requests"]["cpu"]) * n for r, n in pods)
    memoire_max = sum(_memoire(r["limits"]["memory"]) * n for r, n in pods)
    assert cpu <= 1.7, f"{cpu:.2f} cœur demandé"
    assert memoire_max <= 12, f"{memoire_max:.1f} Go au maximum"
    # les tas Java restent sous les limites de leur conteneur
    for nom, tas in (("kafka", "heap"), ("schemaRegistry", "heap"), ("keycloak", "heap")):
        valeur = petit[nom][tas].lower()
        tas_go = float(valeur[:-1]) / (1024 if valeur.endswith("m") else 1)
        assert tas_go < _memoire(petit[nom]["ressources"]["limits"]["memory"]), nom


def test_neo4j_ne_recoit_aucune_variable_neo4j_inconnue():
    """L'image Neo4j lit chaque variable NEO4J_* comme un réglage : NEO4J_PASSWORD (réglage « password »
    inconnu) l'empêche de démarrer. Seules NEO4J_AUTH et les réglages server_* sont permis."""
    gabarit = (CHART / "templates" / "stockages.yaml").read_text(encoding="utf-8")
    bloc = gabarit[gabarit.index('"nom" "neo4j"'):]
    noms = re.findall(r'"name" "(NEO4J_[A-Za-z_]+)"', bloc)
    assert noms and all(n == "NEO4J_AUTH" or n.startswith("NEO4J_server_") for n in noms), noms


def test_sonde_mlflow_passe_le_controle_d_hote():
    """MLflow (--allowed-hosts) refuse l'en-tête Host « IP-du-pod:5000 » envoyé par Kubernetes : la sonde
    doit annoncer un hôte autorisé, sinon le pod n'est jamais prêt."""
    gabarit = (CHART / "templates" / "stockages.yaml").read_text(encoding="utf-8")
    bloc = gabarit[gabarit.index('"nom" "mlflow"'):gabarit.index('"nom" "neo4j"')]
    assert '"--allowed-hosts"' in bloc and '"name" "Host" "value" "localhost"' in bloc
    # et sans les processus « jobs » de MLflow 3, qui le faisaient tuer faute de mémoire (OOMKilled)
    assert '"MLFLOW_SERVER_ENABLE_JOB_EXECUTION" "value" "false"' in bloc


def test_amorcage_utilise_les_memes_reglages_que_le_deploiement():
    """Les secrets de l'amorçage sont ceux du déploiement (+ Kaggle) ; aucun déclencheur automatique."""
    amorcage = yaml.safe_load((RACINE / ".github" / "workflows" / "amorcage.yml").read_text(encoding="utf-8"))
    deploiement = (RACINE / ".github" / "workflows" / "deploiement.yml").read_text(encoding="utf-8")
    texte = (RACINE / ".github" / "workflows" / "amorcage.yml").read_text(encoding="utf-8")
    declencheurs = amorcage.get("on", amorcage.get(True))
    assert set(declencheurs) == {"workflow_dispatch"}  # jamais lancé par un push : il écrit dans les bases
    for secret in set(re.findall(r"secrets\.([A-Z0-9_]+)", texte)) - {"KAGGLE_API_TOKEN"}:
        assert f"secrets.{secret}" in deploiement, secret
    for module in ("oltp.seed_clients", "api.amorcer_redis", "ml.donnees", "ml.train", "ml.seuils"):
        assert (RACINE / (module.replace(".", "/") + ".py")).exists(), module


def test_recette_en_ligne_sans_action_destructive():
    """La recette tourne sur le vrai serveur : jamais d'effacement, de seuils modifiés ni de carte bloquée."""
    from tests.recette import recette_en_ligne as r

    texte = (RACINE / "tests" / "recette" / "recette_en_ligne.py").read_text(encoding="utf-8")
    assert "/erase" not in texte and "/block" not in texte
    assert re.findall(r'"PUT", f"\{self\.api\}/config/thresholds", "(\w+)"', texte) == ["analyste"]  # 403 attendu
    assert set(r.mots_de_passe_demo()) == set(r.COMPTES)
    flux = yaml.safe_load((RACINE / ".github" / "workflows" / "recette.yml").read_text(encoding="utf-8"))
    assert set(flux.get("on", flux.get(True))) == {"workflow_dispatch", "workflow_run"}
