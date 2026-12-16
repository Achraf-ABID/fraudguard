"""Supervision Prometheus (M2-14) : latence, débit, décisions, retard Kafka.

Les tableaux Grafana (deploy/grafana/) lisent exactement ces noms : un nom changé ici
doit l'être aussi dans deploy/grafana/tableaux/*.json (vérifié par tests/test_supervision.py).

- API : GET /metrics sur le port de l'API, **refusé quand la requête passe par l'ingress**
  (Traefik ajoute toujours X-Forwarded-For) ; Prometheus le lit directement sur le pod.
- Consommateur Kafka (api/consumer.py) : petit serveur HTTP sur METRIQUES_PORT (9102 par défaut).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Plusieurs processus uvicorn (WEB_CONCURRENCY ; chart : api.processus) : chacun a ses compteurs. Avec
# PROMETHEUS_MULTIPROC_DIR, ils les écrivent dans ce dossier et /metrics les additionne (sinon /metrics ne
# montrerait que le processus qui répond). Dossier neuf à chaque démarrage du conteneur (chart : emptyDir).
MULTIPROCESSUS = os.getenv("PROMETHEUS_MULTIPROC_DIR")
if MULTIPROCESSUS:
    os.makedirs(MULTIPROCESSUS, exist_ok=True)

# Secondes ; le palier 0,2 s correspond à l'objectif p95 < 200 ms (M1-08)
PALIERS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0, 2.5, 5.0)

REQUETES = Counter("fraudguard_requetes_total", "Requêtes HTTP reçues par l'API",
                   ["methode", "route", "code"])
DUREE = Histogram("fraudguard_requete_duree_secondes", "Durée des requêtes HTTP de l'API",
                  ["methode", "route"], buckets=PALIERS)
DECISIONS = Counter("fraudguard_decisions_total", "Décisions rendues (api = POST /score, kafka = consommateur)",
                    ["source", "decision"])
LATENCE_DECISION = Histogram("fraudguard_decision_latence_secondes",
                             "Temps de calcul d'une décision (features + modèle), hors réseau",
                             ["source"], buckets=PALIERS)
MODELE = Gauge("fraudguard_modele_info", "Modèle servi (valeur 1) ; secours=true si les règles remplacent le modèle",
               ["version", "source", "secours"], multiprocess_mode="livemax")
RETARD = Gauge("fraudguard_kafka_retard_messages", "Messages en attente pour le groupe (fin de partition - position)",
               ["groupe", "topic", "partition"], multiprocess_mode="livemax")

ROUTE_INCONNUE = "autre"  # 404 : un seul libellé, pour ne pas créer une série par adresse tapée


def registre():
    """Registre lu par /metrics : celui du processus, ou la somme de tous les processus uvicorn."""
    if not MULTIPROCESSUS:
        return REGISTRY
    from prometheus_client import CollectorRegistry, multiprocess

    somme = CollectorRegistry()
    multiprocess.MultiProcessCollector(somme)
    return somme


def decision_rendue(source: str, decision: dict) -> None:
    DECISIONS.labels(source=source, decision=decision["decision"]).inc()
    LATENCE_DECISION.labels(source=source).observe(decision["latence_ms"] / 1000)


def modele_servi(version: str, etat: dict) -> None:
    MODELE.clear()
    MODELE.labels(version=version, source=etat["source"], secours=str(bool(etat["secours"])).lower()).set(1)


def _route(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", None) or ROUTE_INCONNUE  # /clients/{client_id}, jamais l'identifiant


def installer(app: FastAPI) -> None:
    @app.middleware("http")
    async def _mesurer(request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)
        debut = time.perf_counter()
        code = 500
        try:
            reponse = await call_next(request)
            code = reponse.status_code
            return reponse
        finally:
            route = _route(request)
            DUREE.labels(methode=request.method, route=route).observe(time.perf_counter() - debut)
            REQUETES.labels(methode=request.method, route=route, code=str(code)).inc()

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request) -> Response:
        if "x-forwarded-for" in request.headers:  # venue d'Internet par l'ingress : non exposé (docs/api.md § 19)
            return Response(status_code=404)
        return Response(generate_latest(registre()), media_type=CONTENT_TYPE_LATEST)


class RetardKafka:
    """Retard du consommateur par partition, recalculé au plus toutes les `periode` secondes.

    `fin(topic, partition)` renvoie l'offset de fin (high watermark), `position(topic, partition)`
    le prochain offset que le groupe lira (None si rien encore lu). Injectés pour être testables sans Kafka.
    """

    def __init__(self, groupe: str, fin: Callable[[str, int], int], position: Callable[[str, int], int | None],
                 periode: float = 5.0, horloge: Callable[[], float] = time.monotonic) -> None:
        self.groupe, self.fin, self.position = groupe, fin, position
        self.periode, self.horloge, self.dernier = periode, horloge, float("-inf")

    def mettre_a_jour(self, partitions: list[tuple[str, int]], forcer: bool = False) -> dict[tuple[str, int], int]:
        if not forcer and self.horloge() - self.dernier < self.periode:
            return {}
        self.dernier = self.horloge()
        retards = {}
        for topic, partition in partitions:
            fin = self.fin(topic, partition)
            position = self.position(topic, partition)
            retard = max(0, fin - (position if position is not None and position >= 0 else 0))
            RETARD.labels(groupe=self.groupe, topic=topic, partition=str(partition)).set(retard)
            retards[(topic, partition)] = retard
        return retards
