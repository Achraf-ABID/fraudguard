"""Tests M2-05 : état des cartes dans Redis (docs/redis_keys.md).

Avec fakeredis par défaut ; sur un vrai Redis si FG_TEST_REDIS_URL est défini (CI). La base est vidée.

Le test central vérifie H8 : les features calculées par l'API à partir de Redis sont
exactement celles du calcul hors ligne de M5 (ml.features.calculer_features).
"""

import json
import os
import random

import fakeredis
import pandas as pd
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from api import redis_etat
from api.amorcer_redis import charger_fiches, derniers_30_jours
from api.cartes import EtatCartesMemoire, EtatIndisponible, membre
from api.decision import decider, features_en_ligne, seuils_par_defaut
from api.redis_etat import EtatCartesRedis, cle_carte, cle_taux, cle_tx
from api.regles import ModeleRegles
from api.schemas import Transaction
from ml.features import (
    FEATURES,
    FEATURES_BATCH,
    calculer_features,
    ecart_en_ligne_hors_ligne,
)

T0 = 1_557_000_000_000  # mai 2019, comme Sparkov
MIN = 60_000


def tx(i, card="A", t=T0, montant=20.0, cat="grocery_pos", com="M1") -> Transaction:
    return Transaction(transaction_id=f"t{i:04d}", card_id=card, event_time=t, amount=montant, category=cat,
                       merchant=com, merch_lat=0.0, merch_long=0.0, distance_km=50.0, city_pop=1000)


def client_redis():
    if os.getenv("FG_TEST_REDIS_URL"):
        import redis

        r = redis.Redis.from_url(os.environ["FG_TEST_REDIS_URL"])
        r.flushdb()
        return r
    return fakeredis.FakeRedis()


@pytest.fixture
def etat():
    return EtatCartesRedis(client_redis())


# --- Clés ------------------------------------------------------------------------------

def test_cles():
    assert cle_carte("banque-demo", "abc") == "banque-demo:carte:abc"
    assert cle_tx("banque-demo", "abc") == "banque-demo:carte:abc:tx"
    assert cle_taux("banque-demo", "commercant") == "banque-demo:taux:commercant"


@pytest.mark.parametrize("tenant,card", [("Banque", "a"), ("banque:x", "a"), ("", "a"), ("b", "a:b"), ("b", "x" * 129),
                                         ("b", "")])
def test_cles_refusees(tenant, card):
    with pytest.raises(ValueError):
        cle_carte(tenant, card)


def test_membre_compact_et_trie():
    m = membre(tx(1, montant=4.97, com="fraud_Rippin, Kub"))
    assert m == '{"c":"grocery_pos","id":"t0001","k":"fraud_Rippin, Kub","m":4.97}'
    assert json.loads(m)["id"] == "t0001"


# --- Lecture / écriture ----------------------------------------------------------------

def test_historique_point_in_time_et_rejeu(etat):
    for i, t in enumerate([T0, T0 + MIN, T0 + 2 * MIN]):
        etat.enregistrer("b", tx(i, t=t))
    etat.enregistrer("b", tx(1, t=T0 + MIN))  # rejeu Kafka : pas de doublon
    assert etat.r.zcard(cle_tx("b", "A")) == 3
    # le paiement t0001 ne se voit pas lui-même, même rejoué
    assert len(etat.contexte("b", tx(1, t=T0 + MIN))["historique"]) == 1
    # même milliseconde : seul le transaction_id plus petit compte
    assert len(etat.contexte("b", tx(0, t=T0 + 2 * MIN))["historique"]) == 2
    assert len(etat.contexte("b", tx(9, t=T0 + 2 * MIN))["historique"]) == 3


def test_nettoyage_30_jours_et_duree_de_vie(etat):
    etat.enregistrer("b", tx(1, t=T0))
    etat.enregistrer("b", tx(2, t=T0 + 30 * 1440 * MIN))  # 30 jours pile après : le 1er sort
    assert etat.r.zcard(cle_tx("b", "A")) == 1
    assert 0 < etat.r.ttl(cle_tx("b", "A")) <= 31 * 86400
    # un paiement en retard ne retire rien d'utile
    etat.enregistrer("b", tx(3, t=T0 + 10 * 1440 * MIN))
    assert etat.r.zcard(cle_tx("b", "A")) == 2


def test_garde_fou_1000_paiements(etat, monkeypatch):
    monkeypatch.setattr(redis_etat, "MAX_PAIEMENTS", 5)
    for i in range(8):
        etat.enregistrer("b", tx(i, t=T0 + i * MIN))
    assert etat.r.zcard(cle_tx("b", "A")) == 5
    assert etat.contexte("b", tx(99, t=T0 + 9 * MIN))["historique"][0][0] == pd.Timestamp(T0 + 3 * MIN, unit="ms")


def test_isolation_par_banque(etat):
    etat.definir("banque-a", "A", statut="bloquee")
    etat.enregistrer("banque-a", tx(1))
    ctx = etat.contexte("banque-b", tx(2, t=T0 + MIN))
    assert ctx["fiche"] is None and ctx["historique"] == []


def test_fiche_et_taux(etat):
    etat.definir("b", "A", statut="active", tranche_age="50-59")
    etat.definir_taux("b", "commercant", {"M1": 0.02, "M2": 0.001})
    etat.definir_taux("b", "categorie", {"grocery_pos": 0.004})
    ctx = etat.contexte("b", tx(1))
    assert ctx["fiche"]["tranche_age"] == "50-59" and "modifie_le" in ctx["fiche"]
    assert (ctx["taux_commercant"], ctx["taux_categorie"]) == (0.02, 0.004)
    etat.definir_taux("b", "commercant", {"M2": 0.003})  # remplacement en bloc : M1 disparaît
    assert etat.contexte("b", tx(1))["taux_commercant"] is None
    assert not etat.r.exists(cle_taux("b", "commercant") + ":nouveau")


def test_profil_affiche(etat):
    assert etat.profil("b", "A") is None
    etat.definir("b", "A", tranche_age="30-39")
    for i, (t, m) in enumerate([(T0, 10.0), (T0 + 23 * 60 * MIN, 30.0), (T0 + 24 * 60 * MIN, 50.0)]):
        etat.enregistrer("b", tx(i, t=t, montant=m))
    p = etat.profil("b", "A")
    assert p["nb_tx_1h"] == 1 and p["nb_tx_24h"] == 2 and p["montant_moyen_30j"] == 30.0
    assert p["derniere_tx"] == pd.Timestamp(T0 + 24 * 60 * MIN, unit="ms").strftime("%Y-%m-%dT%H:%M:%SZ")
    assert p["statut"] == "active" and p["tranche_age"] == "30-39"


# --- Décision ---------------------------------------------------------------------------

def test_decider_avec_redis(etat):
    seuils, modele = seuils_par_defaut(), ModeleRegles()
    premiere = decider(tx(1), "b", etat, modele, seuils)
    assert premiere["raisons"][-1]["feature"] == "carte_sans_historique" and "contexte_carte" not in premiere
    deuxieme = decider(tx(2, t=T0 + 10 * MIN), "b", etat, modele, seuils)
    assert deuxieme["contexte_carte"] == {"statut": "active", "nb_tx_1h": 1, "nb_tx_24h": 1, "montant_moyen_30j": 20.0}
    etat.definir("b", "A", statut="bloquee")
    bloquee = decider(tx(3, t=T0 + 20 * MIN), "b", etat, modele, seuils)
    assert bloquee["decision"] == "refuser" and bloquee["contexte_carte"]["statut"] == "bloquee"
    assert etat.r.zcard(cle_tx("b", "A")) == 3  # la tentative sur carte bloquée est gardée


def test_panne_redis_devient_etat_indisponible():
    class Panne(fakeredis.FakeRedis):
        def pipeline(self, *a, **k):
            raise RedisConnectionError("refusé")

        def ping(self, *a, **k):
            raise RedisConnectionError("refusé")

    etat = EtatCartesRedis(Panne())
    with pytest.raises(EtatIndisponible):
        etat.contexte("b", tx(1))
    assert etat.ping() is False


def test_score_503_si_redis_tombe(monkeypatch):
    from fastapi.testclient import TestClient
    from test_api_score import KEY, jeton

    from api import auth
    from api.main import app

    class Panne:
        def contexte(self, *a):
            raise EtatIndisponible("Redis indisponible")

        def ping(self):
            return False

    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    monkeypatch.setattr(app.state, "cartes", Panne())
    c = TestClient(app)
    corps = tx(1).model_dump()
    r = c.post("/score", json=corps, headers={"Authorization": f"Bearer {jeton()}"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "service_indisponible"
    assert c.get("/health").json()["dependances"]["redis"] == "indisponible"


# --- H8 : mêmes features en ligne (Redis) et hors ligne (ml.features) -------------------------

def jeu(n=600, graine=7) -> list[Transaction]:
    rnd = random.Random(graine)
    cats = ["grocery_pos", "shopping_net", "misc_net", "gas_transport"]
    lignes, t = [], T0
    for i in range(n):
        t += rnd.choice([0, 1000, 5 * MIN, 50 * MIN, 9 * 60 * MIN, 3 * 1440 * MIN])  # 0 : même instant
        lignes.append(tx(i, card=rnd.choice("ABCDE"), t=t, montant=round(rnd.uniform(1, 900), 2),
                         cat=rnd.choice(cats), com=f"M{rnd.randint(1, 12)}"))
    return lignes


@pytest.mark.parametrize("stockage", ["redis", "memoire"])
def test_h8_features_en_ligne_egales_au_hors_ligne(stockage):
    txs = jeu()
    etat = EtatCartesRedis(client_redis()) if stockage == "redis" else EtatCartesMemoire()
    for c in "ABCDE":
        etat.definir("b", c, tranche_age="40-49")

    en_ligne = {}
    for t in sorted(txs, key=lambda x: (x.event_time, x.transaction_id)):  # ordre du topic pour une carte
        en_ligne[t.transaction_id] = features_en_ligne(t, etat.contexte("b", t))
        etat.enregistrer("b", t)

    df = pd.DataFrame([{**t.model_dump(), "event_time": pd.Timestamp(t.event_time, unit="ms"), "is_fraud": 0,
                        "tranche_age": "40-49"} for t in txs])
    hors_ligne = calculer_features(df)
    en_ligne = pd.DataFrame([en_ligne[i] for i in df["transaction_id"]], index=df.index)[list(FEATURES)]
    en_ligne["categorie"] = en_ligne["categorie"].astype(str)
    ecarts = ecart_en_ligne_hors_ligne(hors_ligne, en_ligne)
    # 21 et 22 (taux) viennent du batch Gold de la nuit, poussé dans Redis : H8 côté M3, pas ici
    ecarts = ecarts.drop(list(FEATURES_BATCH))
    assert len(ecarts) == 20 and (ecarts == 0).all(), ecarts[ecarts > 0]


def test_ms_et_non_nanosecondes(etat):
    """Piège : pd.Timestamp(ms) lirait des nanosecondes (1970)."""
    ctx = etat.contexte("b", tx(1))
    valeurs = features_en_ligne(tx(1, t=T0), ctx)
    assert valeurs["heure"] == pd.Timestamp(T0, unit="ms").hour


# --- Amorçage -------------------------------------------------------------------------------

def test_amorcage(etat):
    charger_fiches(etat, [{"tenant_id": "b", "card_id": "A", "statut": "bloquee", "tranche_age": "30-39"}])
    assert etat.contexte("b", tx(1))["fiche"]["statut"] == "bloquee"
    jour = 1440 * MIN
    txs = [tx(i, t=T0 + i * 10 * jour) for i in range(6)] + [tx(9, card="B", t=T0)]  # A : 0 à 50 jours
    gardes = derniers_30_jours(txs)
    assert [t.transaction_id for t in gardes if t.card_id == "A"] == ["t0003", "t0004", "t0005"]
    assert etat.enregistrer_lot("b", gardes) == 4
    assert etat.r.zcard(cle_tx("b", "A")) == 3 and etat.r.zcard(cle_tx("b", "B")) == 1


def test_le_modele_recoit_historique_et_features():
    """Le modèle de M5 (ml.modele) recalcule ses features depuis profil['historique'] : il doit le recevoir."""
    from ml.features import ProfilCarte

    recus = []

    class Espion(ModeleRegles):
        def evaluer(self, tx, profil):
            recus.append(profil)
            return super().evaluer(tx, profil)

    etat = EtatCartesMemoire()
    etat.definir("b", "A", tranche_age="50-59")
    etat.definir_taux("b", "commercant", {"M1": 0.03})
    for i in range(3):
        decider(tx(i, t=T0 + i * 10 * MIN), "b", etat, Espion(), seuils_par_defaut())
    premier, dernier = recus[0], recus[-1]
    assert premier["historique"] == [] and premier["tranche_age"] == "50-59"  # carte sans passé : profil quand même
    assert len(dernier["historique"]) == 2 and dernier["taux_fraude_commercant"] == 0.03
    # le même calcul que ml.modele.ModeleFraudGuard.features() donne les mêmes valeurs
    historique = [(pd.Timestamp(p["event_time"]), p["montant"], p["categorie"], p["commercant"])
                  for p in dernier["historique"]]
    t = tx(2, t=T0 + 20 * MIN)
    recalcul = ProfilCarte(historique).features(
        {**t.model_dump(), "event_time": pd.Timestamp(t.event_time, unit="ms")}, tranche_age="50-59",
        taux_commercant=0.03, taux_categorie=None)
    assert recalcul == dernier["features"]


def test_lire_taux_toute_la_table():
    etat = EtatCartesRedis(fakeredis.FakeRedis())
    etat.definir_taux("banque-demo", "commercant", {"m1": 0.01, "m2": 0.25})
    assert etat.lire_taux("banque-demo", "commercant") == {"m1": 0.01, "m2": 0.25}
    assert etat.lire_taux("banque-demo", "categorie") == {}
