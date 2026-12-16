"""Recette du site en ligne (M2-15) : chaque règle de l'API vérifiée sur le vrai serveur, rôle par rôle.

    python -m tests.recette.recette_en_ligne --domaine fraudguard.74-152-68-169.sslip.io

Lancée par .github/workflows/recette.yml. Bibliothèque standard seulement. **N'efface et ne modifie rien** : pas
d'effacement RGPD, pas de changement de seuils, pas de blocage de carte. Les seules écritures sont celles que toute
consultation provoque (lignes d'audit, une demande d'export RGPD, un paiement de test).

Mots de passe : variables MDP_TESTEUR, MDP_ANALYSTE, MDP_SUPERVISEUR, MDP_ADMIN si elles existent (secrets
RECETTE_MDP_* une fois les mots de passe changés), sinon ceux de démonstration du realm (deploy/keycloak/).
Sortie : un tableau Markdown (résumé du run GitHub) ; code 1 si une vérification ÉCHOUE.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
REALM = RACINE / "deploy" / "keycloak" / "realm-fraudguard.json"
COMPTES = {"testeur": "testeur", "analyste": "analyste", "superviseur": "superviseur", "admin": "admin-tech"}
MOTIF = f"RECETTE-{datetime.now(UTC):%Y%m%d-%H%M}"
CARTE_MASQUEE = re.compile(r"^\*{4}( \d{4})?$")

OK, ECHEC, ATTENTION = "✅", "❌", "⚠️"


class Recette:
    def __init__(self, domaine: str) -> None:
        self.site, self.api = f"https://{domaine}", f"https://api.{domaine}"
        self.auth, self.grafana = f"https://auth.{domaine}", f"https://grafana.{domaine}"
        self.lignes: list[tuple[str, str, str, str]] = []
        self.jetons: dict[str, str] = {}
        self.ctx = ssl.create_default_context()  # certificat Let's Encrypt vérifié, jamais ignoré

    # ------------------------------------------------------------------ outils
    def noter(self, partie: str, controle: str, ok: bool | None, detail: str = "") -> None:
        etat = OK if ok else (ATTENTION if ok is None else ECHEC)
        self.lignes.append((partie, controle, etat, detail))
        print(f"{etat} {partie} · {controle} {detail}", flush=True)

    def http(self, methode: str, url: str, role: str | None = None, corps: dict | None = None,
             entetes: dict | None = None) -> tuple[int, dict | str, dict]:
        h = dict(entetes or {})
        if role:
            h["Authorization"] = f"Bearer {self.jetons[role]}"
        data = None
        if corps is not None:
            data, h["Content-Type"] = json.dumps(corps).encode(), "application/json"
        req = urllib.request.Request(url, data=data, method=methode, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
                code, brut, en = r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            code, brut, en = e.code, e.read(), dict(e.headers)
        try:
            return code, json.loads(brut), en
        except ValueError:
            return code, brut.decode("utf-8", "replace"), en

    def get(self, chemin: str, role: str | None = None, **params) -> tuple[int, dict | str, dict]:
        q = f"?{urllib.parse.urlencode(params)}" if params else ""
        return self.http("GET", f"{self.api}{chemin}{q}", role)

    def jeton(self, role: str, utilisateur: str, mdp: str) -> bool:
        corps = urllib.parse.urlencode({"grant_type": "password", "client_id": "fraudguard-app",
                                        "username": utilisateur, "password": mdp}).encode()
        req = urllib.request.Request(f"{self.auth}/realms/fraudguard/protocol/openid-connect/token", data=corps)
        try:
            with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
                self.jetons[role] = json.loads(r.read())["access_token"]
                return True
        except urllib.error.HTTPError:
            return False

    # ------------------------------------------------------------------ contrôles
    def plateforme(self) -> None:
        p = "Plateforme"
        code, _, _ = self.http("GET", self.site)
        self.noter(p, "site en HTTPS (certificat valide)", code == 200, f"HTTP {code}")
        code, conf, _ = self.http("GET", f"{self.auth}/realms/fraudguard/.well-known/openid-configuration")
        attendu = f"{self.auth}/realms/fraudguard"
        self.noter(p, "Keycloak : realm fraudguard publié", code == 200 and conf.get("issuer") == attendu,
                   conf.get("issuer", f"HTTP {code}") if isinstance(conf, dict) else f"HTTP {code}")
        code, sante, _ = self.get("/health")
        ok = code == 200 and isinstance(sante, dict) and sante.get("statut") == "ok"
        dep = sante.get("dependances", {}) if isinstance(sante, dict) else {}
        self.noter(p, "/health « ok », modèle MLflow servi (M2-07)",
                   ok and dep.get("modele_source") == "mlflow", f"{dep.get('modele')} · Redis {dep.get('redis')}")
        code, _, _ = self.get("/metrics")
        self.noter(p, "/metrics fermé depuis Internet (M2-14)", code == 404, f"HTTP {code}")
        code, g, _ = self.http("GET", f"{self.grafana}/api/health")
        self.noter(p, "Grafana en ligne (M2-14)", code == 200 and isinstance(g, dict) and g.get("database") == "ok",
                   f"HTTP {code}")
        code, t, _ = self.http("GET", f"{self.grafana}/api/dashboards/uid/fraudguard")
        titre = t.get("dashboard", {}).get("title") if isinstance(t, dict) else None
        self.noter(p, "tableau « FraudGuard — supervision » lisible sans compte", code == 200, titre or f"HTTP {code}")
        code, doc, _ = self.get("/openapi.json")
        nb = len(doc.get("paths", {})) if isinstance(doc, dict) else 0
        self.noter(p, "contrat OpenAPI publié (/docs)", code == 200 and nb >= 15, f"{nb} routes")

    def authentification(self, mots_de_passe: dict[str, str]) -> None:
        p = "Authentification (M2-06)"
        for role, utilisateur in COMPTES.items():
            self.noter(p, f"jeton Keycloak pour « {utilisateur} »", self.jeton(role, utilisateur, mots_de_passe[role]))
        code, _, _ = self.get("/clients", q="an")
        self.noter(p, "sans jeton → 401", code == 401, f"HTTP {code}")
        code, _, _ = self.http("GET", f"{self.api}/clients?q=an", entetes={"Authorization": "Bearer faux.jeton.x"})
        self.noter(p, "jeton invalide → 401", code == 401, f"HTTP {code}")

    def masquage(self) -> int | None:
        p = "Masquage selon le rôle (M2-09)"
        if not {"testeur", "analyste", "superviseur"} <= self.jetons.keys():
            self.noter(p, "jetons disponibles", False, "voir « Authentification »")
            return None
        code, res, _ = self.get("/clients", "analyste", q="an")
        items = res.get("items", []) if isinstance(res, dict) else []
        self.noter(p, "recherche de clients (analyste)", code == 200 and bool(items), f"{len(items)} résultat(s)")
        code, _, _ = self.get("/clients", "analyste", q="a")
        self.noter(p, "recherche d'1 caractère refusée → 400", code == 400, f"HTTP {code}")
        if not items:
            return None
        cid = items[0]["client_id"]
        self.noter(p, "nom affiché en initiales dans la liste", "***" in (items[0].get("nom_affiche") or ""))
        code, _, _ = self.get(f"/clients/{cid}", "analyste")
        self.noter(p, "fiche sans motif refusée pour l'analyste → 400 (M2-10)", code == 400, f"HTTP {code}")

        fiches = {r: self.get(f"/clients/{cid}", r, motif=MOTIF) for r in ("testeur", "analyste", "superviseur")}
        for role, (code, f, _) in fiches.items():
            if code != 200 or not isinstance(f, dict):
                self.noter(p, f"fiche lisible ({role})", False, f"HTTP {code}")
                return cid
        t, a, s = (fiches[r][1]["identite"] for r in ("testeur", "analyste", "superviseur"))
        self.noter(p, "testeur : initiales, ni prénom, ni adresse, ni métier ; tranche d'âge seulement",
                   "***" in (t["nom"] or "") and t["prenom"] is None and t["adresse"] is None and t["metier"] is None
                   and t["date_naissance"] == fiches["testeur"][1]["tranche_age"])
        self.noter(p, "analyste : initiales, ville à la place de l'adresse, âge en années",
                   "***" in (a["nom"] or "") and a["prenom"] is None and a["metier"] is None
                   and a["adresse"] == fiches["analyste"][1]["ville"] and str(a["date_naissance"]).endswith("ans"))
        self.noter(p, "superviseur : fiche complète",
                   "***" not in (s["nom"] or "") and bool(s["prenom"]) and bool(s["metier"]))
        cartes = [k["numero"] for k in fiches["analyste"][1]["cartes"]]
        self.noter(p, "cartes : 4 derniers chiffres au plus (**** 1234)",
                   bool(cartes) and all(CARTE_MASQUEE.match(n) for n in cartes), ", ".join(cartes))
        code, _, _ = self.get(f"/clients/{cid}", "admin", motif=MOTIF)
        self.noter(p, "admin technique : aucune donnée client → 403", code == 403, f"HTTP {code}")
        return cid

    def supervision(self, cid: int | None) -> None:
        p = "Supervision, audit, RGPD (M2-10 à M2-12)"
        if "superviseur" not in self.jetons:
            return
        code, _, _ = self.get("/audit", "testeur")
        self.noter(p, "journal d'audit interdit au testeur → 403", code == 403, f"HTTP {code}")
        code, j, _ = self.get("/audit", "superviseur", action="lecture_fiche", limit=50)
        lignes = j.get("items", []) if isinstance(j, dict) else []
        trace = [x for x in lignes if x.get("motif") == MOTIF]
        self.noter(p, "chaque fiche consultée est dans l'audit, avec son motif", len(trace) >= 3,
                   f"{len(trace)} ligne(s) « {MOTIF} »")
        ips = sorted({str(x.get("ip")) for x in trace})
        self.noter(p, "l'audit garde l'IP réelle (derrière Traefik)",
                   bool(trace) and all(ip != "None" and not ip.startswith("10.") for ip in ips), ", ".join(ips))
        code, s, _ = self.get("/config/thresholds", "superviseur")
        self.noter(p, "seuils lisibles (superviseur)", code == 200, json.dumps(s)[:120] if code == 200 else f"HTTP {code}")
        code, _, _ = self.http("PUT", f"{self.api}/config/thresholds", "analyste",
                               {"seuil_3ds": 0.5, "seuil_refus": 0.9})
        self.noter(p, "réglage des seuils interdit à l'analyste → 403", code == 403, f"HTTP {code}")
        for chemin, role, attendu, nom in (("/stats/today", "testeur", 200, "indicateurs du jour"),
                                           ("/alerts", "analyste", 200, "file d'alertes")):
            code, _, _ = self.get(chemin, role)
            self.noter(p, f"{nom} ({role})", code == attendu, f"HTTP {code}")
        if cid is None:
            return
        code, _, _ = self.get(f"/graph/client:{cid}", "analyste")
        self.noter(p, "graphe client → marchands (Neo4j)", code == 200 if code != 404 else None,
                   f"HTTP {code}" + (" : graphe pas encore construit par le batch M3-09" if code == 404 else ""))
        code, _, _ = self.http("POST", f"{self.api}/rgpd/{cid}/export", "testeur")
        self.noter(p, "export RGPD interdit au testeur → 403", code == 403, f"HTTP {code}")
        code, export, en = self.http("POST", f"{self.api}/rgpd/{cid}/export", "superviseur")
        self.noter(p, "export RGPD complet (superviseur), jamais mis en cache",
                   code == 200 and isinstance(export, dict) and "client" in export
                   and "no-store" in en.get("Cache-Control", ""), f"HTTP {code}")

    def decision(self) -> None:
        p = "Décision /score (M2-04, M2-07)"
        if "testeur" not in self.jetons:
            return
        latences, decisions = [], {}
        for i in range(53):  # 3 appels d'échauffement, puis 50 mesurés
            tx = {"transaction_id": f"recette-{uuid.uuid4().hex}", "card_id": f"recette-{uuid.uuid4().hex[:12]}",
                  "event_time": int(time.time() * 1000), "amount": 25.0 + i, "category": "grocery_pos",
                  "merchant": "fraud_Kirlin and Sons", "merch_lat": 36.0, "merch_long": -82.0,
                  "distance_km": 12.0, "city_pop": 3495, "schema_version": 1}
            code, r, _ = self.http("POST", f"{self.api}/score", "testeur", tx)
            if code != 200 or not isinstance(r, dict):
                self.noter(p, "POST /score répond", False, f"HTTP {code}")
                return
            if i >= 3:
                latences.append(r["latence_ms"])
            decisions[r["decision"]] = decisions.get(r["decision"], 0) + 1
        self.noter(p, "réponse complète : décision, score, 3 raisons, version du modèle",
                   len(r["raisons"]) == 3 and "model_version" in r, r["model_version"])
        p50, p95 = statistics.median(latences), statistics.quantiles(latences, n=20)[-1]
        self.noter(p, "latence p95 dans l'API < 200 ms (objectif M1-08)", p95 < 200,
                   f"p50 {p50:.0f} ms · p95 {p95:.0f} ms · max {max(latences):.0f} ms sur 50 appels")
        self.noter(p, "carte inconnue (sans historique) : décision", None if decisions.get("refuser") else True,
                   f"{decisions} — refus attendu tant que le modèle n'a pas appris les cartes neuves (M5)")

    # ------------------------------------------------------------------ rapport
    def rapport(self) -> str:
        echecs = sum(e == ECHEC for _, _, e, _ in self.lignes)
        attention = sum(e == ATTENTION for _, _, e, _ in self.lignes)
        bilan = (f"**{len(self.lignes) - echecs - attention} réussies, {echecs} en échec, {attention} à surveiller** "
                 f"— {datetime.now(UTC):%d/%m/%Y %H:%M} UTC, motif d'audit `{MOTIF}`")
        tab = ["| Partie | Vérification | État | Détail |", "|---|---|---|---|"]
        tab += [f"| {p} | {c} | {e} | {d.replace('|', '/')} |" for p, c, e, d in self.lignes]
        return "\n".join([f"## Recette FraudGuard — {self.site}", "", bilan, "", *tab, ""])


def mots_de_passe_demo() -> dict[str, str]:
    realm = json.loads(REALM.read_text(encoding="utf-8"))
    demo = {u["username"]: u["credentials"][0]["value"] for u in realm.get("users", []) if u.get("credentials")}
    return {role: os.getenv(f"MDP_{role.upper()}") or demo[utilisateur] for role, utilisateur in COMPTES.items()}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--domaine", default=os.getenv("FRAUDGUARD_DOMAINE"), required=not os.getenv("FRAUDGUARD_DOMAINE"))
    p.add_argument("--sortie", type=Path, help="fichier Markdown du rapport (ex. $GITHUB_STEP_SUMMARY)")
    args = p.parse_args(argv)
    r = Recette(args.domaine)
    r.plateforme()
    r.authentification(mots_de_passe_demo())
    cid = r.masquage()
    r.supervision(cid)
    r.decision()
    texte = r.rapport()
    if args.sortie:
        with args.sortie.open("a", encoding="utf-8") as f:
            f.write(texte)
    print("\n" + texte)
    return 1 if any(e == ECHEC for _, _, e, _ in r.lignes) else 0


if __name__ == "__main__":
    sys.exit(main())
