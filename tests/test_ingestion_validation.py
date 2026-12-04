"""Tests de la validation des CSV importés (M1-06)."""

from ingestion.validation import MAX_ERREURS, valider_csv

ENTETE = (
    ",trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
    "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud"
)
LIGNE = (
    '0,2019-01-01 00:00:18,2703186189652095,"fraud_Rippin, Kub and Mann",misc_net,4.97,Jennifer,Banks,F,'
    '561 Perry Cove,Moravian Falls,NC,28654,36.0788,-81.1781,3495,"Psychologist, counselling",1988-03-09,'
    "0b242abb623afc578575680df30655b9,1325376018,36.011293,-82.048315,0"
)


def fichier(*lignes, entete=ENTETE):
    return "\n".join([entete, *lignes]) + "\n"


def test_fichier_valide():
    r = valider_csv(fichier(LIGNE, LIGNE))
    assert r.valide
    assert r.lignes == 2
    assert r.a_etiquette
    assert "2 transactions" in r.resume()


def test_bytes_utf8_avec_bom():
    assert valider_csv(("﻿" + fichier(LIGNE)).encode("utf-8")).valide


def test_sans_is_fraud_reste_valide():
    entete = ENTETE.rsplit(",", 1)[0]
    ligne = LIGNE.rsplit(",", 1)[0]
    r = valider_csv(fichier(ligne, entete=entete))
    assert r.valide
    assert not r.a_etiquette


def test_fichier_vide():
    r = valider_csv(b"")
    assert not r.valide
    assert "vide" in r.erreurs[0]


def test_pas_utf8():
    r = valider_csv("é".encode("latin-1"))
    assert "UTF-8" in r.erreurs[0]


def test_colonne_manquante():
    r = valider_csv(fichier(LIGNE, entete=ENTETE.replace(",amt,", ",montant,")))
    assert not r.valide
    assert "amt" in r.erreurs[0]


def test_seulement_entetes():
    r = valider_csv(fichier())
    assert "aucune transaction" in r.erreurs[0]


def test_montant_invalide_avec_numero_de_ligne():
    r = valider_csv(fichier(LIGNE, LIGNE.replace(",4.97,", ",abc,")))
    assert not r.valide
    assert r.erreurs == ["Ligne 3 : montant « abc » invalide (nombre positif attendu)."]


def test_date_carte_et_etiquette_invalides():
    mauvaise = LIGNE.replace("2019-01-01 00:00:18", "01/01/2019").replace("2703186189652095", "12ab")
    mauvaise = mauvaise[:-1] + "2"
    erreurs = " ".join(valider_csv(fichier(mauvaise)).erreurs)
    assert "date" in erreurs
    assert "carte" in erreurs
    assert "is_fraud" in erreurs


def test_latitude_hors_limites():
    r = valider_csv(fichier(LIGNE.replace(",36.0788,", ",136.0788,")))
    assert any("lat" in e for e in r.erreurs)


def test_ligne_trop_courte():
    r = valider_csv(fichier("0,2019-01-01 00:00:18,123"))
    assert "valeurs manquantes" in r.erreurs[0]


def test_categorie_inconnue_est_un_avertissement():
    r = valider_csv(fichier(LIGNE.replace(",misc_net,", ",casino,")))
    assert r.valide
    assert "casino" in r.avertissements[0]


def test_limite_de_lignes():
    r = valider_csv(fichier(LIGNE, LIGNE, LIGNE), max_lignes=2)
    assert "Trop de lignes" in r.erreurs[-1]


def test_arret_apres_trop_d_erreurs():
    r = valider_csv(fichier(*[LIGNE.replace(",4.97,", ",x,")] * 50))
    assert len(r.erreurs) == MAX_ERREURS + 1
    assert "arrêtée" in r.erreurs[-1]


def test_cartes_maestro_a_11_chiffres_de_sparkov_acceptees():
    # fraudTest.csv contient des numéros à 11 chiffres : un vrai fichier Sparkov doit passer (M5-07)
    assert valider_csv(fichier(LIGNE.replace("2703186189652095", "60416207185"))).valide
    assert not valider_csv(fichier(LIGNE.replace("2703186189652095", "6041620718"))).valide  # 10 chiffres
