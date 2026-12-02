"""Tests du dépôt de Sparkov dans raw/ (M3-01), avec un faux S3 en mémoire (pas de réseau)."""

import io
import json
from typing import ClassVar

import pytest

from batch.deposer_sparkov import (
    MANIFESTE,
    colonnes_manquantes,
    deposer,
    empreinte,
    fusionner,
    verifier,
)
from batch.s3 import assurer_bucket

ENTETE = (
    ",trans_date_trans_time,cc_num,merchant,category,amt,first,last,gender,street,city,state,zip,"
    "lat,long,city_pop,job,dob,trans_num,unix_time,merch_lat,merch_long,is_fraud\n"
)
LIGNE = (
    '0,2019-01-01 00:00:18,2703186189652095,"fraud_Rippin, Kub and Mann",misc_net,4.97,Jennifer,Banks,F,'
    '561 Perry Cove,Moravian Falls,NC,28654,36.0788,-81.1781,3495,"Psychologist, counselling",1988-03-09,'
    "0b242abb623afc578575680df30655b9,1325376018,36.011293,-82.048315,0\n"
)


class Absent(Exception):
    response: ClassVar[dict] = {"Error": {"Code": "404"}}


class FauxS3:
    """Imite les quelques appels S3 utilisés par le script."""

    def __init__(self):
        self.buckets, self.objets, self.envois = set(), {}, 0

    def head_bucket(self, Bucket):
        if Bucket not in self.buckets:
            raise Absent()

    def create_bucket(self, Bucket):
        self.buckets.add(Bucket)

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objets:
            raise Absent()
        corps, meta = self.objets[(Bucket, Key)]
        return {"ContentLength": len(corps), "Metadata": meta}

    def get_object(self, Bucket, Key, Range=None):
        if (Bucket, Key) not in self.objets:
            raise Absent()
        corps = self.objets[(Bucket, Key)][0]
        if Range:
            debut, fin = Range.removeprefix("bytes=").split("-")
            corps = corps[int(debut) : int(fin) + 1]
        return {"Body": io.BytesIO(corps)}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objets[(Bucket, Key)] = (Body, {})

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        self.envois += 1
        with open(Filename, "rb") as f:
            self.objets[(Bucket, Key)] = (f.read(), dict((ExtraArgs or {}).get("Metadata", {})))


@pytest.fixture
def train(tmp_path):
    chemin = tmp_path / "fraudTrain.csv"
    chemin.write_text(ENTETE + LIGNE * 3, encoding="utf-8")
    return chemin


def test_entete_sparkov(train, tmp_path):
    assert colonnes_manquantes(train) == []
    mauvais = tmp_path / "autre.csv"
    mauvais.write_text("a,b\n1,2\n", encoding="utf-8")
    assert "amt" in colonnes_manquantes(mauvais)
    assert "is_fraud" in colonnes_manquantes(mauvais)


def test_empreinte(train, tmp_path):
    infos = empreinte(train)
    assert infos["transactions"] == 3
    assert infos["taille_octets"] == train.stat().st_size
    assert len(infos["sha256"]) == 64
    sans_fin = tmp_path / "sans_fin.csv"
    sans_fin.write_text(ENTETE + LIGNE + LIGNE.rstrip("\n"), encoding="utf-8")
    assert empreinte(sans_fin)["transactions"] == 2


def test_assurer_bucket_cree_une_seule_fois():
    s3 = FauxS3()
    assert assurer_bucket(s3, "fraudguard") is True
    assert assurer_bucket(s3, "fraudguard") is False


def test_depot_puis_relance_sans_doublon(train):
    s3 = FauxS3()
    premier = deposer(s3, "fraudguard", [train])
    assert "déposé (3 transactions)" in premier[0]
    assert ("fraudguard", "raw/sparkov/fraudTrain.csv") in s3.objets
    second = deposer(s3, "fraudguard", [train])
    assert "déjà présent" in second[0]
    assert s3.envois == 1


def test_fichier_modifie_est_redepose(train):
    s3 = FauxS3()
    deposer(s3, "fraudguard", [train])
    train.write_text(ENTETE + LIGNE * 5, encoding="utf-8")
    assert "5 transactions" in deposer(s3, "fraudguard", [train])[0]
    assert s3.envois == 2


def test_manifeste(train):
    s3 = FauxS3()
    deposer(s3, "fraudguard", [train])
    manifeste = json.loads(s3.objets[("fraudguard", MANIFESTE)][0])
    ligne = manifeste["fichiers"]["fraudTrain.csv"]
    assert ligne["cle"] == "raw/sparkov/fraudTrain.csv"
    assert ligne["transactions"] == 3
    assert ligne["sha256"] == empreinte(train)["sha256"]


def test_fusionner_garde_les_autres_fichiers():
    m = fusionner({"fichiers": {"a.csv": {"cle": "raw/sparkov/a.csv"}}}, "b.csv", "raw/sparkov/b.csv", {}, "2026-12-02")
    assert set(m["fichiers"]) == {"a.csv", "b.csv"}


def test_refuse_un_fichier_qui_n_est_pas_sparkov(tmp_path):
    mauvais = tmp_path / "autre.csv"
    mauvais.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="format Sparkov"):
        deposer(FauxS3(), "fraudguard", [mauvais])


def test_verifier(train):
    s3 = FauxS3()
    s3.create_bucket("fraudguard")
    assert "Aucun fichier" in verifier(s3, "fraudguard")[0]
    deposer(s3, "fraudguard", [train])
    assert verifier(s3, "fraudguard") == [f"OK fraudTrain.csv : 3 transactions, {train.stat().st_size} octets"]
