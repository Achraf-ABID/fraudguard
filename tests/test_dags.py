"""Tests du traitement de nuit (M3-07) : étapes, ordre, arrêt en cas d'échec, publication, DAG Airflow.

Les tests du DAG lui-même sont ignorés si Airflow n'est pas installé (cas de la CI).
"""


import pytest

from dags.etapes import ETAPES, PAR_ID, Etape, commande, lancer, main, ordre

ATTENDU = {
    "silver": set(), "qualite": {"silver"}, "gold": {"qualite"}, "entrepot": {"gold"}, "graphe": {"gold"},
    "profils": {"gold"}, "feast": {"gold"}, "entrainement": {"feast"}, "derive": {"entrainement"},
    "publication": {"entrainement", "profils"},
}


def test_etapes_et_dependances():
    assert {e.id: set(e.apres) for e in ETAPES} == ATTENDU
    o = ordre()
    assert o[:3] == ["silver", "qualite", "gold"] and o[-1] == "publication"
    for e in ETAPES:
        assert all(o.index(d) < o.index(e.id) for d in e.apres)


def test_ordre_refuse_les_erreurs():
    with pytest.raises(ValueError, match="inconnues"):
        ordre((Etape("a", "", "x", ("zz",)),))
    with pytest.raises(ValueError, match="boucle"):
        ordre((Etape("a", "", "x", ("b",)), Etape("b", "", "x", ("a",))))


def test_commandes():
    gold = commande(PAR_ID["gold"], "2020-07-01", python="py")
    assert gold == "py -m batch.gold --date-calcul 2020-07-01"
    assert commande(PAR_ID["gold"], "2020-07-01", jour="2020-06-25", python="py").endswith("--jour 2020-06-25")
    assert commande(PAR_ID["silver"], "x", spark="sp") == "sp batch/silver.py"
    assert "--redis" in commande(PAR_ID["profils"], "2020-07-01", python="py")
    # une valeur bizarre ne peut pas injecter de commande dans le shell
    assert "'2020; rm -rf /'" in commande(PAR_ID["gold"], "2020; rm -rf /", python="py")


def test_les_etapes_appellent_des_modules_qui_existent():
    import importlib.util
    import re

    for e in ETAPES:
        for module in re.findall(r"-m ([\w.]+)", e.commande):
            assert importlib.util.find_spec(module) is not None, module


def test_lancer_dans_l_ordre():
    lances = []
    assert lancer("2020-07-01", executer=lambda c: lances.append(c) or 0) == 0
    assert len(lances) == len(ETAPES)
    assert "batch/silver.py" in lances[0] and "dags.publication" in lances[-1]
    entrainement = next(i for i, c in enumerate(lances) if "ml.train && " in c)
    assert lances[entrainement].endswith("-m ml.seuils")  # seuils recalculés après chaque entraînement
    derive = next(i for i, c in enumerate(lances) if "-m ml.derive" in c)
    assert entrainement < derive  # dérive mesurée face au modèle servi (M5-08)
    assert "--source gold" in lances[derive] and "--echec-si-alerte" in lances[derive]


def test_un_echec_arrete_ce_qui_en_depend(capsys):
    def executer(cmd):
        return 1 if "features.ecart" in cmd else 0

    assert lancer("2020-07-01", executer=executer) == 1
    resume = capsys.readouterr().out.split("Résumé : ")[1]
    assert "feast echec" in resume
    assert "entrainement sautee" in resume and "publication sautee" in resume and "derive sautee" in resume
    assert "entrepot ok" in resume and "graphe ok" in resume and "profils ok" in resume


def test_qualite_en_echec_rien_n_est_publie(capsys):
    assert lancer("2020-07-01", executer=lambda c: 1 if "quality.controles" in c else 0) == 1
    resume = capsys.readouterr().out.split("Résumé : ")[1]
    assert "gold sautee" in resume and "entrainement sautee" in resume


def test_seulement_et_simuler(capsys):
    assert lancer("2020-07-01", seulement=["gold", "entrepot"], simuler=True,
                  executer=lambda c: pytest.fail("ne doit rien lancer")) == 0
    sortie = capsys.readouterr().out
    assert "batch.gold" in sortie and "batch.entrepot" in sortie and "silver" not in sortie
    assert main(["--seulement", "inconnue"]) == 2


# ---------- publication ----------

class Version:
    def __init__(self):
        self.version, self.run_id = 7, "abc"
        self.tags = {"seuil_3ds": "0.12", "seuil_refus": "0.9", "utiliser_anomalie": "true"}


class ClientMLflow:
    def __init__(self, champion=True):
        self.champion = champion

    def get_model_version_by_alias(self, nom, alias):
        if not self.champion:
            raise RuntimeError("alias inconnu")
        assert (nom, alias) == ("fraudguard", "champion")
        return Version()


@pytest.fixture
def r():
    fakeredis = pytest.importorskip("fakeredis")
    return fakeredis.FakeRedis(decode_responses=True)


def test_publication_complete(r):
    from dags.publication import verifier

    r.hset("banque-demo:taux:commercant", mapping={"fraud_A": "0.01"})
    r.hset("banque-demo:taux:categorie", mapping={"travel": "0.004"})
    r.hset("banque-demo:carte:" + "a" * 64, mapping={"statut": "active"})
    r.zadd("banque-demo:carte:" + "a" * 64 + ":tx", {"x": 1})
    resultat, problemes = verifier(ClientMLflow(), r, ["banque-demo"])
    assert problemes == []
    assert resultat["modele"]["version"] == "7"
    assert resultat["modele"]["seuils_recommandes"] == {"seuil_3ds": 0.12, "seuil_refus": 0.9}
    assert resultat["seuils"] == {"seuil_3ds": 0.12, "seuil_refus": 0.9}  # l'API applique les seuils du modèle (#47)
    assert resultat["profils"] == [{"banque": "banque-demo", "taux_commercants": 1, "taux_categories": 1,
                                    "fiches_cartes": 1}]
    assert set(resultat["seuils"]) == {"seuil_3ds", "seuil_refus"}


def test_publication_variables_d_environnement(r, monkeypatch):
    from dags.publication import verifier

    monkeypatch.setenv("SEUIL_3DS", "0.3")
    resultat, _ = verifier(ClientMLflow(), r, ["banque-demo"])
    assert resultat["seuils"] == {"seuil_3ds": 0.3, "seuil_refus": 0.9}  # la variable prime, comme dans l'API


def test_publication_incomplete(r):
    from dags.publication import verifier

    resultat, problemes = verifier(ClientMLflow(champion=False), r, ["banque-demo"])
    assert resultat["modele"] is None
    assert resultat["seuils"] == {"seuil_3ds": 0.5, "seuil_refus": 0.85}  # sans modèle : seuils du code
    assert len(problemes) == 2  # pas de modèle, pas de taux


# ---------- DAG Airflow ----------

@pytest.fixture(scope="module")
def dag():
    pytest.importorskip("airflow")
    from airflow.models import DagBag

    sac = DagBag(dag_folder="dags", include_examples=False)
    assert sac.import_errors == {}
    return sac.get_dag("fraudguard_quotidien")


def test_dag_structure(dag):
    assert {t.task_id: set(t.upstream_task_ids) for t in dag.tasks} == ATTENDU
    assert dag.max_active_runs == 1 and dag.catchup is False


def test_dag_commandes_rendues(dag):
    import jinja2
    import pendulum

    fin = pendulum.datetime(2026, 12, 4, 1, 0, tz="UTC")  # nuit du 4 décembre, 2 h à Paris
    env = jinja2.Environment()

    def rendre(tache, params):
        return env.from_string(dag.get_task(tache).bash_command).render(params=params, data_interval_end=fin)

    assert rendre("gold", {"date_calcul": "", "jour": ""}).endswith("batch.gold --date-calcul 2026-12-04 ")
    avec = rendre("gold", {"date_calcul": "2020-07-01", "jour": "2020-06-25"})
    assert avec.endswith("--date-calcul 2020-07-01 --jour 2020-06-25")


def test_une_alerte_de_derive_ne_bloque_pas_la_publication(capsys):
    # M5-08 : la dérive ne fait qu'alerter (tâche rouge dans Airflow) ; le modèle est quand même publié
    assert lancer("2020-07-01", executer=lambda cmd: 1 if "ml.derive" in cmd else 0) == 1
    resume = capsys.readouterr().out.split("Résumé : ")[1]
    assert "derive echec" in resume and "publication ok" in resume
