"""Verdict du test de charge (M1-08) à partir des statistiques de Locust (option --csv).

« Terminé quand : 500 tx/s tenues, p95 < 200 ms. » On exige aussi moins de 1 % d'erreurs.

    python -m tests.load.verifier tests/load/resultats/charge_stats.csv
    python -m tests.load.verifier tests/load/resultats/charge_stats.csv --debit 500 --p95 200 --rapport resultat.md

Code de sortie 0 si les trois critères sont tenus, 1 sinon.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

CIBLE_DEBIT = 500.0   # paiements par seconde
CIBLE_P95 = 200.0     # millisecondes
MAX_ERREURS = 0.01    # 1 %


def lire(chemin: Path, nom: str = "/score") -> dict:
    """La ligne de /score dans le fichier *_stats.csv de Locust."""
    with open(chemin, encoding="utf-8", newline="") as f:
        for ligne in csv.DictReader(f):
            if ligne.get("Name") == nom:
                requetes = int(ligne["Request Count"])
                return {
                    "requetes": requetes,
                    "erreurs": int(ligne["Failure Count"]),
                    "debit": float(ligne["Requests/s"]),
                    "p50": float(ligne["50%"]),
                    "p95": float(ligne["95%"]),
                    "p99": float(ligne["99%"]),
                    "max": float(ligne["Max Response Time"]),
                }
    raise ValueError(f"pas de ligne « {nom} » dans {chemin}")


def juger(stats: dict, debit: float = CIBLE_DEBIT, p95: float = CIBLE_P95,
          erreurs: float = MAX_ERREURS) -> list[tuple[str, bool, str]]:
    """Les trois critères : (libellé, tenu ?, mesure)."""
    part = stats["erreurs"] / stats["requetes"] if stats["requetes"] else 1.0
    return [
        (f"débit ≥ {debit:g} paiements/s", stats["debit"] >= debit, f"{stats['debit']:.0f} /s"),
        (f"p95 < {p95:g} ms", stats["p95"] < p95, f"{stats['p95']:.0f} ms"),
        (f"erreurs < {100 * erreurs:g} %", part < erreurs, f"{100 * part:.2f} %"),
    ]


def rapport(stats: dict, criteres: list) -> str:
    lignes = ["| Critère | Mesure | Tenu |", "|---|---|---|"]
    lignes += [f"| {nom} | {mesure} | {'oui' if ok else 'NON'} |" for nom, ok, mesure in criteres]
    lignes += ["", (f"{stats['requetes']} paiements envoyés ; temps de réponse : médiane {stats['p50']:.0f} ms, "
                    f"p95 {stats['p95']:.0f} ms, p99 {stats['p99']:.0f} ms, max {stats['max']:.0f} ms.")]
    return "\n".join(lignes)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Verdict du test de charge de /score (M1-08)")
    p.add_argument("stats", type=Path, help="fichier *_stats.csv écrit par locust --csv")
    p.add_argument("--debit", type=float, default=CIBLE_DEBIT)
    p.add_argument("--p95", type=float, default=CIBLE_P95)
    p.add_argument("--rapport", type=Path, help="fichier Markdown où écrire le tableau")
    args = p.parse_args(argv)
    try:
        stats = lire(args.stats)
    except (OSError, ValueError, KeyError) as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return 2
    criteres = juger(stats, args.debit, args.p95)
    texte = rapport(stats, criteres)
    print(texte)
    if args.rapport:
        args.rapport.write_text(texte + "\n", encoding="utf-8")
    ok = all(tenu for _, tenu, _ in criteres)
    print("\nTest de charge : OK" if ok else "\nTest de charge : ÉCHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
