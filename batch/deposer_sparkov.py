"""Dépose le jeu Sparkov brut dans le Data Lake : s3://<bucket>/raw/sparkov/ (M3-01).

Les CSV sont déposés tels quels (couche raw). Pour chaque fichier, le script vérifie
qu'il est au format Sparkov, calcule sa taille, son empreinte SHA-256 et son nombre de
transactions, puis tient à jour raw/sparkov/_manifest.json. Relancer le script ne
redépose pas un fichier identique. Mode d'emploi : batch/README.md.
"""

import argparse
import csv
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from batch.s3 import CODES_ABSENT, assurer_bucket, client, code_erreur, config
from ingestion.transform import COLONNES_REQUISES

PREFIXE = "raw/sparkov/"
MANIFESTE = PREFIXE + "_manifest.json"
COLONNES_SPARKOV = (*COLONNES_REQUISES, "is_fraud")
FICHIERS_PAR_DEFAUT = ("data/fraudTrain.csv", "data/fraudTest.csv")


def colonnes_manquantes(chemin: Path) -> list[str]:
    """Colonnes Sparkov absentes de la première ligne du fichier."""
    with open(chemin, newline="", encoding="utf-8-sig") as f:
        entetes = [c.strip() for c in next(csv.reader(f), [])]
    return [c for c in COLONNES_SPARKOV if c not in entetes]


def empreinte(chemin: Path) -> dict:
    """Taille, SHA-256 et nombre de transactions (lignes hors en-tête), sans tout charger."""
    sha, taille, lignes, dernier = hashlib.sha256(), 0, 0, b"\n"
    with open(chemin, "rb") as f:
        while bloc := f.read(1 << 20):
            sha.update(bloc)
            taille += len(bloc)
            lignes += bloc.count(b"\n")
            dernier = bloc[-1:]
    if taille and dernier != b"\n":
        lignes += 1  # dernière ligne sans retour à la ligne
    return {"taille_octets": taille, "sha256": sha.hexdigest(), "transactions": max(lignes - 1, 0)}


def cle_s3(chemin: Path) -> str:
    return PREFIXE + chemin.name


def deja_depose(s3, bucket: str, cle: str, infos: dict) -> bool:
    """True si l'objet existe déjà avec la même taille et la même empreinte."""
    try:
        tete = s3.head_object(Bucket=bucket, Key=cle)
    except Exception as e:
        if code_erreur(e) in CODES_ABSENT:
            return False
        raise
    meta = {k.lower(): v for k, v in (tete.get("Metadata") or {}).items()}
    return tete.get("ContentLength") == infos["taille_octets"] and meta.get("sha256") == infos["sha256"]


def lire_manifeste(s3, bucket: str) -> dict:
    try:
        corps = s3.get_object(Bucket=bucket, Key=MANIFESTE)["Body"].read()
    except Exception as e:
        if code_erreur(e) in CODES_ABSENT:
            return {"fichiers": {}}
        raise
    return json.loads(corps)


def fusionner(manifeste: dict, nom: str, cle: str, infos: dict, quand: str) -> dict:
    """Ajoute ou remplace la ligne d'un fichier dans le manifeste."""
    fichiers = dict(manifeste.get("fichiers", {}))
    fichiers[nom] = {"cle": cle, **infos, "depose_le": quand}
    return {"source": "Sparkov (Kaggle kartik2112/fraud-detection)", "fichiers": fichiers}


def deposer(s3, bucket: str, chemins: list[Path]) -> list[str]:
    """Dépose les fichiers et met à jour le manifeste. Renvoie un compte rendu par fichier."""
    assurer_bucket(s3, bucket)
    manifeste = lire_manifeste(s3, bucket)
    compte_rendu = []
    for chemin in chemins:
        manquantes = colonnes_manquantes(chemin)
        if manquantes:
            raise ValueError(f"{chemin.name} n'est pas au format Sparkov (colonnes manquantes : {', '.join(manquantes)})")
        infos = empreinte(chemin)
        cle = cle_s3(chemin)
        if deja_depose(s3, bucket, cle, infos):
            compte_rendu.append(f"{chemin.name} : déjà présent et identique, rien à faire")
        else:
            s3.upload_file(
                str(chemin),
                bucket,
                cle,
                ExtraArgs={"Metadata": {"sha256": infos["sha256"], "transactions": str(infos["transactions"])}},
            )
            compte_rendu.append(f"{chemin.name} : déposé ({infos['transactions']} transactions)")
        manifeste = fusionner(manifeste, chemin.name, cle, infos, datetime.now(UTC).isoformat(timespec="seconds"))
    s3.put_object(
        Bucket=bucket,
        Key=MANIFESTE,
        Body=json.dumps(manifeste, ensure_ascii=False, indent=2).encode(),
        ContentType="application/json",
    )
    return compte_rendu


def verifier(s3, bucket: str) -> list[str]:
    """Relit raw/sparkov/ : chaque fichier du manifeste existe, a la bonne taille et se lit."""
    manifeste = lire_manifeste(s3, bucket)
    if not manifeste["fichiers"]:
        return ["Aucun fichier dans raw/sparkov/ : lance d'abord le dépôt."]
    lignes = []
    for nom, infos in sorted(manifeste["fichiers"].items()):
        tete = s3.head_object(Bucket=bucket, Key=infos["cle"])
        debut = s3.get_object(Bucket=bucket, Key=infos["cle"], Range="bytes=0-4095")["Body"].read()
        entetes = debut.decode("utf-8-sig", errors="replace").splitlines()[0].split(",")
        ok = tete["ContentLength"] == infos["taille_octets"] and "is_fraud" in entetes
        etat = "OK" if ok else "PROBLÈME"
        lignes.append(f"{etat} {nom} : {infos['transactions']} transactions, {tete['ContentLength']} octets")
    return lignes


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Dépose Sparkov dans s3://<bucket>/raw/sparkov/")
    p.add_argument("csv", nargs="*", default=list(FICHIERS_PAR_DEFAUT), help="fichiers Sparkov (défaut : data/)")
    p.add_argument("--verifier", action="store_true", help="relit ce qui est déjà dans S3, sans rien déposer")
    args = p.parse_args(argv)

    try:
        cfg = config()
    except ValueError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    s3 = client(cfg)

    if args.verifier:
        lignes = verifier(s3, cfg["bucket"])
        print("\n".join(lignes))
        return 0 if all(ligne.startswith("OK") for ligne in lignes) else 1

    chemins = [Path(c) for c in args.csv]
    absents = [str(c) for c in chemins if not c.is_file()]
    if absents:
        print(f"Erreur : fichier introuvable : {', '.join(absents)}", file=sys.stderr)
        print("Télécharge Sparkov sur Kaggle (kartik2112/fraud-detection) et mets les CSV dans data/.", file=sys.stderr)
        return 1
    try:
        for ligne in deposer(s3, cfg["bucket"], chemins):
            print(ligne)
    except ValueError as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 1
    print(f"Terminé : s3://{cfg['bucket']}/{PREFIXE} (manifeste : {MANIFESTE})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
