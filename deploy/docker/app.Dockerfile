# Image « fraudguard-app » : le site Streamlit (M4), branché sur l'API (FRAUDGUARD_DEMO=0)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FRAUDGUARD_DEMO=0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app
COPY app/requirements.txt app/requirements.txt
RUN pip install -r app/requirements.txt

# Le site réutilise des modules du dépôt (scénarios M5-06, validation d'import M1-06, métriques M5)
COPY app/ app/
COPY ml/*.py ml/
COPY ingestion/ ingestion/
COPY contracts/ contracts/
# La page Guide de test (M4-15) affiche ce fichier (exception à docs/ dans .dockerignore)
COPY docs/guide-de-test.md docs/guide-de-test.md

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin fraudguard
USER 10001
EXPOSE 8501
CMD ["python", "-m", "streamlit", "run", "app/main.py", "--server.port=8501", "--server.address=0.0.0.0"]
