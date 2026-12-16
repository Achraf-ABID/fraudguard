"""État des cartes dans Redis (M2-05), selon docs/redis_keys.md.

Deux allers-retours par paiement : une lecture groupée (fiche, historique, taux) et une
écriture atomique (MULTI) de l'historique.
"""

from __future__ import annotations

import os
import re
import time

from api.cartes import (
    MAX_PAIEMENTS,
    TRENTE_JOURS_MS,
    EtatIndisponible,
    historique_avant,
    lire_seuils,
    membre,
    profil_affiche,
)

DUREE_HISTORIQUE_S = 31 * 24 * 3600
_TENANT = re.compile(r"^[a-z0-9-]{1,40}$")


# --- Clés (docs/redis_keys.md § 3) ----------------------------------------------------


def _verifier(tenant_id: str, card_id: str | None = None) -> None:
    if not _TENANT.match(tenant_id or ""):
        raise ValueError(f"tenant_id invalide : {tenant_id!r}")
    if card_id is not None and (not card_id or ":" in card_id or len(card_id) > 128):
        raise ValueError("card_id invalide")


def cle_carte(tenant_id: str, card_id: str) -> str:
    _verifier(tenant_id, card_id)
    return f"{tenant_id}:carte:{card_id}"


def cle_tx(tenant_id: str, card_id: str) -> str:
    return cle_carte(tenant_id, card_id) + ":tx"


def cle_seuils(tenant_id: str) -> str:
    _verifier(tenant_id)
    return f"{tenant_id}:config:seuils"


def cle_taux(tenant_id: str, type_: str) -> str:
    _verifier(tenant_id)
    if type_ not in ("commercant", "categorie"):
        raise ValueError(f"type de taux inconnu : {type_}")
    return f"{tenant_id}:taux:{type_}"


def _texte(v):
    return v.decode() if isinstance(v, bytes) else v


def _taux(v) -> float | None:
    return float(_texte(v)) if v is not None else None


class EtatCartesRedis:
    """Implémente api.cartes.EtatCartes. Toute panne Redis devient EtatIndisponible (-> 503)."""

    def __init__(self, client) -> None:
        self.r = client

    @classmethod
    def depuis_url(cls, url: str | None = None, delai: float = 0.5) -> EtatCartesRedis:
        """`delai` : 0,5 s pour l'API (échouer vite, 503) ; plus long pour l'amorçage par lots à distance."""
        import redis

        return cls(redis.Redis.from_url(url or os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                                        socket_timeout=delai, socket_connect_timeout=delai))

    def _executer(self, fonction):
        from redis.exceptions import RedisError

        try:
            return fonction()
        except RedisError as exc:
            raise EtatIndisponible(f"Redis indisponible : {exc}") from exc

    def ping(self) -> bool:
        try:
            return bool(self._executer(self.r.ping))
        except EtatIndisponible:
            return False

    # Lecture groupée --------------------------------------------------------------------
    def contexte(self, tenant_id: str, tx) -> dict:
        def lire():
            p = self.r.pipeline(transaction=False)
            p.hgetall(cle_carte(tenant_id, tx.card_id))
            p.zrangebyscore(cle_tx(tenant_id, tx.card_id), f"({tx.event_time - TRENTE_JOURS_MS}", tx.event_time,
                            withscores=True)
            p.hget(cle_taux(tenant_id, "commercant"), tx.merchant)
            p.hget(cle_taux(tenant_id, "categorie"), tx.category)
            p.hgetall(cle_seuils(tenant_id))
            return p.execute()

        fiche, entrees, t_com, t_cat, seuils = self._executer(lire)
        fiche = {_texte(k): _texte(v) for k, v in fiche.items()} or None
        entrees = [(int(score), _texte(m)) for m, score in entrees]
        return {
            "fiche": fiche,
            "historique": historique_avant(entrees, tx.event_time, tx.transaction_id),
            "taux_commercant": _taux(t_com),
            "taux_categorie": _taux(t_cat),
            "seuils": lire_seuils({_texte(k): _texte(v) for k, v in seuils.items()}),
        }

    # Écriture atomique -----------------------------------------------------------------
    def enregistrer(self, tenant_id: str, tx) -> None:
        cle = cle_tx(tenant_id, tx.card_id)

        def ecrire():
            p = self.r.pipeline(transaction=True)
            p.zadd(cle, {membre(tx): tx.event_time})
            # Par rapport au paiement lui-même (≤ dernier paiement) : ne retire jamais un paiement encore utile.
            p.zremrangebyscore(cle, "-inf", tx.event_time - TRENTE_JOURS_MS)
            p.zremrangebyrank(cle, 0, -(MAX_PAIEMENTS + 1))
            p.expire(cle, DUREE_HISTORIQUE_S)
            p.execute()

        self._executer(ecrire)

    def enregistrer_lot(self, tenant_id: str, transactions, paquet: int = 2000) -> int:
        """Amorçage : mêmes écritures que `enregistrer`, groupées par paquets (un aller-retour par paquet)."""
        n = 0
        p = self.r.pipeline(transaction=False)
        for tx in transactions:
            cle = cle_tx(tenant_id, tx.card_id)
            p.zadd(cle, {membre(tx): tx.event_time})
            p.zremrangebyscore(cle, "-inf", tx.event_time - TRENTE_JOURS_MS)
            p.expire(cle, DUREE_HISTORIQUE_S)
            n += 1
            if n % paquet == 0:
                self._executer(p.execute)
        self._executer(p.execute)
        return n

    # Profil affiché ----------------------------------------------------------------------
    def profil(self, tenant_id: str, card_id: str) -> dict | None:
        def lire():
            p = self.r.pipeline(transaction=False)
            p.hgetall(cle_carte(tenant_id, card_id))
            p.zrange(cle_tx(tenant_id, card_id), 0, -1, withscores=True)
            return p.execute()

        fiche, entrees = self._executer(lire)
        fiche = {_texte(k): _texte(v) for k, v in fiche.items()} or None
        return profil_affiche(fiche, [(int(s), _texte(m)) for m, s in entrees])

    def effacer_carte(self, tenant_id: str, card_id: str) -> int:
        """RGPD : fiche et historique de la carte (Debezium supprime aussi la fiche, M1-07)."""
        return int(self._executer(lambda: self.r.delete(cle_carte(tenant_id, card_id), cle_tx(tenant_id, card_id))))

    # Seuils de la banque (docs/redis_keys.md, clé 5) ---------------------------------------
    def seuils(self, tenant_id: str) -> dict | None:
        brut = self._executer(lambda: self.r.hgetall(cle_seuils(tenant_id)))
        return lire_seuils({_texte(k): _texte(v) for k, v in brut.items()})

    def definir_seuils(self, tenant_id: str, seuils: dict) -> None:
        valeurs = {k: str(v) for k, v in seuils.items() if v is not None}
        self._executer(lambda: self.r.hset(cle_seuils(tenant_id), mapping=valeurs))

    # Fiche et taux -------------------------------------------------------------------------
    def definir(self, tenant_id: str, card_id: str, **fiche) -> None:
        valeurs = {k: str(v) for k, v in fiche.items() if v is not None}
        valeurs["modifie_le"] = str(int(time.time() * 1000))
        self._executer(lambda: self.r.hset(cle_carte(tenant_id, card_id), mapping=valeurs))

    def lire_taux(self, tenant_id: str, type_: str) -> dict[str, float]:
        """Toute la table (clé 3 ou 4) : sert à POST /upload, qui rejoue un fichier hors de Redis (M5-07)."""
        brut = self._executer(lambda: self.r.hgetall(cle_taux(tenant_id, type_)))
        return {_texte(k): _taux(v) for k, v in brut.items()}

    def definir_taux(self, tenant_id: str, type_: str, taux: dict[str, float], paquet: int = 1000) -> None:
        """Remplacement en bloc (docs/redis_keys.md § 3.3) : utilisé par l'export Gold (M3) et les tests."""
        cle = cle_taux(tenant_id, type_)
        nouvelle = cle + ":nouveau"

        def ecrire():
            self.r.delete(nouvelle)
            items = list(taux.items())
            for i in range(0, len(items), paquet):
                self.r.hset(nouvelle, mapping={k: repr(float(v)) for k, v in items[i:i + paquet]})
            if items:
                self.r.rename(nouvelle, cle)
            else:
                self.r.delete(cle)

        self._executer(ecrire)
