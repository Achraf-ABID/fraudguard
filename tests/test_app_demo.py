"""Tests du mode démo du site (M4) : il doit se comporter comme l'API décrite dans docs/api.md."""

import json
from pathlib import Path

import pytest

from app.client import ApiError
from app.demo import DemoApi
from app.ui import carte_courte, date_iso, date_ms, montant, pourcentage

SCHEMA_ALERTE = Path(__file__).resolve().parents[1] / "contracts" / "alert.schema.json"


def un_client(api):
    return next(iter(api._clients))


def test_droits_par_role():
    with pytest.raises(ApiError) as e:
        DemoApi("testeur").traiter_alerte("a-1", "confirmee")
    assert e.value.status == 403
    with pytest.raises(ApiError):
        DemoApi("analyste").seuils()
    with pytest.raises(ApiError):
        DemoApi("admin").chercher_clients("ly")  # admin : aucune donnée client
    assert DemoApi("admin").stats_today()["transactions"] >= 0


def test_masquage_selon_le_role():
    testeur, analyste, superviseur = (DemoApi(r).fiche_client(101, motif="a-1") for r in
                                      ("testeur", "analyste", "superviseur"))
    assert testeur["identite"]["adresse"] is None
    assert testeur["identite"]["nom"].endswith("***")
    assert analyste["identite"]["date_naissance"].endswith("ans")
    assert analyste["identite"]["metier"] is None
    assert superviseur["identite"]["metier"]
    assert not superviseur["identite"]["nom"].endswith("***")


def test_motif_obligatoire_pour_l_analyste():
    with pytest.raises(ApiError) as e:
        DemoApi("analyste").fiche_client(101)
    assert e.value.status == 400
    DemoApi("superviseur").fiche_client(101)  # recommandé seulement


def test_consultation_tracee_dans_l_audit():
    api = DemoApi("superviseur")
    api.fiche_client(101, motif="a-9")
    ligne = api.audit()["items"][0]
    assert (ligne["action"], ligne["client_id"], ligne["motif"]) == ("lecture_fiche", 101, "a-9")


def test_traiter_une_alerte_deux_fois():
    api = DemoApi("analyste")
    alerte = api.alertes()["items"][0]
    traitee = api.traiter_alerte(alerte["alert_id"], "fausse_alerte", "Client joint")
    assert traitee["statut"] == "fausse_alerte" and traitee["traitee_par"] == "analyste"
    with pytest.raises(ApiError) as e:
        api.traiter_alerte(alerte["alert_id"], "confirmee")
    assert e.value.status == 409


def test_carte_bloquee_refusee_ensuite():
    api = DemoApi("analyste")
    card_id = next(iter(api._cartes))
    api.bloquer_carte(card_id, motif="a-1")
    with pytest.raises(ApiError) as e:
        api.bloquer_carte(card_id, motif="a-1")
    assert e.value.status == 409
    tx = {"transaction_id": "t", "card_id": card_id, "event_time": 0, "amount": 5.0, "category": "grocery_pos",
          "merchant": "m", "merch_lat": 0, "merch_long": 0, "distance_km": 1.0, "city_pop": 1}
    r = DemoApi.score(api, tx)
    assert (r["decision"], r["score"], [x["feature"] for x in r["raisons"]]) == ("refuser", 1.0, ["carte_bloquee"])


def test_reponse_score_conforme():
    r = DemoApi("testeur").score({"transaction_id": "t", "card_id": "inconnue", "event_time": 0, "amount": 5000.0,
                                  "category": "shopping_net", "merchant": "m", "merch_lat": 0, "merch_long": 0,
                                  "distance_km": 900.0, "city_pop": 1})
    assert set(r) == {"transaction_id", "decision", "score", "seuils", "raisons", "model_version", "latence_ms"}
    assert r["decision"] in {"accepter", "3ds", "refuser"}
    assert len(r["raisons"]) == 3  # toujours 3 raisons, comme l'API
    assert r["raisons"][-1]["feature"] == "carte_sans_historique"


def test_seuils_incoherents():
    with pytest.raises(ApiError) as e:
        DemoApi("superviseur").regler_seuils(0.9, 0.5)
    assert e.value.status == 400


def test_alertes_demo_respectent_le_contrat():
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_ALERTE.read_text(encoding="utf-8")))
    api = DemoApi("analyste")
    alertes = list(api._alertes.values())  # documents stockés (MongoDB) : avec tenant_id
    assert alertes
    for a in alertes:
        assert not list(validator.iter_errors(a)), a["alert_id"]


def test_format_affichage():
    assert montant(1234.5) == "1 234.50 $"
    assert pourcentage(0.0052, 2) == "0.52 %"
    assert date_ms(1764510000000) == "30/11/2025 13:40"  # heure locale du porteur, sans conversion
    assert date_iso("2026-11-30T13:40:00Z") == "30/11/2026 14:40"
    assert carte_courte("9f2c41d0a7b3e5f6c8d9e0f1a2b3c4d5") == "9f2c41…c4d5"


def test_import_demo_meme_forme_que_l_api():
    pytest.importorskip("numpy")
    from tests.test_ingestion_validation import LIGNE, fichier

    r = DemoApi("testeur").importer("t.csv", fichier(LIGNE, LIGNE.replace(",4.97,", ",1200.00,")).encode())
    assert {"lignes", "rejetees", "decisions", "metriques", "avertissements", "model_version"} == set(r)
    assert {"matrice_confusion", "precision", "rappel", "montant_intercepte", "cout_total"} <= set(r["metriques"])


def test_import_demo_refuse_un_fichier_invalide():
    with pytest.raises(ApiError) as e:
        DemoApi("testeur").importer("t.csv", b"pas,un,fichier,sparkov\n1,2,3,4\n")
    assert e.value.status == 422


def test_masquage_demo_ferme_par_defaut():
    """Comme l'API (M2-09) : un rôle sans droit ne reçoit aucune donnée client, jamais une version complète."""
    for role in ("admin", "inconnu"):
        api = DemoApi("superviseur")
        api.role = role
        with pytest.raises(ApiError) as e:
            api._identite(api._client(101))
        assert e.value.status == 403


@pytest.mark.parametrize("role", ["testeur", "analyste", "superviseur"])
def test_masquage_demo_identique_a_l_api(role):
    """Même client, même rôle : la démo affiche exactement ce que renverrait api/masquage.py."""
    masquage = pytest.importorskip("api.masquage")
    demo = DemoApi(role)
    for client_id, c in list(demo._clients.items())[:5]:
        attendu = masquage.identite({**c, "tranche_age": demo._tranche_age(c)}, role)
        assert demo.fiche_client(client_id, motif="a-1")["identite"] == attendu


def test_champ_identite_masque_ou_absent():
    from app.ui import champ_identite

    assert champ_identite("Architecte", "metier", "superviseur") == "Architecte"
    assert champ_identite(None, "metier", "analyste") == "masqué"
    assert champ_identite(None, "metier", "superviseur") == "non renseigné"
    assert champ_identite(None, "adresse", "testeur") == "masqué"


def test_indicateurs_demo_memes_colonnes_que_l_entrepot():
    """Les indicateurs de la démo ont exactement les colonnes des tables de M3-10 (docs/datalake.md)."""
    from batch.gold import COLONNES

    r = DemoApi("analyste").indicateurs()
    for cle, table in (("jours", "indicateurs_jour"), ("categories", "indicateurs_categorie_jour"),
                       ("performance", "performance_modele_jour")):
        assert r[cle], cle
        assert all(set(ligne) == set(COLONNES[table]) for ligne in r[cle]), table


def test_indicateurs_demo_coherents():
    r = DemoApi("analyste").indicateurs()
    for j in r["jours"]:
        assert j["decisions_accepter"] + j["decisions_3ds"] + j["decisions_refuser"] == j["transactions"]
        assert 0 <= j["taux_3ds"] <= 1 and 0 <= j["taux_refus"] <= 1
    for p in r["performance"]:
        assert p["fraudes_bloquees"] + p["fraudes_manquees"] + p["fausses_alertes"] <= p["etiquetees"]
        assert p["precision"] is None or 0 <= p["precision"] <= 1


def test_indicateurs_ouverts_a_l_admin():
    assert DemoApi("admin").indicateurs()["jours"]


def test_audit_demo_comme_m2_10():
    """La démo trace les mêmes actions que l'API (docs/api.md § 1.6), avec objet et identifiant."""
    api = DemoApi("superviseur")
    nom = api._clients[101]["nom"]
    api.chercher_clients(nom)
    card_id = next(k for k, v in api._cartes.items() if v["client_id"] == 101)
    api.profil_carte(card_id)
    api.regler_seuils(0.4, 0.9)
    lignes = {x["action"]: x for x in api.audit()["items"]}
    assert lignes["recherche_client"]["objet"] == "recherche"
    assert nom not in str(lignes["recherche_client"])  # le texte cherché n'est jamais gardé
    assert (lignes["lecture_carte"]["objet"], lignes["lecture_carte"]["objet_id"],
            lignes["lecture_carte"]["client_id"]) == ("carte", card_id, 101)
    assert lignes["modification_seuils"]["objet"] == "seuils"
    assert "reglage_seuils" not in lignes


def test_pas_de_ligne_d_audit_pour_un_refus():
    api = DemoApi("testeur")
    with pytest.raises(ApiError):
        api.chercher_clients("x")  # 1 caractère : refusé
    assert all(x["action"] != "recherche_client" for x in DemoApi("superviseur").audit()["items"])
    assert not api._audit


def test_filtre_audit_couvre_toutes_les_actions():
    """Chaque action tracée (démo et docs/api.md) existe dans le filtre de la page Audit."""
    import re
    from pathlib import Path

    from app.ui import ACTIONS_AUDIT, action_audit

    traces = {"recherche_client", "lecture_fiche", "lecture_carte", "import_fichier", "blocage_carte",
              "traitement_alerte", "modification_seuils", "export_rgpd", "effacement_rgpd"}
    assert traces <= set(ACTIONS_AUDIT)
    doc = (Path(__file__).resolve().parents[1] / "docs" / "api.md").read_text(encoding="utf-8")
    section = doc[doc.index("### 1.6"):doc.index("### 1.7")]
    if "recherche_client" in section:  # docs/api.md à jour avec M2-10
        assert set(re.findall(r"^\| `([a-z_]+)`", section, flags=re.MULTILINE)) <= set(ACTIONS_AUDIT)
    assert action_audit("action_future") == "Action future"
