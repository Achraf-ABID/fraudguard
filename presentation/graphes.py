"""Redessine les graphes de la partie M5 qui viennent des résultats du dépôt (aucune donnée lue).

    python presentation/graphes.py

- images/eda_<variable>.png : taux de fraude par variable, depuis ml/resultats/eda.md (M5-01) ;
- images/shap_parts.png : part de l'importance SHAP des 12 premières features, depuis ml/resultats/modele_v1.md (M5-04).

Les autres images (courbes précision-rappel, scores, dérive…) sont copiées des résultats calculés sur le PC.
Demande matplotlib (ml/requirements.txt).
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

RACINE = Path(__file__).resolve().parent.parent
RESULTATS = RACINE / "ml" / "resultats"
SORTIE = Path(__file__).resolve().parent / "images"
BLEU, ROUGE, GRIS, ENCRE = "#2c6fbb", "#c0392b", "#8a9399", "#14213D"
MOYENNE = 0.521  # taux de fraude de tout le jeu, en %
LIGNE_MOYENNE = [Line2D([0], [0], color=GRIS, ls="--", lw=1.2, label="moyenne 0,52 %")]
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": "#5F6B7A", "axes.labelcolor": ENCRE, "xtick.color": ENCRE, "ytick.color": ENCRE,
    "axes.grid": True, "grid.color": "#e3e6ea", "axes.axisbelow": True,
})


def table(texte: str, titre: str) -> list[dict[str, str]]:
    """Lit le tableau Markdown placé sous le titre « ## titre »."""
    bloc = texte.split("## " + titre, 1)[1].split("\n## ", 1)[0]
    lignes = [ligne for ligne in bloc.splitlines() if ligne.startswith("|")]
    entete = [c.strip() for c in lignes[0].strip("|").split("|")]
    return [dict(zip(entete, [c.strip() for c in ligne.strip("|").split("|")])) for ligne in lignes[2:]]


def barres(nom, etiquettes, taux, rouges=(), rot=0, horizontal=False, taille=(8, 3.0), xlabel=None,
           loc="upper left"):
    fig, ax = plt.subplots(figsize=taille, dpi=200)
    couleurs = [ROUGE if i in rouges else BLEU for i in range(len(taux))]
    if horizontal:
        ax.barh(etiquettes, taux, color=couleurs)
        ax.axvline(MOYENNE, color=GRIS, ls="--", lw=1.2)
        ax.legend(handles=LIGNE_MOYENNE, loc="lower right", frameon=False, fontsize=10)
        ax.set_xlabel("taux de fraude (%)")
        ax.invert_yaxis()
        ax.grid(axis="y", visible=False)
    else:
        ax.bar(etiquettes, taux, color=couleurs, width=0.72)
        ax.axhline(MOYENNE, color=GRIS, ls="--", lw=1.2)
        ax.set_ylim(0, max(max(taux), MOYENNE) * 1.3)
        ax.legend(handles=LIGNE_MOYENNE, loc=loc, frameon=False, fontsize=10)
        ax.set_ylabel("taux de fraude (%)")
        ax.grid(axis="x", visible=False)
        if xlabel:
            ax.set_xlabel(xlabel)
        if rot:
            plt.setp(ax.get_xticklabels(), rotation=rot, ha="right")
    fig.tight_layout()
    fig.savefig(SORTIE / f"{nom}.png")
    plt.close(fig)


def graphes_eda() -> None:
    eda = (RESULTATS / "eda.md").read_text(encoding="utf-8")

    def taux(lignes):
        return [float(r["taux_fraude_pct"]) for r in lignes]

    h = table(eda, "Par heure")
    barres("eda_heure", [r["heure"] for r in h], taux(h), rouges={0, 1, 2, 3, 22, 23},
           xlabel="heure locale du paiement", loc="upper center")
    m = table(eda, "Par tranche de montant")
    noms = ["0–10", "10–50", "50–100", "100–200", "200–300", "300–500", "500–1 000", "1 000–2 000", "≥ 2 000"]
    barres("eda_montant", [n + " $" for n in noms], taux(m), rouges={5, 6, 7}, rot=25)
    c = table(eda, "Par catégorie")
    barres("eda_categorie", [r["category"] for r in c], taux(c), rouges={0, 1, 2}, horizontal=True, taille=(8, 3.6))

    mo = table(eda, "Par mois")
    fig, ax = plt.subplots(figsize=(8, 3.0), dpi=200)
    x = list(range(len(mo)))
    ax.plot(x, taux(mo), color=BLEU, marker="o", ms=4)
    ax.axvspan(16.7, 23.5, color="#E3ECF8", zorder=0)
    ax.text(20.5, 1.0, "rejeu (jamais vu)", ha="center", fontsize=9.5, color="#5F6B7A")
    ax.axhline(MOYENNE, color=GRIS, ls="--", lw=1.2)
    ax.annotate("déc. 2020 : 0,18 %", (23, 0.185), xytext=(17.2, 0.12), fontsize=9.5, color=ROUGE,
                arrowprops={"arrowstyle": "->", "color": ROUGE})
    ax.set_xticks(x[::3], [r["mois"] for r in mo][::3])
    ax.set_ylabel("taux de fraude (%)")
    ax.set_ylim(0, 1.15)
    ax.grid(axis="x", visible=False)
    fig.tight_layout()
    fig.savefig(SORTIE / "eda_mois.png")
    plt.close(fig)

    j = table(eda, "Par jour de la semaine")
    barres("eda_jour", [r["jour"] for r in j], taux(j))
    a = table(eda, "Par tranche d'âge")
    barres("eda_age", [r["tranche_age"] + " ans" for r in a], taux(a))
    ordre = ["petite (<10k)", "moyenne (10k-100k)", "grande (100k-1M)", "metropole (>1M)"]
    v = sorted(table(eda, "Par taille de ville"), key=lambda r: ordre.index(r["taille_ville"]))
    barres("eda_ville", ["petite\n< 10 k hab.", "moyenne\n10 k–100 k", "grande\n100 k–1 M", "métropole\n> 1 M"],
           taux(v))
    d = table(eda, "Par distance client-commerçant")
    barres("eda_distance", ["0–25", "25–50", "50–75", "75–100", "100–125", "≥ 125"], taux(d),
           xlabel="distance client-commerçant (km)")


def graphe_shap() -> None:
    lignes = table((RESULTATS / "modele_v1.md").read_text(encoding="utf-8"), "Explications SHAP (période rejeu)")
    noms = [r[""] for r in lignes]
    parts = [float(r["part_pct"]) for r in lignes]
    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=200)
    ax.barh(noms, parts, color=[BLEU if i < 4 else "#9bb8dd" for i in range(len(parts))])
    for y, valeur in enumerate(parts):
        ax.text(valeur + 0.3, y, f"{valeur:.1f} %".replace(".", ","), va="center", fontsize=9.5, color="#3F4A5C")
    ax.invert_yaxis()
    ax.set_xlabel(f"part de l'importance SHAP (%), {len(parts)} premières variables sur 22")
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 22.5)
    fig.tight_layout()
    fig.savefig(SORTIE / "shap_parts.png")
    plt.close(fig)


if __name__ == "__main__":
    graphes_eda()
    graphe_shap()
    print("Graphes redessinés dans", SORTIE)
