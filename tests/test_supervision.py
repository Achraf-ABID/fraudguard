"""Supervision (M2-14) : /metrics de l'API, retard Kafka, tableaux Grafana et déploiement."""

import json
import os
import re
import sys
import time
from pathlib import Path

import jwt
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api import auth, metriques
from api.cartes import EtatCartesMemoire
from api.main import app
from tests.test_api_score import tx

RACINE = Path(__file__).resolve().parents[1]
GRAFANA = RACINE / "deploy" / "grafana"
CHART = RACINE / "deploy" / "helm" / "fraudguard"
TX = tx(transaction_id="tx-sup-1", card_id="c-sup-1")
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

client = TestClient(app)


@pytest.fixture(autouse=True)
def cle_de_test(monkeypatch):
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    app.state.cartes = EtatCartesMemoire()  # comme tests/test_api_score.py


def jeton(role: str) -> str:
    now = int(time.time())
    return jwt.encode({"iss": auth.ISSUER, "aud": auth.API_AUDIENCE, "sub": "u1", "preferred_username": "u1",
                       "iat": now, "exp": now + 300, "realm_access": {"roles": [role]}, "tenant_id": "banque-demo"},
                      KEY, algorithm="RS256")


def valeur(nom: str, **etiquettes) -> float:
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(nom, etiquettes) or 0.0


def test_metrics_repond_en_texte_prometheus():
    r = client.get("/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "# TYPE fraudguard_requete_duree_secondes histogram" in r.text


def test_metrics_refuse_depuis_l_ingress():
    """Traefik ajoute toujours X-Forwarded-For : une requête venue d'Internet n'obtient rien."""
    r = client.get("/metrics", headers={"X-Forwarded-For": "203.0.113.7"})
    assert r.status_code == 404
    assert "fraudguard_" not in r.text


def test_metrics_hors_contrat_openapi():
    assert "/metrics" not in app.openapi()["paths"]


def test_score_compte_la_decision_et_mesure_la_latence():
    avant_dec = sum(valeur("fraudguard_decisions_total", source="api", decision=d)
                    for d in ("accepter", "3ds", "refuser"))
    avant_lat = valeur("fraudguard_requete_duree_secondes_count", methode="POST", route="/score")
    r = client.post("/score", json=TX, headers={"Authorization": f"Bearer {jeton('testeur')}"})
    assert r.status_code == 200
    apres_dec = sum(valeur("fraudguard_decisions_total", source="api", decision=d)
                    for d in ("accepter", "3ds", "refuser"))
    assert apres_dec == avant_dec + 1
    assert valeur("fraudguard_requete_duree_secondes_count", methode="POST", route="/score") == avant_lat + 1
    assert valeur("fraudguard_requetes_total", methode="POST", route="/score", code="200") >= 1
    assert valeur("fraudguard_decision_latence_secondes_count", source="api") >= 1


def test_route_en_modele_jamais_l_identifiant():
    """Une série par client tuerait Prometheus et mettrait des identifiants dans la supervision."""
    client.get("/clients/client-tres-secret-42", headers={"Authorization": f"Bearer {jeton('analyste')}"})
    client.get("/nexiste/pas/123")
    texte = client.get("/metrics").text
    assert "client-tres-secret-42" not in texte and "/nexiste" not in texte
    assert 'route="/clients/{client_id}"' in texte
    assert f'route="{metriques.ROUTE_INCONNUE}"' in texte


def test_requete_401_comptee():
    avant = valeur("fraudguard_requetes_total", methode="POST", route="/score", code="401")
    assert client.post("/score", json=TX).status_code == 401
    assert valeur("fraudguard_requetes_total", methode="POST", route="/score", code="401") == avant + 1


def test_modele_servi_une_seule_serie():
    metriques.modele_servi("v-test", {"source": "mlflow", "secours": False})
    metriques.modele_servi("regles-v0", {"source": "regles", "secours": True})
    assert valeur("fraudguard_modele_info", version="regles-v0", source="regles", secours="true") == 1
    assert valeur("fraudguard_modele_info", version="v-test", source="mlflow", secours="false") == 0


class Horloge:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_retard_kafka_par_partition():
    fins = {("transactions", 0): 120, ("transactions", 1): 50}
    positions = {("transactions", 0): 100, ("transactions", 1): None}  # partition 1 : rien lu encore
    horloge = Horloge()
    retard = metriques.RetardKafka("groupe-test", lambda t, p: fins[(t, p)], lambda t, p: positions[(t, p)],
                                   periode=5, horloge=horloge)
    assert retard.mettre_a_jour(list(fins)) == {("transactions", 0): 20, ("transactions", 1): 50}
    assert valeur("fraudguard_kafka_retard_messages", groupe="groupe-test", topic="transactions", partition="0") == 20
    positions[("transactions", 0)] = 120
    assert retard.mettre_a_jour(list(fins)) == {}  # moins de 5 s : pas de nouvel appel à Kafka
    horloge.t += 6
    assert retard.mettre_a_jour(list(fins))[("transactions", 0)] == 0


def test_retard_jamais_negatif():
    retard = metriques.RetardKafka("g", lambda t, p: 10, lambda t, p: 12)
    assert retard.mettre_a_jour([("transactions", 0)]) == {("transactions", 0): 0}


# ------------------------------------------------------------ tableaux Grafana et configuration


def metriques_declarees() -> set[str]:
    noms = set()
    for objet in vars(metriques).values():
        nom = getattr(objet, "_name", None)
        if nom and nom.startswith("fraudguard_"):
            typ = getattr(objet, "_type", "")
            noms.add(nom + ("_total" if typ == "counter" else ""))
            if typ == "histogram":
                noms |= {nom + s for s in ("_bucket", "_count", "_sum")}
    return noms


def expressions(tableau: dict) -> list[str]:
    return [c["expr"] for p in tableau["panels"] for c in p.get("targets", [])]


@pytest.mark.parametrize("fichier", sorted((GRAFANA / "tableaux").glob("*.json")), ids=lambda f: f.name)
def test_tableau_n_utilise_que_des_metriques_existantes(fichier):
    tableau = json.loads(fichier.read_text(encoding="utf-8"))
    utilisees = {m for e in expressions(tableau) for m in re.findall(r"\bfraudguard_[a-z_]+", e)}
    assert utilisees, "tableau vide"
    assert utilisees <= metriques_declarees(), utilisees - metriques_declarees()
    ids = [p["id"] for p in tableau["panels"]]
    assert len(ids) == len(set(ids))
    sources = {p["datasource"]["uid"] for p in tableau["panels"]}
    uid = yaml.safe_load((GRAFANA / "provisioning" / "datasources" / "prometheus.yml").read_text())["datasources"][0]
    assert sources == {uid["uid"]}


def test_tableau_couvre_latence_debit_retard():
    """Critère de la tâche M2-14 : latence p95, débit, retard Kafka."""
    texte = "\n".join(expressions(json.loads((GRAFANA / "tableaux" / "fraudguard.json").read_text())))
    assert "histogram_quantile(0.95" in texte and 'route=\\"/score\\"' not in texte and 'route="/score"' in texte
    assert "rate(fraudguard_decisions_total" in texte
    assert "fraudguard_kafka_retard_messages" in texte


def test_tableau_d_accueil_existe():
    compose = yaml.safe_load((RACINE / "deploy" / "compose" / "docker-compose.yml").read_text(encoding="utf-8"))
    accueil = compose["services"]["grafana"]["environment"]["GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH"]
    assert (GRAFANA / "tableaux" / Path(accueil).name).exists()
    assert accueil in (CHART / "templates" / "supervision.yaml").read_text(encoding="utf-8")


def test_prometheus_compose_lit_api_et_consommateur():
    conf = yaml.safe_load((GRAFANA / "prometheus.yml").read_text(encoding="utf-8"))
    cibles = {t for job in conf["scrape_configs"] for s in job["static_configs"] for t in s["targets"]}
    assert {"host.docker.internal:8000", "host.docker.internal:9102"} <= cibles


def test_workflow_cree_les_configmaps_montees_par_grafana():
    workflow = (RACINE / ".github" / "workflows" / "deploiement.yml").read_text(encoding="utf-8")
    gabarit = (CHART / "templates" / "supervision.yaml").read_text(encoding="utf-8")
    for nom in set(re.findall(r"name: (fraudguard-grafana[a-z-]*)", gabarit)):
        assert f"create configmap {nom} " in workflow, nom
    for cle in set(re.findall(r"key: ([a-z-]+\.yml)", gabarit)):
        assert f"--from-file={cle}=" in workflow, cle
    for chemin in re.findall(r"--from-file=[a-z-]+\.yml=(\S+)", workflow):
        assert (RACINE / chemin).exists(), chemin


def test_api_et_consommateur_annotes_pour_prometheus():
    applis = (CHART / "templates" / "applis.yaml").read_text(encoding="utf-8")
    assert 'prometheus.io/port: "8000"' in applis
    valeurs = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    assert valeurs["consommateurs"]["score"]["metriques"] == 9102
    consommateur = (RACINE / "api" / "consumer.py").read_text(encoding="utf-8")
    assert '"METRIQUES_PORT", "9102"' in consommateur


def test_grafana_publique_prometheus_non():
    ingress = (CHART / "templates" / "ingress.yaml").read_text(encoding="utf-8")
    assert "grafana.%s" in ingress
    assert "prometheus" not in re.sub(r"#.*", "", ingress)  # Prometheus reste interne


# ------------------------------------------------------------ consommateur : cluster neuf (M2-13)


class ConsommateurSansTopic:
    def __init__(self, code: int) -> None:
        self.code, self.appels = code, 0

    def poll(self, delai: float):
        from confluent_kafka import KafkaError
        from confluent_kafka.error import ConsumeError

        self.appels += 1
        raise ConsumeError(KafkaError(self.code))


def test_consommateur_attend_le_topic_au_lieu_de_planter(capsys):
    """Sur un cluster neuf, « transactions » n'existe pas encore : le pod redémarrait en boucle."""
    confluent_kafka = pytest.importorskip("confluent_kafka")
    from api.consumer import lire_message

    vus: set[int] = set()
    faux = ConsommateurSansTopic(confluent_kafka.KafkaError.UNKNOWN_TOPIC_OR_PART)
    assert lire_message(faux, vus, attente=0) is None
    assert lire_message(faux, vus, attente=0) is None
    assert capsys.readouterr().err.count("pas encore créé") == 1  # signalé une seule fois


def test_consommateur_ignore_un_message_illisible(capsys):
    confluent_kafka = pytest.importorskip("confluent_kafka")
    from api.consumer import lire_message

    faux = ConsommateurSansTopic(confluent_kafka.KafkaError._VALUE_DESERIALIZATION)
    assert lire_message(faux, set(), attente=0) is None
    assert "illisible" in capsys.readouterr().err


def test_grafana_integrable_dans_le_site():
    """M4-15 affiche le tableau dans la page Supervision : Grafana doit accepter d'être intégré (iframe)."""
    gabarit = (CHART / "templates" / "supervision.yaml").read_text(encoding="utf-8")
    assert "GF_SECURITY_ALLOW_EMBEDDING" in gabarit
    compose = yaml.safe_load((RACINE / "deploy" / "compose" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert compose["services"]["grafana"]["environment"]["GF_SECURITY_ALLOW_EMBEDDING"] == "true"


def test_metriques_additionnees_entre_processus(tmp_path):
    """Avec plusieurs processus uvicorn (api.processus), /metrics doit compter les décisions de TOUS les processus."""
    import subprocess

    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path)}
    decider = ("from api import metriques; "
               "metriques.decision_rendue('api', {'decision': 'accepter', 'latence_ms': 12.0})")
    for _ in range(2):  # deux processus distincts, comme deux workers uvicorn
        subprocess.run([sys.executable, "-c", decider], env=env, check=True, cwd=RACINE)
    lire = ("from prometheus_client import generate_latest; from api import metriques; "
            "print(generate_latest(metriques.registre()).decode())")
    texte = subprocess.run([sys.executable, "-c", lire], env=env, check=True, cwd=RACINE,
                           capture_output=True, text=True).stdout
    assert re.search(r'fraudguard_decisions_total\{decision="accepter",source="api"\} 2\.0', texte), texte[:500]
