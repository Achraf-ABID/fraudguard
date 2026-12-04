"""Validation d'un CSV importé sur la page « Importer un fichier » (M1-06).

Un fichier invalide est refusé avec des messages clairs, en français, qui
indiquent la ligne et la colonne en cause. Utilisé par l'API (/upload, M2)
avant de calculer les décisions. Aucune dépendance externe.

Ligne de commande :
    python -m ingestion.validation mon_fichier.csv
"""

import csv
import io
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ingestion.transform import COLONNES_REQUISES, FORMAT_DATE

CATEGORIES_SPARKOV = {
    "entertainment",
    "food_dining",
    "gas_transport",
    "grocery_net",
    "grocery_pos",
    "health_fitness",
    "home",
    "kids_pets",
    "misc_net",
    "misc_pos",
    "personal_care",
    "shopping_net",
    "shopping_pos",
    "travel",
}

MAX_LIGNES = 100_000
MAX_ERREURS = 20


@dataclass
class Rapport:
    """Résultat de la validation, prêt à être affiché sur le site."""

    lignes: int = 0
    a_etiquette: bool = False
    erreurs: list[str] = field(default_factory=list)
    avertissements: list[str] = field(default_factory=list)

    @property
    def valide(self) -> bool:
        return not self.erreurs

    def resume(self) -> str:
        if self.valide:
            texte = f"Fichier valide : {self.lignes} transactions."
            if self.a_etiquette:
                texte += " La colonne is_fraud est présente : les métriques seront calculées."
            return texte
        return f"Fichier refusé : {len(self.erreurs)} erreur(s). " + " ".join(self.erreurs[:3])


def _nombre(valeur: str, mini: float | None = None, maxi: float | None = None) -> bool:
    try:
        x = float(valeur)
    except (TypeError, ValueError):
        return False
    return (mini is None or x >= mini) and (maxi is None or x <= maxi)


def _erreurs_ligne(n: int, ligne: dict, etiquette: bool) -> list[str]:
    e = []
    try:
        datetime.strptime((ligne["trans_date_trans_time"] or "").strip(), FORMAT_DATE).replace(tzinfo=UTC)
    except ValueError:
        e.append(f"Ligne {n} : date « {ligne['trans_date_trans_time']} » invalide (attendu AAAA-MM-JJ HH:MM:SS).")
    cc = (ligne["cc_num"] or "").strip()
    # Sparkov contient des cartes Maestro à 11 chiffres (ex. 60416207185) : 11 à 19 chiffres (M5-07)
    if not (cc.isdigit() and 11 <= len(cc) <= 19):
        e.append(f"Ligne {n} : numéro de carte invalide (11 à 19 chiffres attendus).")
    if not _nombre(ligne["amt"], 0):
        e.append(f"Ligne {n} : montant « {ligne['amt']} » invalide (nombre positif attendu).")
    for col, mini, maxi in (("lat", -90, 90), ("merch_lat", -90, 90), ("long", -180, 180), ("merch_long", -180, 180)):
        if not _nombre(ligne[col], mini, maxi):
            e.append(f"Ligne {n} : {col} « {ligne[col]} » invalide (entre {mini} et {maxi}).")
    pop = (ligne["city_pop"] or "").strip()
    if not pop.isdigit():
        e.append(f"Ligne {n} : city_pop « {ligne['city_pop']} » invalide (entier positif attendu).")
    for col in ("trans_num", "merchant", "category"):
        if not (ligne[col] or "").strip():
            e.append(f"Ligne {n} : {col} est vide.")
    if etiquette and (ligne.get("is_fraud") or "").strip() not in {"0", "1"}:
        e.append(f"Ligne {n} : is_fraud « {ligne.get('is_fraud')} » invalide (0 ou 1 attendu).")
    return e


def valider_csv(contenu: bytes | str, max_lignes: int = MAX_LIGNES) -> Rapport:
    """Vérifie un CSV au format Sparkov. Accepte le contenu brut (bytes) ou du texte."""
    rapport = Rapport()

    if isinstance(contenu, bytes):
        try:
            contenu = contenu.decode("utf-8-sig")
        except UnicodeDecodeError:
            rapport.erreurs.append("Le fichier n'est pas en UTF-8. Enregistre-le en « CSV UTF-8 ».")
            return rapport
    contenu = contenu.lstrip("﻿")
    if not contenu.strip():
        rapport.erreurs.append("Le fichier est vide.")
        return rapport

    lecteur = csv.DictReader(io.StringIO(contenu, newline=""))
    entetes = [c.strip() for c in (lecteur.fieldnames or [])]
    lecteur.fieldnames = entetes
    manquantes = [c for c in COLONNES_REQUISES if c not in entetes]
    if manquantes:
        rapport.erreurs.append(
            f"Colonnes manquantes : {', '.join(manquantes)}. Le fichier doit être au format Sparkov."
        )
        return rapport
    rapport.a_etiquette = "is_fraud" in entetes

    inconnues = set()
    for n, ligne in enumerate(lecteur, start=2):  # ligne 1 = en-têtes
        rapport.lignes += 1
        if rapport.lignes > max_lignes:
            rapport.erreurs.append(f"Trop de lignes : {max_lignes} transactions au maximum par fichier.")
            break
        if None in ligne:
            rapport.erreurs.append(f"Ligne {n} : trop de valeurs par rapport aux en-têtes.")
        elif any(v is None for v in ligne.values()):
            rapport.erreurs.append(f"Ligne {n} : valeurs manquantes par rapport aux en-têtes.")
        else:
            rapport.erreurs.extend(_erreurs_ligne(n, ligne, rapport.a_etiquette))
            categorie = (ligne["category"] or "").strip()
            if categorie and categorie not in CATEGORIES_SPARKOV:
                inconnues.add(categorie)
        if len(rapport.erreurs) >= MAX_ERREURS:
            rapport.erreurs = rapport.erreurs[:MAX_ERREURS]
            rapport.erreurs.append(f"Plus de {MAX_ERREURS} erreurs : vérification arrêtée.")
            break

    if rapport.lignes == 0 and not rapport.erreurs:
        rapport.erreurs.append("Le fichier ne contient aucune transaction (seulement les en-têtes).")
    if inconnues:
        rapport.avertissements.append(
            f"Catégories inconnues de Sparkov : {', '.join(sorted(inconnues))}. "
            "Le modèle risque d'être moins fiable sur ces transactions."
        )
    return rapport


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("Usage : python -m ingestion.validation fichier.csv", file=sys.stderr)
        return 2
    with open(argv[0], "rb") as f:
        rapport = valider_csv(f.read())
    print(rapport.resume())
    for message in rapport.erreurs + rapport.avertissements:
        print(f"- {message}")
    return 0 if rapport.valide else 1


if __name__ == "__main__":
    sys.exit(main())
