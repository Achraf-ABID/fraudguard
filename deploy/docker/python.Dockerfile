# Image « fraudguard-python » : l'API et les services Python qui tournent en continu
#   API              uvicorn api.main:app            (commande par défaut)
#   consommateurs    python -m api.consumer · python -m alerts.consumer · python -m ingestion.cartes_redis
#   amorçage Redis   python -m api.amorcer_redis --cartes
# Construite par .github/workflows/deploiement.yml ; contexte = racine du dépôt.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MLFLOW_DISABLE_AGENT_HINT=1

# libgomp1 : LightGBM
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY api/requirements.txt api/requirements.txt
COPY alerts/requirements.txt alerts/requirements.txt
COPY ingestion/requirements.txt ingestion/requirements.txt
RUN pip install -r api/requirements.txt -r alerts/requirements.txt -r ingestion/requirements.txt

# Seulement le code exécuté (pas les données, ni les notebooks, ni les tests)
COPY contracts/ contracts/
COPY api/ api/
COPY ml/*.py ml/
COPY ingestion/ ingestion/
COPY alerts/ alerts/
COPY oltp/ oltp/

# Utilisateur sans droits (uid fixe : runAsNonRoot côté Kubernetes)
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin fraudguard
USER 10001
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
