"""Extrait les clients et leurs cartes du fichier Sparkov (M1-05).

Ce module ne dépend d'aucune bibliothèque externe : il est testé seul en CI.
Sparkov contient environ 1 000 cartes ; chaque carte appartient à un client fictif
dont l'identité (nom, adresse, date de naissance, métier) est répétée sur chaque ligne.
On garde une seule fiche par carte.
"""

from datetime import date

from ingestion.transform import card_id

# Fin de la période Sparkov : l'âge est calculé à cette date
DATE_REFERENCE = date(2020, 12, 31)

COLONNES_CLIENT = ("cc_num", "first", "last", "street", "city", "state", "zip", "dob", "job")


def age(dob: str, reference: date = DATE_REFERENCE) -> int:
    """'1988-03-09' -> âge en années pleines à la date de référence."""
    naissance = date.fromisoformat(dob.strip())
    avant_anniversaire = (reference.month, reference.day) < (naissance.month, naissance.day)
    return reference.year - naissance.year - avant_anniversaire


def tranche_age(dob: str, reference: date = DATE_REFERENCE) -> str:
    """Tranche d'âge utile au modèle, sans révéler la date de naissance."""
    a = age(dob, reference)
    if a < 30:
        return "18-29"
    if a >= 70:
        return "70+"
    debut = a // 10 * 10
    return f"{debut}-{debut + 9}"


def extraire_clients(lignes, sel: str) -> list[dict]:
    """Une fiche par carte, dans l'ordre de première apparition dans le fichier."""
    fiches = {}
    for ligne in lignes:
        manquantes = [c for c in COLONNES_CLIENT if c not in ligne]
        if manquantes:
            raise KeyError(f"colonnes Sparkov manquantes : {', '.join(manquantes)}")
        cc_num = str(ligne["cc_num"]).strip()
        if cc_num in fiches:
            continue
        fiches[cc_num] = {
            "card_id": card_id(cc_num, sel),
            "derniers_4": cc_num[-4:],
            "prenom": ligne["first"],
            "nom": ligne["last"],
            "adresse": f'{ligne["street"]}, {ligne["zip"]} {ligne["city"]}, {ligne["state"]}',
            "date_naissance": ligne["dob"],
            "metier": ligne["job"],
            "ville": ligne["city"],
            "tranche_age": tranche_age(ligne["dob"]),
        }
    return list(fiches.values())
