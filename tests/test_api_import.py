"""Tests M5-07 : POST /upload décide comme en production et mesure par décision (api/import_csv.py)."""

import pytest

pytest.importorskip("numpy")
pytest.importorskip("pandas")

from api import import_csv
from api.cartes import EtatCartesMemoire, EtatIndisponible
from api.routes_clients import taux_du_batch

ENTETE = ("trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
          "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud")
SEUILS = {"seuil_3ds": 0.3, "seuil_refus": 0.8}


def ligne(n, heure, amt=20.0, carte="2703186189652095", dob="1988-03-09", fraude=0, com="fraud_Kub"):
    return (f"2019-01-01 {heure}:00:18,{carte},{com},misc_net,{amt},Jennifer,Banks,F,561 Perry Cove,Lyon,NC,"
            f"28654,36.07,-81.17,3495,Psychologue,{dob},tx{n},1325376018,36.01,-82.04,{fraude}")


def fichier(*lignes):
    return ("\n".join([ENTETE, *lignes]) + "\n").encode()


class Espion:
    """Modèle factice : score = 1 si montant > 1000, et garde ce que le modèle a reçu."""

    version = "espion@1"

    def __init__(self):
        self.vus = []

    def evaluer(self, tx, profil):
        self.vus.append({"id": tx.transaction_id, **profil})
        return (1.0 if tx.amount > 1000 else 0.0), [{"feature": "montant", "impact": 0.1, "libelle": "Montant"}] * 3


def test_paiements_rejoues_dans_l_ordre_chronologique():
    espion = Espion()
    contenu = fichier(ligne(3, "15"), ligne(1, "09"), ligne(2, "12"))  # fichier dans le désordre
    import_csv.importer(contenu, "banque-demo", espion, SEUILS)
    assert [v["id"] for v in espion.vus] == ["tx1", "tx2", "tx3"]
    # l'historique de la carte s'est construit au fil du fichier
    assert [v["features"]["nb_tx_24h"] for v in espion.vus] == [0, 1, 2]


def test_tranche_d_age_depuis_dob_sans_garder_la_date():
    espion = Espion()
    r = import_csv.importer(fichier(ligne(1, "09", dob="1950-06-01"), ligne(2, "10", carte="4111111111111111",
                                                                              dob="pas-une-date")),
                            "banque-demo", espion, SEUILS)
    assert espion.vus[0]["tranche_age"] == "70+"
    assert espion.vus[1]["tranche_age"] is None  # date illisible : le modèle prend la valeur manquante
    assert "1950-06-01" not in repr(r)


def test_taux_du_batch_transmis_au_modele():
    espion = Espion()
    taux = {"commercant": {"fraud_Kub": 0.12}, "categorie": {"misc_net": 0.03}}
    import_csv.importer(fichier(ligne(1, "09")), "banque-demo", espion, SEUILS, taux=taux)
    assert espion.vus[0]["taux_fraude_commercant"] == 0.12
    assert espion.vus[0]["features"]["taux_fraude_categorie"] == 0.03


def test_sans_taux_le_modele_prend_l_a_priori():
    from ml.features import LISSAGE_P0

    espion = Espion()
    import_csv.importer(fichier(ligne(1, "09")), "banque-demo", espion, SEUILS)
    assert espion.vus[0]["features"]["taux_fraude_commercant"] == LISSAGE_P0


def test_metriques_par_decision():
    r = import_csv.importer(fichier(ligne(1, "09", amt=1500, fraude=1), ligne(2, "10", amt=30, fraude=1),
                                    ligne(3, "11", amt=12)), "banque-demo", Espion(), SEUILS)
    m = r["metriques"]
    assert r["decisions"] == {"accepter": 2, "3ds": 0, "refuser": 1}
    assert m["par_decision"]["refuser"] == {"fraudes": 1, "legitimes": 0, "montant_fraude": 1500.0}
    assert m["par_decision"]["accepter"]["fraudes"] == 1
    assert m["montant_fraude"] == 1530.0 and m["montant_intercepte"] == 1500.0
    assert m["cout_trois_zones"] == 30 + 3  # fraude acceptée + traitement du refus


def test_taux_du_batch_lus_dans_l_etat_des_cartes():
    etat = EtatCartesMemoire()
    etat.definir_taux("banque-demo", "commercant", {"m": 0.2})
    assert taux_du_batch(etat, "banque-demo") == {"commercant": {"m": 0.2}, "categorie": {}}
    assert taux_du_batch(object(), "banque-demo") is None  # état sans tables de taux


def test_taux_du_batch_redis_en_panne():
    class EnPanne:
        def lire_taux(self, *_):
            raise EtatIndisponible("Redis indisponible")

    assert taux_du_batch(EnPanne(), "banque-demo") is None


# --- notation d'un seul coup (scores_lot) : mêmes décisions que decider(), paiement par paiement ------

lgb = pytest.importorskip("lightgbm")


@pytest.fixture(scope="module")
def modele_m5():
    import numpy as np
    import pandas as pd

    from ml.features import FEATURES
    from ml.modele import ModeleFraudGuard, matrice

    rng = np.random.default_rng(0)
    x = pd.DataFrame({c: rng.random(3000) for c in FEATURES})
    x["categorie"] = rng.choice(["misc_net", "grocery_pos"], 3000)
    x["montant"] = rng.lognormal(3.5, 1.2, 3000)
    y = (x["montant"] > 120) & (x["nb_tx_24h"] > 0.5)
    booster = lgb.train({"objective": "binary", "verbose": -1, "seed": 1}, lgb.Dataset(matrice(x), y.astype(int)),
                        num_boost_round=30)
    return ModeleFraudGuard(booster, "lightgbm-test@1")


class PaiementParPaiement:
    """Le même modèle, sans scores_lot : importer() passe alors par decider() pour chaque paiement."""

    def __init__(self, modele):
        self.modele, self.version = modele, modele.version

    def evaluer(self, tx, profil):
        return self.modele.evaluer(tx, profil)


def _fichier_varie(n=80):
    import random

    r = random.Random(3)
    lignes = [ligne(i, f"{r.randint(0, 23):02d}", amt=round(r.lognormvariate(3.5, 1.3), 2),
                    carte=r.choice(["2703186189652095", "4111111111111111", "4000000000000002"]),
                    com=r.choice(["fraud_Kub", "fraud_Rippin", "fraud_Lind"]), fraude=int(r.random() < 0.1))
              for i in range(n)]
    return fichier(*lignes)


@pytest.mark.parametrize("taux", [None, {"commercant": {"fraud_Kub": 0.2}, "categorie": {"misc_net": 0.01}}])
def test_notation_d_un_coup_identique_a_decider(modele_m5, taux):
    contenu = _fichier_varie()
    seuils = {"seuil_3ds": 0.2, "seuil_refus": 0.6}
    lot, un_par_un = [], []
    r_lot = import_csv.importer(contenu, "banque-demo", modele_m5, seuils, taux=taux, journal=lot)
    r_un = import_csv.importer(contenu, "banque-demo", PaiementParPaiement(modele_m5), seuils, taux=taux,
                               journal=un_par_un)
    assert lot == un_par_un
    assert r_lot == r_un
    assert len({d for _, _, d in lot}) > 1  # le fichier produit bien plusieurs décisions différentes


def test_scores_lot_applique_le_detecteur_d_anomalie(modele_m5):
    import numpy as np

    from ml.modele import ModeleFraudGuard

    class Detecteur:
        seuil = 0.5

        def score(self, x):
            return np.where(x["montant"].to_numpy() > 100, 0.99, 0.1)

    modele = ModeleFraudGuard(modele_m5.booster, "v", anomalie=Detecteur(), utiliser_anomalie=True,
                              seuils_recommandes={"seuil_3ds": 0.3, "seuil_refus": 0.9})
    espion = Espion()
    import_csv.importer(_fichier_varie(20), "banque-demo", espion, SEUILS)  # récupère les profils envoyés
    valeurs = [v["features"] for v in espion.vus]
    attendu = [modele.evaluer(None, {"features": v})[0] for v in valeurs]
    assert modele.scores_lot(valeurs).tolist() == attendu
