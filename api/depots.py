"""Accès aux données de l'API (M2-08), derrière des interfaces simples.

| Dépôt              | Production                         | Tests / développement |
|--------------------|------------------------------------|-----------------------|
| clients et cartes  | PostgreSQL (depots_pg.py)          | mémoire               |
| journal d'audit    | PostgreSQL (depots_pg.py)          | mémoire               |
| journal décisions  | MongoDB, collection `decisions`    | mémoire               |
| alertes (lecture)  | MongoDB, collection `alerts` (M4)  | mémoire               |

Toutes les méthodes reçoivent le `tenant_id` du jeton : aucune lecture ne
sort de la banque de l'utilisateur.
Les clients sont rendus **déchiffrés** ; le masquage est fait ensuite par
api/masquage.py selon le rôle.
"""

from __future__ import annotations

import base64
import statistics
from datetime import UTC, datetime
from typing import Protocol

# Résultat d'une action qui ne s'applique qu'une fois (blocage de carte, traitement d'alerte)
FAIT, DEJA_FAIT = "fait", "deja_fait"


def maintenant_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

# --- Pagination (curseur opaque = position encodée) ---------------------------


def encoder_curseur(position: int) -> str:
    return base64.urlsafe_b64encode(str(position).encode()).decode()


def decoder_curseur(curseur: str | None) -> int:
    if not curseur:
        return 0
    try:
        return max(int(base64.urlsafe_b64decode(curseur.encode()).decode()), 0)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("curseur invalide") from exc


def page(items: list, position: int, limit: int) -> dict:
    """Découpe une liste déjà triée : {items, next_cursor}."""
    tranche = items[position : position + limit]
    suivant = position + limit if position + limit < len(items) else None
    return {"items": tranche, "next_cursor": encoder_curseur(suivant) if suivant is not None else None}


# --- Interfaces ---------------------------------------------------------------


class DepotClients(Protocol):
    def rechercher(self, tenant_id: str, q: str) -> list[dict]: ...
    def client(self, tenant_id: str, client_id: int) -> dict | None: ...
    def cartes(self, tenant_id: str, client_id: int) -> list[dict]: ...
    def carte(self, tenant_id: str, card_id: str) -> dict | None: ...
    def clients_par_ids(self, tenant_id: str, client_ids: list[int]) -> dict[int, dict]: ...
    def cartes_par_clients(self, tenant_id: str, client_ids: list[int]) -> dict[int, list[str]]: ...
    def bloquer(self, tenant_id: str, card_id: str) -> tuple[str, dict] | None:
        """(FAIT, carte) ; (DEJA_FAIT, carte) si déjà bloquée ; None si inconnue dans cette banque."""
    def demande_rgpd(self, tenant_id: str, client_id: int, type_: str) -> int:
        """Enregistre une demande traitée (type 'acces') dans rgpd_demandes ; renvoie son numéro."""
    def effacer_client(self, tenant_id: str, client_id: int) -> tuple[int, list[str]] | None:
        """En une transaction : demande 'effacement', suppression du client et de ses cartes.
        Renvoie (demande_id, card_ids dissociés) ou None si le client n'existe pas dans cette banque."""


class JournalAudit(Protocol):
    def tracer(self, tenant_id: str, utilisateur: str, role: str, action: str,
               client_id: int | None = None, motif: str | None = None, objet: str | None = None,
               objet_id: str | None = None, ip: str | None = None) -> None: ...
    def lister(self, tenant_id: str, utilisateur: str | None = None, action: str | None = None,
               client_id: int | None = None, depuis: str | None = None, jusqua: str | None = None) -> list[dict]:
        """Du plus récent au plus ancien ; `depuis` / `jusqua` : dates ISO incluses."""


class JournalDecisions(Protocol):
    def enregistrer(self, decision: dict) -> None: ...
    def par_cartes(self, tenant_id: str, card_ids: list[str], depuis_ms: int | None = None,
                   jusqua_ms: int | None = None) -> list[dict]: ...
    def du_jour(self, tenant_id: str, debut_ms: int, fin_ms: int) -> list[dict]: ...


class DepotAlertes(Protocol):
    def ouvertes(self, tenant_id: str, card_ids: list[str] | None = None) -> int: ...
    def par_transactions(self, tenant_id: str, transaction_ids: list[str]) -> dict[str, str]: ...
    def statuts_par_transactions(self, tenant_id: str, transaction_ids: list[str]) -> dict[str, str]: ...
    def ouvertes_par_cartes(self, tenant_id: str, card_ids: list[str]) -> dict[str, int]: ...
    def alertes_par_cartes(self, tenant_id: str, card_ids: list[str]) -> list[dict]:
        """Toutes les alertes de ces cartes, tous statuts (export RGPD)."""
    def effacer_commentaires(self, tenant_id: str, card_ids: list[str]) -> int:
        """Efface le texte libre des analystes (il peut nommer le client) ; renvoie le nombre d'alertes touchées."""
    def lister(self, tenant_id: str, statut: str = "ouverte", card_id: str | None = None,
               depuis: str | None = None) -> list[dict]:
        """Score décroissant puis date de création ; statut « toutes » = sans filtre."""
    def alerte(self, tenant_id: str, alert_id: str) -> dict | None: ...
    def traiter(self, tenant_id: str, alert_id: str, statut: str, commentaire: str | None,
                par: str) -> tuple[str, dict] | None:
        """(FAIT, alerte) ; (DEJA_FAIT, alerte) si déjà traitée ; None si inconnue dans cette banque."""


# --- Calculs communs ------------------------------------------------------------


def stats_decisions(decisions: list[dict]) -> dict:
    """Nombre de décisions, taux de refus et latence p95 (ms)."""
    n = len(decisions)
    refus = sum(1 for d in decisions if d.get("decision") == "refuser")
    latences = [float(d["latence_ms"]) for d in decisions if d.get("latence_ms") is not None]
    if len(latences) >= 2:
        p95 = statistics.quantiles(latences, n=20)[-1]
    else:
        p95 = latences[0] if latences else 0.0
    return {"transactions": n, "taux_fraude": round(refus / n, 4) if n else 0.0, "latence_p95_ms": round(p95, 1)}


# --- Implémentations en mémoire -------------------------------------------------


class ClientsMemoire:
    def __init__(self) -> None:
        self._clients: dict[int, dict] = {}
        self._cartes: dict[str, dict] = {}
        self.demandes: list[dict] = []

    def ajouter_client(self, **client) -> dict:
        self._clients[client["client_id"]] = client
        return client

    def ajouter_carte(self, **carte) -> dict:
        self._cartes[carte["card_id"]] = {"statut": "active", **carte}
        return carte

    def rechercher(self, tenant_id: str, q: str) -> list[dict]:
        q = q.lower()
        return sorted(
            (c for c in self._clients.values() if c["tenant_id"] == tenant_id
             and (q in f"{c['prenom']} {c['nom']}".lower() or q in (c.get("ville") or "").lower()
                  or q == str(c["client_id"]))),
            key=lambda c: c["client_id"],
        )

    def client(self, tenant_id: str, client_id: int) -> dict | None:
        c = self._clients.get(client_id)
        return c if c and c["tenant_id"] == tenant_id else None

    def cartes(self, tenant_id: str, client_id: int) -> list[dict]:
        return sorted((k for k in self._cartes.values() if k["tenant_id"] == tenant_id and k["client_id"] == client_id),
                      key=lambda k: k["card_id"])

    def carte(self, tenant_id: str, card_id: str) -> dict | None:
        k = self._cartes.get(card_id)
        return k if k and k["tenant_id"] == tenant_id else None

    def clients_par_ids(self, tenant_id: str, client_ids) -> dict[int, dict]:
        return {i: c for i in set(client_ids) if (c := self.client(tenant_id, i))}

    def cartes_par_clients(self, tenant_id: str, client_ids) -> dict[int, list[str]]:
        ids = set(client_ids)
        resultat: dict[int, list[str]] = {}
        for k in sorted(self._cartes.values(), key=lambda k: k["card_id"]):
            if k["tenant_id"] == tenant_id and k["client_id"] in ids:
                resultat.setdefault(k["client_id"], []).append(k["card_id"])
        return resultat

    def bloquer(self, tenant_id: str, card_id: str) -> tuple[str, dict] | None:
        k = self.carte(tenant_id, card_id)
        if k is None:
            return None
        if k["statut"] == "bloquee":
            return DEJA_FAIT, k
        k.update(statut="bloquee", modifie_le=maintenant_iso())
        return FAIT, k

    def demande_rgpd(self, tenant_id: str, client_id: int, type_: str) -> int:
        self.demandes.append({"tenant_id": tenant_id, "client_id": client_id, "type": type_, "statut": "traitee",
                              "traitee_le": maintenant_iso()})
        return len(self.demandes)

    def effacer_client(self, tenant_id: str, client_id: int) -> tuple[int, list[str]] | None:
        if self.client(tenant_id, client_id) is None:
            return None
        cartes = [k["card_id"] for k in self.cartes(tenant_id, client_id)]
        for card_id in cartes:
            del self._cartes[card_id]
        del self._clients[client_id]
        return self.demande_rgpd(tenant_id, client_id, "effacement"), cartes


class AuditMemoire:
    def __init__(self) -> None:
        self.lignes: list[dict] = []
        self._dates: list[str] = []

    def tracer(self, tenant_id, utilisateur, role, action, client_id=None, motif=None, objet=None,
               objet_id=None, ip=None) -> None:
        self.lignes.append({"tenant_id": tenant_id, "utilisateur": utilisateur, "role": role, "action": action,
                            "objet": objet, "objet_id": objet_id, "client_id": client_id, "motif": motif, "ip": ip})
        self._dates.append(maintenant_iso())

    def lister(self, tenant_id, utilisateur=None, action=None, client_id=None, depuis=None, jusqua=None) -> list[dict]:
        lignes = []
        for i, (ligne, date) in enumerate(zip(self.lignes, self._dates, strict=True)):
            if (ligne["tenant_id"] == tenant_id and (utilisateur is None or ligne["utilisateur"] == utilisateur)
                    and (action is None or ligne["action"] == action)
                    and (client_id is None or ligne["client_id"] == client_id)
                    and (depuis is None or date[:10] >= depuis) and (jusqua is None or date[:10] <= jusqua)):
                lignes.append({"audit_id": i + 1, **{k: v for k, v in ligne.items() if k != "tenant_id"},
                               "fait_le": date})
        return lignes[::-1]


class DecisionsMemoire:
    def __init__(self) -> None:
        self.decisions: list[dict] = []

    def enregistrer(self, decision: dict) -> None:
        self.decisions.append(dict(decision))

    def par_cartes(self, tenant_id, card_ids, depuis_ms=None, jusqua_ms=None) -> list[dict]:
        cartes = set(card_ids)
        lignes = [d for d in self.decisions if d["tenant_id"] == tenant_id and d["card_id"] in cartes
                  and (depuis_ms is None or d["event_time"] >= depuis_ms)
                  and (jusqua_ms is None or d["event_time"] < jusqua_ms)]
        return sorted(lignes, key=lambda d: -d["event_time"])

    def du_jour(self, tenant_id, debut_ms, fin_ms) -> list[dict]:
        return [d for d in self.decisions if d["tenant_id"] == tenant_id and debut_ms <= d["decide_le"] < fin_ms]


class AlertesMemoire:
    def __init__(self) -> None:
        self.alertes: list[dict] = []

    def ouvertes(self, tenant_id, card_ids=None) -> int:
        cartes = set(card_ids) if card_ids is not None else None
        return sum(1 for a in self.alertes if a["tenant_id"] == tenant_id and a["statut"] == "ouverte"
                   and (cartes is None or a["card_id"] in cartes))

    def par_transactions(self, tenant_id, transaction_ids) -> dict[str, str]:
        ids = set(transaction_ids)
        return {a["transaction_id"]: a["alert_id"] for a in self.alertes
                if a["tenant_id"] == tenant_id and a["transaction_id"] in ids}

    def statuts_par_transactions(self, tenant_id, transaction_ids) -> dict[str, str]:
        ids = set(transaction_ids)
        return {a["transaction_id"]: a["statut"] for a in self.alertes
                if a["tenant_id"] == tenant_id and a["transaction_id"] in ids}

    def ouvertes_par_cartes(self, tenant_id, card_ids) -> dict[str, int]:
        ids, compte = set(card_ids), {}
        for a in self.alertes:
            if a["tenant_id"] == tenant_id and a["statut"] == "ouverte" and a["card_id"] in ids:
                compte[a["card_id"]] = compte.get(a["card_id"], 0) + 1
        return compte

    def lister(self, tenant_id, statut="ouverte", card_id=None, depuis=None) -> list[dict]:
        lignes = [dict(a) for a in self.alertes if a["tenant_id"] == tenant_id
                  and (statut == "toutes" or a["statut"] == statut) and (card_id is None or a["card_id"] == card_id)
                  and (depuis is None or str(a.get("cree_le", ""))[:10] >= depuis)]
        return sorted(lignes, key=lambda a: (-a["score"], a.get("cree_le", "")))

    def alertes_par_cartes(self, tenant_id, card_ids) -> list[dict]:
        ids = set(card_ids)
        return sorted((dict(a) for a in self.alertes if a["tenant_id"] == tenant_id and a["card_id"] in ids),
                      key=lambda a: str(a.get("cree_le", "")))

    def effacer_commentaires(self, tenant_id, card_ids) -> int:
        n, ids = 0, set(card_ids)
        for a in self.alertes:
            if a["tenant_id"] == tenant_id and a["card_id"] in ids and a.get("commentaire"):
                a["commentaire"] = None
                n += 1
        return n

    def alerte(self, tenant_id, alert_id) -> dict | None:
        return next((dict(a) for a in self.alertes if a["tenant_id"] == tenant_id and a["alert_id"] == alert_id), None)

    def traiter(self, tenant_id, alert_id, statut, commentaire, par) -> tuple[str, dict] | None:
        a = next((a for a in self.alertes if a["tenant_id"] == tenant_id and a["alert_id"] == alert_id), None)
        if a is None:
            return None
        if a["statut"] != "ouverte":
            return DEJA_FAIT, dict(a)
        a.update(statut=statut, commentaire=commentaire, traitee_par=par, traitee_le=maintenant_iso())
        return FAIT, dict(a)
