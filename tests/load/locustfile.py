"""Test de charge de POST /score avec Locust (M1-08).

« Terminé quand : 500 tx/s tenues, p95 < 200 ms. » Chaque utilisateur virtuel envoie FG_DEBIT paiements par
seconde (défaut 10) : 50 utilisateurs = 500 paiements par seconde. Les paiements viennent de fraudTest.csv
(période « rejeu ») transformés comme le simulateur, ou sont fictifs si le CSV n'est pas là.

    locust -f tests/load/locustfile.py --headless -u 50 -r 10 -t 3m \
        --host https://api.<domaine> --csv tests/load/resultats/charge
    python -m tests.load.verifier tests/load/resultats/charge_stats.csv

Mode d'emploi : tests/load/README.md.
"""

from __future__ import annotations

import itertools
import os
import sys
import threading
from pathlib import Path

from locust import constant_throughput, events, task
from locust.contrib.fasthttp import FastHttpUser

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # racine du dépôt (Locust n'ajoute que ce dossier)
from tests.load.donnees import jeton, paiements

PAIEMENTS: list[dict] = []
_suivant = itertools.count()
_verrou = threading.Lock()
JETON = {"valeur": ""}


@events.test_start.add_listener
def preparer(environment, **_):
    lot, origine = paiements()
    PAIEMENTS[:] = lot
    JETON["valeur"] = jeton()
    print(f"Test de charge : {len(PAIEMENTS)} paiements ({origine}), jeton obtenu")


class Banque(FastHttpUser):
    """Une banque qui envoie ses paiements à /score, à débit constant."""

    wait_time = constant_throughput(float(os.getenv("FG_DEBIT", "10")))

    @task
    def score(self):
        with _verrou:
            n = next(_suivant)
        tx = dict(PAIEMENTS[n % len(PAIEMENTS)])
        tx["transaction_id"] = f"{tx['transaction_id']}-{n // len(PAIEMENTS)}"  # identifiant unique à chaque tour
        with self.client.post("/score", json=tx, headers={"Authorization": f"Bearer {JETON['valeur']}"},
                              name="/score", catch_response=True) as r:
            if r.status_code == 401:  # jeton expiré : on en reprend un
                JETON["valeur"] = jeton()
                r.failure("jeton expiré (renouvelé)")
            elif r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
            elif r.json().get("decision") not in ("accepter", "3ds", "refuser"):
                r.failure("réponse sans décision")

