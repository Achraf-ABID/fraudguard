# ml/ — Data science (M5)

| Fichier | Rôle | Tâche |
|---|---|---|
| `donnees.py` | Réunit `fraudTrain` + `fraudTest`, nettoie, minimise, trie, découpe dans le temps | M5-01 |
| `eda.py` | Tableaux de l'analyse exploratoire (`python -m ml.eda` → `resultats/eda.md`) | M5-01 |
| `baseline.py` | Baseline 5 règles, mesurée (`python -m ml.baseline` → `resultats/baseline.json`) | M5-01 |
| `metrics.py` | Matrice de confusion, précision, rappel, montant intercepté, coût, PR-AUC ; `metriques_decisions()` pour la page Importer (`POST /upload`) : détail par décision et coût à trois zones | M5-01 / M5-07 |
| `notebooks/01_eda.ipynb` | Notebook d'EDA, qui s'appuie sur `eda.py` | M5-01 |
| `scenarios.py` | Les 5 scénarios de la démo (page Scénarios, M4-06) et leur vérification avec le modèle | M5-06 |
| `train.py` | Entraîne LightGBM, compare à la baseline, enregistre dans MLflow (registre `fraudguard`, alias `champion`) | M5-03 |
| `modele.py` | `ModeleFraudGuard` : le modèle tel que l'API l'appelle (`evaluer(tx, profil)` → score + 3 raisons SHAP) | M5-03 |
| `anomalie.py` | Isolation Forest appris sur les paiements légitimes (H3) | M5-04 |
| `explication.py` | Valeurs SHAP de LightGBM, importance globale et graphiques | M5-04 |
| `seuils.py` | Seuils accepter / 3DS / refuser choisis par le coût, sensibilité, simulation (H4) | M5-05 |
| `derive.py` | Suivi de dérive avec Evidently : données, score et PR-AUC face à l'entraînement ; chaque nuit dans le DAG et dans MLflow ; mois par mois sur le rejeu (H7) | M5-08 |
| `verifier_import.py` | Rejoue un vrai fichier par le code de `POST /upload` et le compare au calcul hors ligne (`resultats/import.md`) | M5-07 |
| `features.py` | Les 22 features : calcul hors ligne (`calculer_features`) et en ligne pour l'API (`ProfilCarte`), mêmes valeurs (H8) | M5-02 |
| `simulation.py` | Simulation de l'effet des seuils sur le coût (page Réglages, `PUT /config/thresholds?simuler=true`) : vérité connue sinon score calibré, coût attendu | M5-09 |

Détails des données et du découpage : [`docs/donnees.md`](../docs/donnees.md). Features : [`docs/features.md`](../docs/features.md). Hypothèses : [`docs/hypotheses.md`](../docs/hypotheses.md).

## Lancer

```bash
pip install -r ml/requirements.txt
# fraudTrain.csv et fraudTest.csv dans data/ (ou --source s3 pour les prendre dans raw/sparkov/)
# CARD_SALT rempli dans .env (le même que l'équipe, pour que card_id corresponde à Kafka et Redis)
python -m ml.donnees
python -m ml.eda
python -m ml.baseline
python -m ml.features   # -> data/ml/features.parquet + resultats/features.md
python -m ml.train      # -> modèle dans MLflow + resultats/modele_v1.md + graphiques SHAP
python -m ml.seuils     # -> resultats/seuils.md + seuils recommandés dans MLflow
python -m ml.simulation        # -> resultats/simulation.md (simulation des seuils contrôlée jour par jour)
python -m ml.scenarios  # -> resultats/scenarios.md (les 5 scénarios de la démo, vérifiés avec le modèle)
python -m ml.verifier_import   # -> resultats/import.md (page Importer comparée au calcul hors ligne)
python -m ml.derive --historique              # -> resultats/derive.md (dérive mois par mois, H7)
python -m ml.derive --date-calcul 2020-09-01   # une nuit -> data/ml/derive/*.html + MLflow (expérience fraudguard-derive)
mlflow ui --backend-store-uri sqlite:///data/ml/mlflow.db   # interface MLflow : http://localhost:5000
pip install jupyter && jupyter notebook ml/notebooks/01_eda.ipynb
```

Durées constatées sur 1,85 M de lignes : préparation ≈ 15 s, EDA ≈ 3 s, baseline ≈ 3 s.

## Règles

- Jamais de données ni de modèles dans Git : la base préparée va dans `data/ml/`, les modèles dans MLflow.
- Notebooks : sorties effacées avant commit (`pip install nbstripout && nbstripout --install`).
- Toute feature n'utilise que le passé de la transaction (point-in-time) ; jamais `is_fraud` en entrée.
- `ml/resultats/` contient des chiffres agrégés (aucune donnée personnelle) : ils peuvent être commités pour les slides.
