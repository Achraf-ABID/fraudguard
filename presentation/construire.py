"""Assemble la présentation de l'équipe en une seule page HTML, lisible hors ligne.

    python presentation/construire.py            # écrit presentation/FraudGuard_presentation.html
    python presentation/construire.py -o x.html  # ailleurs

Sources (chacun modifie sa partie, sans toucher à celles des autres) :
    modele.html          la page : en-tête, scène 1920 × 1080, barre de navigation
    style.css            les styles partagés
    navigation.js        flèches, clics, notes, plein écran
    parties/*.html       les slides, dans l'ordre des noms de fichiers (00-ouverture, m1-…, m5-…)
    images/*.png         les figures, appelées {{nom}} dans une partie (sans .png)

La page produite contient tout (images en base64) : elle s'ouvre par un double-clic, sans serveur ni Internet
(les polices Google se rabattent sur Segoe UI ou Arial hors ligne). Elle n'est pas versionnée.
"""

from __future__ import annotations

import argparse
import base64
import re
from pathlib import Path

ICI = Path(__file__).resolve().parent
SORTIE = ICI / "FraudGuard_presentation.html"
INSECABLE = " "
# Typographie française : espace insécable avant : ; ? ! % € $ », après «, et dans les nombres (1 852 394)
REMPLACEMENTS = (
    (" %", INSECABLE + "%"), (" €", INSECABLE + "€"), (" $", INSECABLE + "$"), ("« ", "«" + INSECABLE),
    (" »", INSECABLE + "»"), (" :", INSECABLE + ":"), (" ;", INSECABLE + ";"), (" ?", INSECABLE + "?"),
    (" !", INSECABLE + "!"), (" →", INSECABLE + "→"), ("← ", "←" + INSECABLE),
    ("3-D Secure", "3‑D" + INSECABLE + "Secure"),
)


def insecables(texte: str) -> str:
    """Espaces insécables du français dans un texte (jamais dans les balises, styles ou scripts)."""
    texte = re.sub(r"(?<=\d) (?=\d{3}\b)", INSECABLE, texte)
    for avant, apres in REMPLACEMENTS:
        texte = texte.replace(avant, apres)
    return texte


def typographie(html: str) -> str:
    morceaux = re.split(r"(<style>.*?</style>|<script>.*?</script>|<!--.*?-->|<[^>]+>)", html, flags=re.DOTALL)
    html = "".join(m if m.startswith("<") else insecables(m) for m in morceaux)
    return html.replace(" <span>→</span>", INSECABLE + "<span>→</span>")  # la flèche reste avec son titre


def images(html: str, dossier: Path) -> str:
    def remplacer(m: re.Match) -> str:
        chemin = dossier / f"{m.group(1)}.png"
        if not chemin.is_file():
            raise FileNotFoundError(f"image introuvable : images/{m.group(1)}.png")
        return "data:image/png;base64," + base64.b64encode(chemin.read_bytes()).decode()

    return re.sub(r"\{\{([A-Za-z0-9_-]+)\}\}", remplacer, html)


def parties(dossier: Path = ICI) -> list[Path]:
    return sorted((dossier / "parties").glob("*.html"))


def construire(dossier: Path = ICI) -> str:
    """Renvoie la page complète."""
    corps = "\n\n".join(p.read_text(encoding="utf-8") for p in parties(dossier))
    corps = images(typographie(corps), dossier / "images")
    page = (dossier / "modele.html").read_text(encoding="utf-8")
    page = page.replace("/*STYLE*/", (dossier / "style.css").read_text(encoding="utf-8"))
    page = page.replace("/*NAVIGATION*/", "{\n" + (dossier / "navigation.js").read_text(encoding="utf-8") + "}")
    return page.replace("<!--PARTIES-->", corps)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Assemble la présentation FraudGuard en une page HTML.")
    p.add_argument("-o", "--sortie", type=Path, default=SORTIE)
    args = p.parse_args(argv)
    html = construire()
    args.sortie.write_text(html, encoding="utf-8")
    n = len(re.findall(r'<section class="slide', html))
    print(f"{args.sortie} : {n} slides, {len(html) // 1024} Ko. Ouvrir ce fichier dans le navigateur.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
