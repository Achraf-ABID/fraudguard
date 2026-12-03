"""Les indicateurs du tableau de bord Superset « FraudGuard » (M4-11).

Une seule liste, lue par `installer.py` (qui crée les graphiques dans Superset) et par les tests.
Toutes les tables viennent de l'entrepôt de M3-10 (batch/entrepot.py, schéma `entrepot`) : uniquement
des agrégats par banque et par jour, aucune donnée client.
"""

from __future__ import annotations

from dataclasses import dataclass, field

TABLES = ("indicateurs_jour", "indicateurs_categorie_jour", "performance_modele_jour")
TITRE_TABLEAU = "FraudGuard · Indicateurs"
SLUG_TABLEAU = "fraudguard-indicateurs"


@dataclass(frozen=True)
class Metrique:
    sql: str        # expression SQL agrégée, sur les colonnes de docs/datalake.md § 3.4 à 3.6
    libelle: str


@dataclass(frozen=True)
class Graphique:
    nom: str
    table: str
    type_superset: str            # viz_type de Superset
    metriques: tuple[Metrique, ...]
    axe_x: str | None = "event_date"
    groupe: tuple[str, ...] = ()
    description: str = ""
    largeur: int = 6              # sur 12 colonnes dans le tableau de bord
    options: dict = field(default_factory=dict)


GRAPHIQUES: tuple[Graphique, ...] = (
    Graphique("Paiements analysés", "indicateurs_jour", "big_number_total",
              (Metrique("SUM(transactions)", "Paiements"),), axe_x=None, largeur=3,
              description="Nombre de paiements reçus sur la période."),
    Graphique("Taux de fraude", "indicateurs_jour", "big_number_total",
              (Metrique("SUM(fraudes_connues) * 1.0 / NULLIF(SUM(transactions), 0)", "Taux de fraude"),),
              axe_x=None, largeur=3, options={"y_axis_format": ".2%"},
              description="Fraudes connues / paiements (étiquettes disponibles après 30 jours)."),
    Graphique("Coût total estimé", "performance_modele_jour", "big_number_total",
              (Metrique("SUM(cout_total)", "Coût ($)"),), axe_x=None, largeur=3, options={"y_axis_format": ",.0f"},
              description="Fraudes manquées + faux positifs + temps d'analyse (ml/metrics.py)."),
    Graphique("Latence p95", "indicateurs_jour", "big_number_total",
              (Metrique("MAX(latence_p95_ms)", "Latence p95 (ms)"),), axe_x=None, largeur=3,
              options={"y_axis_format": ",.0f"}, description="Objectif : moins de 200 ms."),
    Graphique("Paiements et décisions par jour", "indicateurs_jour", "echarts_timeseries_bar",
              (Metrique("SUM(decisions_accepter)", "Acceptés"), Metrique("SUM(decisions_3ds)", "3D Secure"),
               Metrique("SUM(decisions_refuser)", "Refusés")),
              largeur=8, options={"stack": "Stack"}, description="Décisions de l'API, jour par jour."),
    Graphique("Taux de 3DS et de refus", "indicateurs_jour", "echarts_timeseries_line",
              (Metrique("AVG(taux_3ds)", "Taux de 3DS"), Metrique("AVG(taux_refus)", "Taux de refus")),
              largeur=4, options={"y_axis_format": ".1%"}, description="Part des paiements arrêtés ou vérifiés."),
    Graphique("Où se trouve la fraude", "indicateurs_categorie_jour", "echarts_timeseries_bar",
              (Metrique("SUM(fraudes_connues)", "Fraudes connues"),), axe_x="category", largeur=6,
              options={"orientation": "horizontal"}, description="Fraudes par catégorie de commerçant."),
    Graphique("Précision et rappel du modèle", "performance_modele_jour", "echarts_timeseries_line",
              (Metrique("AVG(precision)", "Précision"), Metrique("AVG(rappel)", "Rappel")),
              groupe=("model_version",), largeur=6, options={"y_axis_format": ".0%"},
              description="Qualité des décisions, par version du modèle."),
    Graphique("Montants de fraude bloqués et manqués", "performance_modele_jour", "echarts_timeseries_bar",
              (Metrique("SUM(montant_fraude_bloque)", "Bloqué ($)"),
               Metrique("SUM(montant_fraude_manque)", "Manqué ($)")),
              largeur=12, options={"stack": "Stack"}, description="Ce que le modèle a arrêté, et ce qui est passé."),
)
