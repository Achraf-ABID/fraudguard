"""Définitions Feast de FraudGuard (M3-06) : entités, sources et vues de features.

Les features viennent de Gold (batch/gold.py, docs/features.md) via features/preparer.py, qui écrit
les fichiers Parquet lus ici (features/data/, jamais dans Git) :

- profil_carte : features 8 à 20 (client et carte), une ligne par paiement : l'état de la carte
  JUSTE AVANT ce paiement, horodaté à l'heure du paiement ;
- taux_marchand, taux_categorie : features 21 et 22, telles que poussées chaque nuit dans Redis,
  valables à partir de minuit le jour du calcul.

Les features 1 à 7 (montant, catégorie, heure…) sont lues dans le message Kafka : pas besoin de Feast.
Chaque vue est clé par banque (tenant_id) : une banque ne lit jamais les features d'une autre.
"""

import os
from datetime import timedelta
from pathlib import Path

from feast import Entity, FeatureView, Field, FileSource, ValueType
from feast.types import Float64

# Dossier des fichiers écrits par features/preparer.py (changeable pour les tests)
DONNEES = Path(os.getenv("FRAUDGUARD_FEAST_DONNEES", Path(__file__).resolve().parent / "data"))

FEATURES_CARTE = (
    "tranche_age", "nb_tx_1h", "nb_tx_24h", "montant_24h", "nb_tx_30j", "montant_moyen_30j",
    "montant_ecart_type_30j", "ratio_montant_moyenne_30j", "ecart_montant_30j", "activite_24h_vs_30j",
    "minutes_depuis_derniere_tx", "part_categorie_30j", "commercant_deja_vu_30j",
)

banque = Entity(name="banque", join_keys=["tenant_id"], value_type=ValueType.STRING,
                description="Banque cliente (isolation des données)")
carte = Entity(name="carte", join_keys=["card_id"], value_type=ValueType.STRING,
               description="Carte, par son code caché (HMAC)")
marchand = Entity(name="marchand", join_keys=["merchant"], value_type=ValueType.STRING,
                  description="Commerçant Sparkov")
categorie = Entity(name="categorie", join_keys=["category"], value_type=ValueType.STRING,
                   description="Catégorie de commerçant (14)")

profil_carte = FeatureView(
    name="profil_carte",
    entities=[banque, carte],
    ttl=timedelta(days=30),
    schema=[Field(name=f, dtype=Float64) for f in FEATURES_CARTE],
    source=FileSource(name="gold_profil_carte", path=str(DONNEES / "profil_carte.parquet"),
                      timestamp_field="event_time"),
    online=True,
    description="Features 8 à 20 de docs/features.md : état de la carte avant chaque paiement",
)

taux_marchand = FeatureView(
    name="taux_marchand",
    entities=[banque, marchand],
    ttl=timedelta(days=2),
    schema=[Field(name="taux_fraude_commercant", dtype=Float64)],
    source=FileSource(name="gold_taux_marchand", path=str(DONNEES / "taux_marchand.parquet"),
                      timestamp_field="valable_des"),
    online=True,
    description="Feature 21 : taux de fraude lissé du commerçant, calculé chaque nuit",
)

taux_categorie = FeatureView(
    name="taux_categorie",
    entities=[banque, categorie],
    ttl=timedelta(days=2),
    schema=[Field(name="taux_fraude_categorie", dtype=Float64)],
    source=FileSource(name="gold_taux_categorie", path=str(DONNEES / "taux_categorie.parquet"),
                      timestamp_field="valable_des"),
    online=True,
    description="Feature 22 : taux de fraude lissé de la catégorie, calculé chaque nuit",
)
