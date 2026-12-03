"""Les 5 scénarios de fraude de la démo (M5-06), pour la page Scénarios (M4-06).

Chaque scénario est une suite de paiements sur une carte de test, construite à partir des schémas
observés dans Sparkov (docs/donnees.md § 6) :

    1. normal         une journée ordinaire                           -> tout est accepté
    2. nuit_en_ligne  gros achat en ligne en pleine nuit              -> alerte
    3. episode        carte compromise : ~8 achats en 2 jours, la nuit -> alertes de plus en plus fortes
    4. petits_montants petits paiements de nuit en ligne (test de carte) -> alerte
    5. vacances       gros achats en journée, loin de chez soi        -> accepté (pas de fausse alerte)

Le scénario 5 montre une limite assumée : dans Sparkov la distance n'apporte rien (EDA), donc un voyage
légitime n'est pas pénalisé.

Chaque scénario commence par un **historique** de paiements ordinaires sur 30 jours (la carte a un passé,
comme une vraie carte), puis les **étapes** à montrer. La page envoie tout à POST /score, dans l'ordre, et
n'affiche que les étapes. Chaque étape porte la décision attendue : `accepter` ou `alerte` (3ds ou refuser).

Heure : comme pour Sparkov, l'heure du paiement est l'heure LOCALE du porteur, transmise telle quelle dans
`event_time` (lu comme UTC par l'API). Ne pas convertir en heure de Paris (docs/donnees.md § 5).

Ce module n'utilise que la bibliothèque standard : la page Streamlit peut l'importer.

    from ml.scenarios import SCENARIOS, construire
    paiements = construire("nuit_en_ligne")   # liste de {"tx": {...}, "role": ..., "attendu": ...}

Vérification avec le vrai modèle : python -m ml.scenarios  (-> ml/resultats/scenarios.md)
"""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

# Valeurs typiques de Sparkov (porteur fictif en Caroline du Nord, petite ville)
LAT, LONG, CITY_POP = 35.6, -79.8, 3_495
HABITUEL = (  # (catégorie, montant min, max, commerçant) : paiements ordinaires de l'historique
    ("grocery_pos", 25, 90, "fraud_Kilback LLC"),
    ("gas_transport", 30, 70, "fraud_Kutch, Hermiston and Farrell"),
    ("food_dining", 12, 45, "fraud_Bahringer, Schoen and Corkery"),
    ("home", 15, 80, "fraud_Lockman Ltd"),
    ("health_fitness", 10, 50, "fraud_Schmidt-Larkin"),
)

SCENARIOS: dict[str, dict] = {
    "normal": {
        "titre": "Une journée normale",
        "texte": "Courses, essence, restaurant : des montants habituels, en journée, chez les commerçants de "
                 "toujours.",
        "icone": "coffee", "teinte": "menthe",
        "etapes": [  # (heures avant maintenant, heure locale, montant, catégorie, commerçant, distance, attendu)
            (8, 9, 62.4, "grocery_pos", "fraud_Kilback LLC", 8, "accepter"),
            (5, 12, 41.0, "gas_transport", "fraud_Kutch, Hermiston and Farrell", 12, "accepter"),
            (1, 19, 28.5, "food_dining", "fraud_Bahringer, Schoen and Corkery", 6, "accepter"),
        ],
    },
    "nuit_en_ligne": {
        "titre": "Gros achat en ligne la nuit",
        "texte": "Une carte aux petits achats de journée paie soudain 950 $ en ligne à 2 h du matin.",
        "icone": "moon-stars", "teinte": "lavande",
        "etapes": [
            (20, 11, 35.2, "grocery_pos", "fraud_Kilback LLC", 8, "accepter"),
            (0, 2, 949.0, "shopping_net", "fraud_Kozey-Boehm", 90, "alerte"),
        ],
    },
    "episode": {
        "titre": "Carte compromise",
        "texte": "Le schéma typique de Sparkov : une dizaine de gros achats en deux jours, surtout la nuit, en "
                 "ligne et en supermarché.",
        "icone": "credit-card", "teinte": "rose",
        "etapes": [
            (46, 23, 312.0, "shopping_net", "fraud_Kozey-Boehm", 70, "alerte"),
            (44, 1, 868.0, "misc_net", "fraud_Kuhn LLC", 85, "alerte"),
            (40, 22, 294.0, "grocery_pos", "fraud_Rippin, Kub and Mann", 40, "alerte"),
            (26, 23, 1024.0, "shopping_net", "fraud_Kozey-Boehm", 70, "alerte"),
            (22, 2, 755.0, "shopping_pos", "fraud_Kris-Weimann", 55, "alerte"),
            (20, 3, 342.0, "grocery_pos", "fraud_Rippin, Kub and Mann", 40, "alerte"),
            (3, 22, 911.0, "misc_net", "fraud_Kuhn LLC", 85, "alerte"),
            (1, 0, 1180.0, "shopping_net", "fraud_Kozey-Boehm", 70, "alerte"),
        ],
    },
    "petits_montants": {
        "titre": "Petits paiements de nuit",
        "texte": "L'autre visage de la fraude Sparkov : plusieurs petits paiements en ligne au milieu de la nuit, "
                 "pour tester la carte.",
        "icone": "coins", "teinte": "beurre",
        "etapes": [
            (3, 23, 8.9, "misc_net", "fraud_Kuhn LLC", 85, "alerte"),
            (2, 0, 14.2, "grocery_net", "fraud_Heller-Langosh", 60, "alerte"),
            (1, 1, 6.5, "misc_net", "fraud_Kuhn LLC", 85, "alerte"),
            (0, 2, 19.8, "shopping_net", "fraud_Kozey-Boehm", 90, "alerte"),
        ],
    },
    "vacances": {
        "titre": "Vacances loin de chez soi",
        "texte": "Hôtel et restaurants en journée, à 800 km du domicile : légitime, et le modèle ne doit pas "
                 "bloquer le client.",
        "icone": "plane", "teinte": "ciel",
        "etapes": [
            (30, 15, 186.0, "travel", "fraud_Ritchie, Bradtke and Stiedemann", 820, "accepter"),
            (26, 19, 58.0, "food_dining", "fraud_Kassulke PLC", 815, "accepter"),
            (6, 13, 44.5, "food_dining", "fraud_Kassulke PLC", 818, "accepter"),
        ],
    },
}


def _instant(maintenant: datetime, heures_avant: float, heure: int | None) -> datetime:
    t = maintenant - timedelta(hours=heures_avant)
    if heure is not None:  # même jour que t, à l'heure locale voulue (sans revenir dans le futur)
        t = t.replace(hour=heure, minute=12, second=0, microsecond=0)
        if t > maintenant:
            t -= timedelta(days=1)
    return t


def _paiement(carte, t: datetime, montant, categorie, commercant, distance) -> dict:
    """Message au format du contrat Kafka / POST /score (contracts/transaction.avsc)."""
    return {
        "transaction_id": uuid.uuid4().hex, "card_id": carte,
        "event_time": int(t.replace(tzinfo=UTC).timestamp() * 1000),  # heure locale transmise telle quelle
        "amount": float(montant), "category": categorie, "merchant": commercant,
        "merch_lat": LAT, "merch_long": LONG, "distance_km": float(distance), "city_pop": CITY_POP,
        "schema_version": 1,
    }


def historique(carte: str, debut: datetime, fin: datetime, graine: int = 0, par_jour: float = 2.0) -> list[dict]:
    """Paiements ordinaires (journée, montants habituels) entre debut et fin."""
    rng = random.Random(graine)
    jours = max(1, (fin - debut).days)
    sortie = []
    for k in range(int(jours * par_jour)):
        jour = debut + timedelta(days=k / par_jour)
        t = jour.replace(hour=rng.randint(8, 20), minute=rng.randint(0, 59), second=0, microsecond=0)
        if not debut <= t < fin:
            continue
        cat, lo, hi, com = rng.choice(HABITUEL)
        sortie.append(_paiement(carte, t, round(rng.uniform(lo, hi), 2), cat, com, rng.uniform(2, 25)))
    return sorted(sortie, key=lambda p: p["event_time"])


def construire(nom: str, maintenant: datetime | None = None, carte: str | None = None) -> list[dict]:
    """Paiements du scénario, dans l'ordre : [{"tx": ..., "role": "historique"|"etape", "attendu": ...}]."""
    s = SCENARIOS[nom]
    maintenant = (maintenant or datetime.now(UTC)).replace(tzinfo=None)
    carte = carte or f"scenario-{nom}-{uuid.uuid4().hex[:8]}"
    etapes = [(_instant(maintenant, h, heure), m, cat, com, d, att) for h, heure, m, cat, com, d, att in s["etapes"]]
    etapes.sort(key=lambda e: e[0])
    premier = etapes[0][0]
    passe = historique(carte, premier - timedelta(days=30), premier - timedelta(hours=2), graine=len(nom))
    sortie = [{"tx": p, "role": "historique", "attendu": None} for p in passe]
    sortie += [{"tx": _paiement(carte, t, m, cat, com, d), "role": "etape", "attendu": att}
               for t, m, cat, com, d, att in etapes]
    return sortie


# ------------------------------------------------------------------ vérification avec le modèle

def rejouer(nom: str, modele, seuils: dict, maintenant: datetime | None = None) -> list[dict]:
    """Rejoue un scénario comme l'API (features en ligne puis modèle), renvoie les décisions des étapes."""
    from ml.features import ProfilCarte
    from ml.modele import _tx_en_dict

    profil = ProfilCarte()
    resultats = []
    for p in construire(nom, maintenant):
        tx = _tx_en_dict(p["tx"])
        valeurs = profil.features(tx)
        if p["role"] == "etape":
            score, raisons = modele.evaluer(p["tx"], {"features": valeurs})
            decision = ("accepter" if score < seuils["seuil_3ds"] else
                        "3ds" if score < seuils["seuil_refus"] else "refuser")
            obtenu = "accepter" if decision == "accepter" else "alerte"
            resultats.append({"montant": tx["amount"], "categorie": tx["category"], "heure": tx["event_time"].hour,
                              "score": score, "decision": decision, "attendu": p["attendu"],
                              "conforme": obtenu == p["attendu"], "raison": raisons[0]["libelle"] if raisons else ""})
        profil.ajouter(tx)
    return resultats


def main(argv=None) -> int:
    import argparse
    import os
    from pathlib import Path

    p = argparse.ArgumentParser(description="Vérifie les 5 scénarios avec le modèle champion.")
    p.add_argument("--tracking-uri", default=os.getenv("MLFLOW_TRACKING_URI"))
    p.add_argument("--sortie", type=Path, default=Path(__file__).resolve().parent / "resultats" / "scenarios.md")
    args = p.parse_args(argv)

    from ml.modele import ModeleFraudGuard
    from ml.train import TRACKING_LOCAL

    modele = ModeleFraudGuard.charger(tracking_uri=args.tracking_uri or TRACKING_LOCAL)
    seuils = getattr(modele, "seuils_recommandes", None) or {"seuil_3ds": 0.50, "seuil_refus": 0.85}
    maintenant = datetime(2020, 12, 15, 12, 0, tzinfo=UTC)  # date fixe : résultats reproductibles
    intro = (f"Seuils : 3-D Secure dès {seuils['seuil_3ds']:.2f}, refus dès {seuils['seuil_refus']:.2f}. "
             "Chaque carte a d'abord 30 jours de paiements ordinaires.")
    lignes = [f"# Les 5 scénarios de démo (M5-06) — modèle {modele.version}", "", intro, ""]
    total = conformes = 0
    for nom, s in SCENARIOS.items():
        res = rejouer(nom, modele, seuils, maintenant)
        lignes += [f"## {s['titre']} (`{nom}`)", "", s["texte"], "",
                   "| Heure | Montant | Catégorie | Score | Décision | Attendu | Raison principale |",
                   "|---:|---:|---|---:|---|---|---|"]
        for r in res:
            ok = "✅" if r["conforme"] else "❌"
            lignes.append(f"| {r['heure']} h | {r['montant']:,.2f} $ | {r['categorie']} | {r['score']:.3f} | "
                          f"{r['decision']} | {r['attendu']} {ok} | {r['raison']} |")
            total += 1
            conformes += r["conforme"]
        lignes.append("")
    lignes.insert(4, f"**{conformes} étapes sur {total} se comportent comme attendu.**\n")
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    print("\n".join(lignes))
    return 0 if conformes == total else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
