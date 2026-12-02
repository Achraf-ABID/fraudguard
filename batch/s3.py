"""Accès au stockage S3 du Data Lake (M3).

En local, le S3 est SeaweedFS (deploy/compose). Le code parle le langage S3 standard :
passer à un autre S3 (AWS, cluster) ne demande que de changer S3_ENDPOINT dans .env.

Variables lues dans .env : S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY, S3_BUCKET.
"""

import os

from ingestion.simulator import charger_env

CODES_ABSENT = {"404", "NoSuchKey", "NotFound", "NoSuchBucket"}


def config() -> dict:
    """Lit la configuration S3 (fichier .env puis variables d'environnement)."""
    charger_env()
    cfg = {
        "endpoint": os.getenv("S3_ENDPOINT", "http://localhost:8333"),
        "access_key": os.getenv("S3_ACCESS_KEY", ""),
        "secret_key": os.getenv("S3_SECRET_KEY", ""),
        "bucket": os.getenv("S3_BUCKET", "fraudguard"),
    }
    if not cfg["access_key"] or not cfg["secret_key"]:
        raise ValueError("S3_ACCESS_KEY et S3_SECRET_KEY doivent être remplis dans .env")
    return cfg


def client(cfg: dict):
    """Client S3 (boto3) vers l'adresse configurée."""
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=cfg["endpoint"],
        aws_access_key_id=cfg["access_key"],
        aws_secret_access_key=cfg["secret_key"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
    )


def code_erreur(erreur: Exception) -> str:
    """Code d'une erreur S3 (« 404 », « NoSuchKey »…), ou chaîne vide."""
    reponse = getattr(erreur, "response", None) or {}
    return str(reponse.get("Error", {}).get("Code", ""))


def assurer_bucket(s3, bucket: str) -> bool:
    """Crée le bucket s'il n'existe pas. Renvoie True s'il vient d'être créé."""
    try:
        s3.head_bucket(Bucket=bucket)
        return False
    except Exception as e:
        if code_erreur(e) not in CODES_ABSENT:
            raise
    s3.create_bucket(Bucket=bucket)
    return True
