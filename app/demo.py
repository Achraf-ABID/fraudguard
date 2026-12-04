"""Mode démo du site : une fausse API, en mémoire, avec des données **fictives**.

Elle répond comme la vraie (mêmes méthodes que `ApiClient`, mêmes formats que
docs/api.md, mêmes erreurs, même masquage selon le rôle). Elle sert à :
- développer et montrer les pages tant que l'API (M2) n'est pas prête ;
- tester le site sans Keycloak, Kafka ni base de données.

Lancer : `FRAUDGUARD_DEMO=1 python -m streamlit run app/main.py`
Aucune donnée réelle : noms, villes et cartes sont inventés au démarrage.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import time
from datetime import UTC, datetime, timedelta

from app.auth import ADMIN_ROLE, ROLE_LEVELS
from app.client import ApiError
from app.ui import PARIS

PRENOMS = ["Camille", "Louis", "Inès", "Hugo", "Léa", "Nathan", "Sarah", "Yanis", "Chloé", "Adam", "Jade", "Malik"]
NOMS = ["Martin", "Bernard", "Petit", "Durand", "Leroy", "Moreau", "Simon", "Laurent", "Michel", "Garcia", "Roux", "Benali"]
VILLES = ["Lyon", "Évry", "Nantes", "Lille", "Rennes", "Toulouse", "Bordeaux", "Metz"]
METIERS = ["Infirmier", "Professeure", "Comptable", "Développeuse", "Boulanger", "Architecte"]
CATEGORIES = ["grocery_pos", "gas_transport", "shopping_net", "shopping_pos", "food_dining", "misc_net", "entertainment"]
MARCHANDS = ["Rippin, Kub and Mann", "Heller, Gutmann and Zieme", "Lind-Buckridge", "Kutch, Hermiston and Farrell",
             "Keeling-Crist", "Stokes, Christiansen and Sipes", "Kirlin and Sons", "Haley Group"]

TENANT = "banque-demo"
COMMENTAIRE_MAX = 500  # limite de PATCH /alerts/{id} dans l'API (M2-12)
MODELE = "demo-heuristique@0"

CONSERVATION = "transactions conservées anonymisées (obligation légale)"  # même texte que api/routes_rgpd.py


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _maintenant() -> datetime:
    return datetime.now(UTC)


def _niveau(role: str) -> int:
    return ROLE_LEVELS.get(role, 0)


class DemoApi:
    """Même interface que `app.client.ApiClient`, pour un rôle donné."""

    def __init__(self, role: str = "analyste", utilisateur: str | None = None, graine: int = 7):
        self.role = role
        self.utilisateur = utilisateur or role
        self._rnd = random.Random(graine)
        self._seuils = {"seuil_3ds": 0.50, "seuil_refus": 0.85,
                        "maj_le": _iso(_maintenant() - timedelta(days=2)), "maj_par": "superviseur"}
        self._audit: list[dict] = []
        self._demandes_rgpd = 0  # table rgpd_demandes de M1
        self._clients: dict[int, dict] = {}
        self._cartes: dict[str, dict] = {}
        self._transactions: list[dict] = []
        self._alertes: dict[str, dict] = {}
        self._compteur_alertes = 8800
        self._generer()

    # --- Données fictives ---------------------------------------------------

    def _generer(self) -> None:
        r = self._rnd
        for client_id in range(101, 121):
            naissance = datetime(r.randint(1950, 2004), r.randint(1, 12), r.randint(1, 28), tzinfo=UTC)
            ville = r.choice(VILLES)
            self._clients[client_id] = {
                "client_id": client_id, "prenom": r.choice(PRENOMS), "nom": r.choice(NOMS),
                "adresse": f"{r.randint(1, 120)} rue des Lilas, {ville}", "ville": ville,  # adresse complète, comme M1
                "date_naissance": naissance.date().isoformat(), "metier": r.choice(METIERS),
            }
            for _ in range(r.choice([1, 1, 2])):
                card_id = hashlib.sha256(f"demo-{client_id}-{r.random()}".encode()).hexdigest()
                self._cartes[card_id] = {"card_id": card_id, "client_id": client_id,
                                         "derniers_4": f"{r.randint(0, 9999):04d}", "statut": "active"}
        maintenant = _maintenant()
        for card_id in self._cartes:
            for _ in range(r.randint(5, 14)):
                quand = maintenant - timedelta(hours=r.uniform(0, 24 * 20))
                tx = self._nouvelle_tx(card_id, quand)
                resultat = self._scorer(tx)
                tx.update(decision=resultat["decision"], score=resultat["score"], alert_id=None)
                if resultat["decision"] != "accepter":
                    tx["alert_id"] = self._creer_alerte(tx, resultat, quand)["alert_id"]
                self._transactions.append(tx)
        # Quelques alertes déjà traitées, pour que la file ait un historique
        for alerte in list(self._alertes.values())[::4]:
            alerte.update(statut=r.choice(["confirmee", "fausse_alerte"]), traitee_par="analyste",
                          traitee_le=_iso(maintenant - timedelta(hours=r.uniform(1, 48))),
                          commentaire="Traitée pendant la démo.")

    def _nouvelle_tx(self, card_id: str, quand: datetime) -> dict:
        r = self._rnd
        nuit = r.random() < 0.15
        if nuit:
            quand = quand.astimezone(PARIS).replace(hour=r.choice([1, 2, 3, 4]))
        gros = r.random() < 0.12
        return {
            "transaction_id": hashlib.md5(f"{card_id}{quand}{r.random()}".encode()).hexdigest(),
            "card_id": card_id, "tenant_id": TENANT,
            "event_time": int(quand.timestamp() * 1000),
            "amount": round(r.uniform(300, 1500) if gros else r.lognormvariate(3.6, 0.8), 2),
            "category": r.choice(CATEGORIES), "merchant": r.choice(MARCHANDS),
            "merch_lat": round(r.uniform(43, 50), 4), "merch_long": round(r.uniform(-1.5, 7), 4),
            "distance_km": round(r.uniform(400, 1200) if r.random() < 0.08 else r.uniform(1, 60), 1),
            "city_pop": r.randint(2_000, 500_000), "schema_version": 1,
        }

    def _moyenne_carte(self, card_id: str) -> float | None:
        montants = [t["amount"] for t in self._transactions if t["card_id"] == card_id]
        return round(sum(montants) / len(montants), 2) if montants else None

    def _scorer(self, tx: dict) -> dict:
        """Petite règle lisible qui imite le modèle (le vrai vient de M5)."""
        debut = time.perf_counter()
        carte = self._cartes.get(tx["card_id"])
        if carte and carte["statut"] == "bloquee":
            return self._resultat(tx, 1.0, [{"feature": "carte_bloquee", "impact": 1.0,
                                             "libelle": "Carte déjà bloquée"}], debut)
        heure = datetime.fromtimestamp(tx["event_time"] / 1000, PARIS).hour
        moyenne = self._moyenne_carte(tx["card_id"]) or 60.0
        ratio = tx["amount"] / max(moyenne, 1)
        candidats = [
            {"feature": "amount_vs_mean_30d", "impact": round(min(ratio / 15, 0.5), 2),
             "libelle": f"Montant {ratio:.0f}× la moyenne de la carte" if ratio >= 2 else "Montant habituel"},
            {"feature": "hour", "impact": 0.3 if heure < 5 else 0.01,
             "libelle": f"Paiement à {heure} h" + (" du matin" if heure < 12 else "")},
            {"feature": "distance_km", "impact": round(min(tx["distance_km"] / 3000, 0.3), 2),
             "libelle": f"À {tx['distance_km']:.0f} km du domicile"},
            {"feature": "category", "impact": 0.08 if tx["category"].endswith("_net") else 0.0,
             "libelle": "Achat en ligne" if tx["category"].endswith("_net") else "Achat en magasin"},
        ]
        raisons = sorted(candidats, key=lambda x: x["impact"], reverse=True)[:3]
        score = round(min(0.03 + sum(c["impact"] for c in candidats), 0.99), 2)
        if carte is None:  # comme l'API (api/decision.py) : la 3e raison devient « carte_sans_historique »
            raisons = raisons[:2] + [{"feature": "carte_sans_historique", "impact": 0.0,
                                      "libelle": "Carte inconnue : pas d'historique"}]
        return self._resultat(tx, score, raisons, debut)

    def _resultat(self, tx: dict, score: float, raisons: list[dict], debut: float) -> dict:
        s3, sr = self._seuils["seuil_3ds"], self._seuils["seuil_refus"]
        decision = "accepter" if score < s3 else "3ds" if score < sr else "refuser"
        return {"transaction_id": tx["transaction_id"], "decision": decision, "score": score,
                "seuils": {"seuil_3ds": s3, "seuil_refus": sr}, "raisons": raisons,
                "model_version": MODELE, "latence_ms": max(1, int((time.perf_counter() - debut) * 1000))}

    def _creer_alerte(self, tx: dict, resultat: dict, quand: datetime) -> dict:
        self._compteur_alertes += 1
        carte = self._cartes.get(tx["card_id"], {"statut": "active"})
        alerte = {
            "alert_id": f"a-{self._compteur_alertes}", "tenant_id": TENANT,
            **{k: tx[k] for k in ("transaction_id", "card_id", "event_time", "amount", "category", "merchant")},
            "decision": resultat["decision"], "score": resultat["score"], "seuils": resultat["seuils"],
            "raisons": resultat["raisons"], "model_version": resultat["model_version"],
            "statut": "ouverte", "cree_le": _iso(quand), "traitee_par": None, "traitee_le": None,
            "commentaire": None,
            "contexte_carte": {"statut": carte["statut"],
                               "nb_tx_24h": self._nb_tx(tx["card_id"], hours=24),
                               "montant_moyen_30j": self._moyenne_carte(tx["card_id"])},
            "schema_version": 1,
        }
        self._alertes[alerte["alert_id"]] = alerte
        return alerte

    def _nb_tx(self, card_id: str, hours: int) -> int:
        limite = (_maintenant() - timedelta(hours=hours)).timestamp() * 1000
        return sum(1 for t in self._transactions if t["card_id"] == card_id and t["event_time"] >= limite)

    # --- Règles communes de l'API (droits, masquage, audit) ----------------

    def _exiger(self, minimum: str) -> None:
        if self.role == ADMIN_ROLE or _niveau(self.role) < _niveau(minimum):
            raise ApiError(403, "role_insuffisant", f"Rôle {minimum} requis.")

    def _tracer(self, action: str, objet: str, objet_id: str | int | None = None, client_id: int | None = None,
                motif: str | None = None) -> None:
        """Une ligne d'audit comme l'API (docs/api.md § 1.6) : des identifiants, jamais de donnée personnelle."""
        self._audit.append({"audit_id": len(self._audit) + 1, "utilisateur": self.utilisateur, "role": self.role,
                            "action": action, "objet": objet,
                            "objet_id": None if objet_id is None else str(objet_id), "client_id": client_id,
                            "motif": motif, "fait_le": _iso(_maintenant()), "ip": "127.0.0.1"})

    def _client(self, client_id: int) -> dict:
        client = self._clients.get(int(client_id))
        if client is None:
            raise ApiError(404, "client_inconnu", "Client introuvable.")
        return client

    def _carte(self, card_id: str) -> dict:
        carte = self._cartes.get(card_id)
        if carte is None:
            raise ApiError(404, "carte_inconnue", "Carte introuvable.")
        return carte

    def _role_donnees_client(self) -> str:
        """Fermé par défaut, comme api/masquage.py : seul un rôle connu voit des données client."""
        if self.role not in ROLE_LEVELS:
            raise ApiError(403, "acces_interdit", "Ce rôle n'a accès à aucune donnée client.")
        return self.role

    def _nom_affiche(self, c: dict) -> str:
        if self._role_donnees_client() == "superviseur":
            return f"{c['prenom']} {c['nom']}"
        return f"{c['prenom'][0]}. {c['nom'][0]}***"

    def _identite(self, c: dict) -> dict:
        """Bloc « identite » selon docs/api.md § 1.5 (même tableau que api/masquage.py)."""
        role = self._role_donnees_client()
        if role == "superviseur":
            return {"nom": c["nom"], "prenom": c["prenom"], "adresse": c["adresse"],
                    "date_naissance": c["date_naissance"], "metier": c["metier"]}
        analyste = role == "analyste"
        return {"nom": self._nom_affiche(c), "prenom": None, "adresse": c["ville"] if analyste else None,
                "date_naissance": f"{self._age(c)} ans" if analyste else self._tranche_age(c), "metier": None}

    def _tranche_age(self, c: dict) -> str:
        age = self._age(c)
        return f"{age // 10 * 10}-{age // 10 * 10 + 9}"

    @staticmethod
    def _age(c: dict) -> int:
        naissance = datetime.fromisoformat(c["date_naissance"]).date()
        aujourd_hui = _maintenant().date()
        return aujourd_hui.year - naissance.year - ((aujourd_hui.month, aujourd_hui.day) < (naissance.month, naissance.day))

    def _alertes_ouvertes_client(self, client_id: int) -> int:
        cartes = {k for k, v in self._cartes.items() if v["client_id"] == client_id}
        return sum(1 for a in self._alertes.values() if a["card_id"] in cartes and a["statut"] == "ouverte")

    def _risque(self, client_id: int) -> str:
        n = self._alertes_ouvertes_client(client_id)
        return "eleve" if n >= 3 else "moyen" if n >= 1 else "faible"

    def _verifier_motif(self, motif: str | None) -> None:
        if self.role == "analyste" and not (motif or "").strip():
            raise ApiError(400, "motif_obligatoire", "Indiquez un motif (ex. numéro d'alerte) pour ouvrir une fiche.")

    # --- Endpoints (même ordre que docs/api.md) ----------------------------

    def score(self, transaction: dict) -> dict:
        self._exiger("testeur")
        manquants = [c for c in ("transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                                 "merch_lat", "merch_long", "distance_km", "city_pop") if c not in transaction]
        if manquants:
            raise ApiError(422, "corps_invalide", f"Champs manquants : {', '.join(manquants)}.")
        tx = {**transaction, "tenant_id": TENANT}
        resultat = self._scorer(tx)
        tx.update(decision=resultat["decision"], score=resultat["score"], alert_id=None)
        if resultat["decision"] != "accepter":
            tx["alert_id"] = self._creer_alerte(tx, resultat, _maintenant())["alert_id"]
        self._transactions.append(tx)
        return resultat

    def stats_today(self) -> dict:
        if self.role != ADMIN_ROLE:
            self._exiger("testeur")
        debut = _maintenant().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000
        du_jour = [t for t in self._transactions if t["event_time"] >= debut]
        refus = sum(1 for t in du_jour if t["decision"] == "refuser")
        return {"date": _maintenant().date().isoformat(), "transactions": len(du_jour),
                "alertes_ouvertes": sum(1 for a in self._alertes.values() if a["statut"] == "ouverte"),
                "taux_fraude": round(refus / len(du_jour), 4) if du_jour else 0.0, "latence_p95_ms": 4}

    def indicateurs(self) -> dict:
        """Indicateurs par jour, catégorie et modèle, avec les colonnes de l'entrepôt de M3-10
        (docs/datalake.md § 3.4 à 3.6), calculés sur les paiements de la démo.
        Une alerte confirmée compte comme fraude connue, une fausse alerte comme paiement honnête."""
        if self.role != ADMIN_ROLE:
            self._exiger("testeur")
        fraude = {a["transaction_id"]: a["statut"] == "confirmee" for a in self._alertes.values()
                  if a["statut"] != "ouverte"}
        calcule_le = _iso(_maintenant())

        def jour(t: dict) -> str:
            return datetime.fromtimestamp(t["event_time"] / 1000, PARIS).date().isoformat()

        def agreger(lignes: list[dict]) -> dict:
            n = len(lignes)
            nb = {d: sum(1 for t in lignes if t["decision"] == d) for d in ("accepter", "3ds", "refuser")}
            fraudes = sum(1 for t in lignes if fraude.get(t["transaction_id"]))
            etiquetees = sum(1 for t in lignes if t["transaction_id"] in fraude)
            return {"transactions": n, "montant_total": round(sum(t["amount"] for t in lignes), 2),
                    "decisions_accepter": nb["accepter"], "decisions_3ds": nb["3ds"],
                    "decisions_refuser": nb["refuser"], "taux_3ds": round(nb["3ds"] / n, 4) if n else 0.0,
                    "taux_refus": round(nb["refuser"] / n, 4) if n else 0.0,
                    "score_moyen": round(sum(t["score"] for t in lignes) / n, 4) if n else 0.0,
                    "fraudes_connues": fraudes, "taux_fraude": round(fraudes / etiquetees, 4) if etiquetees else None}

        par_jour: dict[str, list] = {}
        for t in self._transactions:
            par_jour.setdefault(jour(t), []).append(t)
        jours, categories, performance = [], [], []
        for date_j, lignes in sorted(par_jour.items()):
            jours.append({"tenant_id": TENANT, "event_date": date_j, **agreger(lignes),
                          "latence_p95_ms": 4.0, "calcule_le": calcule_le})
            for categorie in sorted({t["category"] for t in lignes}):
                ligne = agreger([t for t in lignes if t["category"] == categorie])
                categories.append({"tenant_id": TENANT, "event_date": date_j, "category": categorie, **ligne,
                                   "calcule_le": calcule_le})
            connues = [t for t in lignes if t["transaction_id"] in fraude]
            bloquees = [t for t in connues if fraude[t["transaction_id"]] and t["decision"] != "accepter"]
            manquees = [t for t in connues if fraude[t["transaction_id"]] and t["decision"] == "accepter"]
            fausses = [t for t in connues if not fraude[t["transaction_id"]] and t["decision"] != "accepter"]
            nb_b, nb_m, nb_f = len(bloquees), len(manquees), len(fausses)
            performance.append({
                "tenant_id": TENANT, "event_date": date_j, "model_version": MODELE, "etiquetees": len(connues),
                "fraudes_bloquees": nb_b, "fraudes_manquees": nb_m, "fausses_alertes": nb_f,
                "precision": round(nb_b / (nb_b + nb_f), 4) if nb_b + nb_f else None,
                "rappel": round(nb_b / (nb_b + nb_m), 4) if nb_b + nb_m else None,
                "montant_fraude_bloque": round(sum(t["amount"] for t in bloquees), 2),
                "montant_fraude_manque": round(sum(t["amount"] for t in manquees), 2),
                # Même formule que ml/metrics.py, sur les paiements étiquetés :
                # fraudes manquées + 5 $ par faux positif + 3 $ par alerte
                "cout_total": round(sum(t["amount"] for t in manquees) + 5.0 * nb_f
                                    + 3.0 * sum(1 for t in connues if t["decision"] != "accepter"), 2),
                "calcule_le": calcule_le})
        return {"jours": jours, "categories": categories, "performance": performance}

    def chercher_clients(self, q: str, cursor: str | None = None) -> dict:
        self._exiger("testeur")
        q = (q or "").strip().lower()
        if len(q) < 2:
            raise ApiError(400, "recherche_trop_courte", "Tapez au moins 2 caractères.")
        self._tracer("recherche_client", "recherche")  # le texte cherché n'est pas gardé : ce peut être un nom
        items = []
        for c in self._clients.values():
            if q in f"{c['prenom']} {c['nom']} {c['ville']} {c['client_id']}".lower():
                items.append({"client_id": c["client_id"], "nom_affiche": self._nom_affiche(c), "ville": c["ville"],
                              "nb_cartes": sum(1 for k in self._cartes.values() if k["client_id"] == c["client_id"]),
                              "niveau_risque": self._risque(c["client_id"])})
        return {"items": items[:50], "next_cursor": None}

    def fiche_client(self, client_id: int, motif: str | None = None) -> dict:
        self._exiger("testeur")
        self._verifier_motif(motif)
        c = self._client(client_id)
        self._tracer("lecture_fiche", "client", c["client_id"], c["client_id"], motif)
        identite = self._identite(c)
        cartes = [{"card_id": k["card_id"], "numero": f"**** {k['derniers_4']}", "statut": k["statut"]}
                  for k in self._cartes.values() if k["client_id"] == c["client_id"]]
        return {"client_id": c["client_id"], "identite": identite, "ville": c["ville"],
                "tranche_age": self._tranche_age(c), "cartes": cartes,
                "alertes_ouvertes": self._alertes_ouvertes_client(c["client_id"]),
                "niveau_risque": self._risque(c["client_id"])}

    def transactions_client(self, client_id: int, motif: str | None = None, cursor: str | None = None) -> dict:
        self._exiger("testeur")
        self._verifier_motif(motif)
        c = self._client(client_id)
        self._tracer("lecture_fiche", "transactions", c["client_id"], c["client_id"], motif)
        cartes = {k for k, v in self._cartes.items() if v["client_id"] == c["client_id"]}
        champs = ("transaction_id", "card_id", "event_time", "amount", "category", "merchant", "decision", "score", "alert_id")
        lignes = sorted((t for t in self._transactions if t["card_id"] in cartes), key=lambda t: -t["event_time"])
        return {"items": [{k: t[k] for k in champs} for t in lignes[:50]], "next_cursor": None}

    def profil_carte(self, card_id: str) -> dict:
        self._exiger("testeur")
        carte = self._carte(card_id)
        self._tracer("lecture_carte", "carte", card_id, carte["client_id"])
        tx = [t for t in self._transactions if t["card_id"] == card_id]
        derniere = max((t["event_time"] for t in tx), default=None)
        return {"card_id": card_id, "statut": carte["statut"], "nb_tx_1h": self._nb_tx(card_id, 1),
                "nb_tx_24h": self._nb_tx(card_id, 24), "montant_moyen_30j": self._moyenne_carte(card_id),
                "derniere_tx": _iso(datetime.fromtimestamp(derniere / 1000, UTC)) if derniere else None,
                "tranche_age": self._tranche_age(self._clients[carte["client_id"]])}

    def bloquer_carte(self, card_id: str, motif: str, commentaire: str = "") -> dict:
        self._exiger("analyste")
        if not (motif or "").strip():
            raise ApiError(400, "motif_obligatoire", "Le motif est obligatoire pour bloquer une carte.")
        carte = self._carte(card_id)
        if carte["statut"] == "bloquee":
            raise ApiError(409, "carte_deja_bloquee", "La carte est déjà bloquée.")
        carte["statut"] = "bloquee"
        self._tracer("blocage_carte", "carte", card_id, carte["client_id"], motif)
        return {"card_id": card_id, "statut": "bloquee", "bloquee_le": _iso(_maintenant()), "par": self.utilisateur}

    def alertes(self, statut: str = "ouverte", card_id: str | None = None, cursor: str | None = None) -> dict:
        self._exiger("testeur")
        items = [a for a in self._alertes.values()
                 if (statut == "toutes" or a["statut"] == statut) and (not card_id or a["card_id"] == card_id)]
        items.sort(key=lambda a: (-a["score"], a["cree_le"]))
        return {"items": [self._vue_alerte(a) for a in items[:200]], "next_cursor": None}

    @staticmethod
    def _vue_alerte(alerte: dict) -> dict:
        """Comme l'API (M2-12) : le document de la base, sans le tenant_id (il vient du jeton)."""
        return {k: v for k, v in alerte.items() if k != "tenant_id"}

    def _alerte_stockee(self, alert_id: str) -> dict:
        if alert_id not in self._alertes:
            raise ApiError(404, "alerte_inconnue", "Alerte introuvable.")
        return self._alertes[alert_id]

    def alerte(self, alert_id: str) -> dict:
        self._exiger("testeur")
        return self._vue_alerte(self._alerte_stockee(alert_id))

    def traiter_alerte(self, alert_id: str, statut: str, commentaire: str = "") -> dict:
        self._exiger("analyste")
        alerte = self._alerte_stockee(alert_id)
        if statut not in ("confirmee", "fausse_alerte"):
            raise ApiError(400, "statut_invalide", "Statut attendu : confirmee ou fausse_alerte.")
        if len(commentaire or "") > COMMENTAIRE_MAX:
            raise ApiError(422, "corps_invalide", f"Commentaire trop long ({COMMENTAIRE_MAX} caractères au plus).")
        if alerte["statut"] != "ouverte":
            raise ApiError(409, "alerte_deja_traitee", "Cette alerte a déjà été traitée.")
        alerte.update(statut=statut, commentaire=commentaire or None, traitee_par=self.utilisateur,
                      traitee_le=_iso(_maintenant()))
        self._tracer("traitement_alerte", "alerte", alert_id, self._cartes.get(alerte["card_id"], {}).get("client_id"),
                     statut)  # comme l'API : le motif de la ligne d'audit est le verdict
        return self._vue_alerte(alerte)

    def importer(self, nom_fichier: str, contenu: bytes) -> dict:
        """Même réponse que POST /upload (api/import_csv.py) ; métriques calculées par ml/metrics.py (M5)."""
        from ingestion.validation import valider_csv

        self._exiger("testeur")
        rapport = valider_csv(contenu)
        if not rapport.valide:
            raise ApiError(422, "fichier_refuse", rapport.resume())
        lignes = list(csv.DictReader(io.StringIO(contenu.decode("utf-8-sig"))))
        decisions = {"accepter": 0, "3ds": 0, "refuser": 0}
        y, choisies, montants = [], [], []
        for i, ligne in enumerate(lignes):
            tx = {"transaction_id": ligne.get("trans_num") or str(i), "card_id": f"import-{ligne.get('cc_num', i)}",
                  "event_time": int(float(ligne.get("unix_time") or 0) * 1000), "amount": float(ligne.get("amt") or 0),
                  "category": ligne.get("category", ""), "merchant": ligne.get("merchant", ""),
                  "distance_km": 10.0}
            d = self._scorer(tx)["decision"]
            decisions[d] += 1
            if rapport.a_etiquette:
                y.append(ligne["is_fraud"].strip() == "1")
                choisies.append(d)
                montants.append(tx["amount"])
        self._tracer("import_fichier", "fichier", nom_fichier)
        metriques = None
        if rapport.a_etiquette:
            from ml.metrics import alertes_depuis_decisions
            from ml.metrics import metriques as calculer

            metriques = calculer(y, alertes_depuis_decisions(choisies), montants)
        return {"lignes": len(lignes), "rejetees": 0, "decisions": decisions, "metriques": metriques,
                "avertissements": rapport.avertissements, "model_version": MODELE}

    def _paiements_reseau(self) -> dict[tuple[int, str], int]:
        """(client, commerçant) -> nombre de paiements : ce que l'export Neo4j de M3-09 met dans le graphe."""
        liens: dict[tuple[int, str], int] = {}
        for t in self._transactions:
            carte = self._cartes.get(t["card_id"])
            if carte is not None:
                cle = (carte["client_id"], t["merchant"])
                liens[cle] = liens.get(cle, 0) + 1
        return liens

    def _risque_marchand(self, marchand: str) -> str:
        ids = {t["transaction_id"] for t in self._transactions if t["merchant"] == marchand}
        n = sum(1 for a in self._alertes.values() if a["transaction_id"] in ids and a["statut"] != "fausse_alerte")
        return "eleve" if n >= 3 else "moyen" if n >= 1 else "faible"

    def reseau(self, noeud_id: str, type_noeud: str = "client", profondeur: int = 1, limite: int = 100) -> dict:
        """Comme GET /graph/{id} (M2-12) : départ d'un client ou d'un commerçant (identifié par son nom),
        profondeur 1 ou 2, libellés des clients masqués selon le rôle, lecture tracée dans l'audit."""
        self._exiger("testeur")
        brut = str(noeud_id).strip()
        if ":" in brut and brut.split(":", 1)[0] in ("client", "marchand"):
            type_noeud, brut = brut.split(":", 1)
        if type_noeud not in ("client", "marchand") or profondeur not in (1, 2):
            raise ApiError(400, "requete_invalide", "Type (client ou marchand) ou profondeur (1 ou 2) invalide.")
        paiements = self._paiements_reseau()
        if type_noeud == "client":
            try:
                depart: int | str = int(brut)
            except ValueError as exc:
                raise ApiError(400, "requete_invalide", "Identifiant de client invalide.") from exc
            self._client(depart)
            retenus = {(c, m): nb for (c, m), nb in paiements.items() if c == depart}
            if profondeur == 2:
                marchands = {m for _, m in retenus}
                retenus |= {(c, m): nb for (c, m), nb in paiements.items() if m in marchands}
        else:
            depart = brut
            if not any(m == depart for _, m in paiements):
                raise ApiError(404, "introuvable", "Commerçant introuvable.")
            retenus = {(c, m): nb for (c, m), nb in paiements.items() if m == depart}
            if profondeur == 2:
                clients = {c for c, _ in retenus}
                retenus |= {(c, m): nb for (c, m), nb in paiements.items() if c in clients}

        noeuds: dict[str, dict] = {}
        liens = []
        for (cid, marchand), nb in sorted(retenus.items(), key=lambda x: -x[1])[:limite]:
            client = self._clients.get(cid)
            noeuds.setdefault(f"client:{cid}", {"id": f"client:{cid}", "type": "client",
                                                "label": self._nom_affiche(client) if client else f"Client {cid}",
                                                "risque": self._risque(cid) if client else None})
            noeuds.setdefault(f"marchand:{marchand}", {"id": f"marchand:{marchand}", "type": "marchand",
                                                       "label": marchand, "risque": self._risque_marchand(marchand)})
            liens.append({"source": f"client:{cid}", "cible": f"marchand:{marchand}", "type": "a_paye", "nb": nb})
        self._tracer("lecture_reseau", "reseau", f"{type_noeud}:{depart}",
                     depart if type_noeud == "client" else None)
        return {"noeuds": list(noeuds.values()), "liens": liens}

    def audit(self, **filtres) -> dict:
        """Comme GET /audit (M2-12) : filtres utilisateur, action, client, dates (incluses) ; lire est tracé."""
        self._exiger("superviseur")
        depuis, jusqua = filtres.get("depuis"), filtres.get("jusqua")
        items = [a for a in reversed(self._audit)
                 if all(not filtres.get(k) or str(a.get(k)) == str(filtres[k]) for k in ("utilisateur", "action",
                                                                                          "client_id"))
                 and (not depuis or a["fait_le"][:10] >= str(depuis))
                 and (not jusqua or a["fait_le"][:10] <= str(jusqua))]
        self._tracer("lecture_audit", "audit")  # après la lecture, comme l'API : pas de boucle
        return {"items": items[:200], "next_cursor": None}

    def rgpd_export(self, client_id: int) -> bytes:
        """Même document que POST /rgpd/{id}/export (M2-11) : tout, en clair, puisque c'est la demande du client."""
        self._exiger("superviseur")
        c = self._client(client_id)
        cartes = [k for k in self._cartes.values() if k["client_id"] == c["client_id"]]
        ids = {k["card_id"] for k in cartes}
        self._tracer("export_rgpd", "client", c["client_id"], c["client_id"])
        self._demandes_rgpd += 1
        champs_tx = ("transaction_id", "card_id", "event_time", "amount", "category", "merchant", "decision", "score")
        doc = {
            "demande_id": self._demandes_rgpd, "genere_le": _iso(_maintenant()), "banque": TENANT,
            "client": {"client_id": c["client_id"], **{k: c.get(k) for k in ("prenom", "nom", "adresse",
                                                                             "date_naissance", "metier", "ville")},
                       "tranche_age": self._tranche_age(c)},
            "cartes": [{"card_id": k["card_id"], "numero": f"**** {k['derniers_4']}", "statut": k["statut"]}
                       for k in cartes],
            "transactions": [{**{f: t.get(f) for f in champs_tx}, "model_version": MODELE}
                             for t in self._transactions if t["card_id"] in ids],
            "alertes": [{k: v for k, v in a.items() if k != "tenant_id"}
                        for a in self._alertes.values() if a["card_id"] in ids],
            "conservation": CONSERVATION,
        }
        return json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")

    def rgpd_effacer(self, client_id: int, motif: str) -> dict:
        """Même réponse que POST /rgpd/{id}/erase (M2-11) : identité supprimée, cartes dissociées, copies nettoyées."""
        self._exiger("superviseur")
        if not (motif or "").strip():
            raise ApiError(400, "motif_obligatoire", "Le motif de la demande est obligatoire.")
        c = self._client(client_id)
        self._tracer("effacement_rgpd", "client", c["client_id"], c["client_id"], motif)
        cartes = [k for k, v in self._cartes.items() if v["client_id"] == c["client_id"]]
        commentaires = 0
        for a in self._alertes.values():  # un commentaire d'analyste peut contenir des données personnelles
            if a["card_id"] in cartes and a.get("commentaire"):
                a["commentaire"] = None
                commentaires += 1
        for k in cartes:
            del self._cartes[k]
        del self._clients[c["client_id"]]
        self._demandes_rgpd += 1
        return {"demande_id": self._demandes_rgpd, "statut": "traitee",
                "effets": {"identite_supprimee": True, "cartes_dissociees": len(cartes),
                           "cles_redis_supprimees": len(cartes), "commentaires_effaces": commentaires,
                           "graphe": True},
                "conservation_legale": CONSERVATION}

    def seuils(self) -> dict:
        self._exiger("superviseur")
        return {**self._seuils, "model_version": MODELE}

    def regler_seuils(self, seuil_3ds: float, seuil_refus: float, simuler: bool = False) -> dict:
        self._exiger("superviseur")
        if not 0 < seuil_3ds < seuil_refus <= 1:
            raise ApiError(400, "seuils_incoherents", "Il faut 0 < seuil 3DS < seuil de refus ≤ 1.")
        if simuler:
            limite = (_maintenant() - timedelta(hours=24)).timestamp() * 1000
            recentes = [t for t in self._transactions if t["event_time"] >= limite]

            def compter(s3: float, sr: float) -> dict:
                refus = sum(1 for t in recentes if t["score"] >= sr)
                trois_ds = sum(1 for t in recentes if s3 <= t["score"] < sr)
                return {"refus": refus, "3ds": trois_ds, "fraudes_manquees": sum(1 for t in recentes if 0.4 <= t["score"] < s3)}

            avant = compter(self._seuils["seuil_3ds"], self._seuils["seuil_refus"])
            apres = compter(seuil_3ds, seuil_refus)

            def cout(x: dict) -> float:
                return round(x["3ds"] * 2.0 + x["refus"] * 15.0 + x["fraudes_manquees"] * 120.0, 2)

            return {"simulation": True, "avant": avant, "apres": apres,
                    "cout_estime": {"avant": cout(avant), "apres": cout(apres)}}
        self._seuils.update(seuil_3ds=seuil_3ds, seuil_refus=seuil_refus, maj_le=_iso(_maintenant()),
                            maj_par=self.utilisateur)
        self._tracer("modification_seuils", "seuils", f"{seuil_3ds}/{seuil_refus}")
        return {**self._seuils, "model_version": MODELE}
