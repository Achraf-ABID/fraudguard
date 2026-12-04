# Modèle de détection — v1 (M5-03, M5-04)

Responsable : M5 (Karim). Relecteur : M2 (Achraf, branchement dans l'API).
Code : [`ml/train.py`](../ml/train.py) (entraînement), [`ml/modele.py`](../ml/modele.py) (utilisation par l'API).

## 1. Ce qu'est la v0

| | |
|---|---|
| Algorithme | LightGBM (arbres de gradient boosting), classification binaire fraude / légitime |
| Entrées | les 22 features de [`docs/features.md`](features.md), dans l'ordre de `ml.features.FEATURES` |
| Apprentissage | période `entrainement` (02/2019 → 12/2019) |
| Arrêt anticipé | sur la période `validation` (01/2020 → 21/06/2020), métrique : PR-AUC |
| Test final | période `rejeu` (`fraudTest.csv`) — jamais vue pendant l'apprentissage ni le réglage |
| Sortie | `score` ∈ [0, 1] (probabilité de fraude) et 3 raisons (contributions SHAP de LightGBM) |
| Paramètres | `ml/train.py`, `PARAMS` ; graine fixe : deux entraînements donnent le même modèle |

v1 (M5-04) ajoute un **Isolation Forest** (§ 5) et les **explications SHAP** globales (§ 6). Le Sprint 2 optimisera
les seuils par le coût (H4).

## 2. MLflow

Chaque entraînement crée un **run** dans l'expérience `fraudguard-m5` : paramètres, métriques (`validation_pr_auc`,
`rejeu_pr_auc`, rappel à taux d'alertes égal à la baseline, coûts…), liste des features (`features.json`),
résultats complets (`resultats.json`), importance des features, et le modèle lui-même.

Le modèle est inscrit au **registre** sous le nom `fraudguard` (versions 1, 2, 3…). L'alias **`champion`** désigne
la version utilisée par l'API. Règle de promotion : une nouvelle version ne devient `champion` que s'il n'y en a pas
encore, ou si elle **bat le champion actuel en PR-AUC sur la validation**. Le réentraînement quotidien (Airflow) suivra
la même règle.

| Où | Adresse MLflow |
|---|---|
| Poste de chacun (par défaut) | `sqlite:///data/ml/mlflow.db`, modèles dans `data/ml/mlartifacts/` (hors Git) |
| Serveur de l'équipe (à ajouter au docker compose / en ligne, M2) | variable `MLFLOW_TRACKING_URI`, ex. `http://mlflow:5000` |

Interface : `mlflow ui --backend-store-uri sqlite:///data/ml/mlflow.db` puis http://localhost:5000.

## 3. Brancher le modèle dans l'API (M2)

`ModeleFraudGuard` a exactement l'interface du modèle provisoire `api/regles.py` (`version`, `evaluer(tx, profil)`).
Dans `api/main.py`, une ligne remplace l'autre :

```python
from ml.modele import ModeleFraudGuard

app.state.modele = ModeleFraudGuard.charger()   # models:/fraudguard@champion, via MLFLOW_TRACKING_URI
```

`evaluer` accepte directement un `api.schemas.Transaction`. Le profil de carte attendu est décrit dans
[`docs/features.md`](features.md) § 4 : `tranche_age`, `historique` (paiements des 30 derniers jours) et, s'ils existent,
`taux_fraude_commercant` / `taux_fraude_categorie`. Tant que le profil Redis ne contient pas l'historique (M2-05),
le modèle traite la carte comme sans passé : il marche, mais avec moins d'information qu'à l'entraînement.

Sans MLflow (test, démo hors ligne) : `ModeleFraudGuard.depuis_fichier("modele.txt")` charge un modèle LightGBM texte.

## 4. Résultats

Chiffres du dernier entraînement : [`ml/resultats/modele_v1.md`](../ml/resultats/modele_v1.md) (généré par
`python -m ml.train`), comparés à la baseline 5 règles **à taux d'alertes égal** (critère de H2). La v0 (LightGBM seul)
reste dans [`ml/resultats/modele_v0.md`](../ml/resultats/modele_v0.md).

## 5. Isolation Forest — détection d'anomalies (H3)

- **Pourquoi** : LightGBM ne reconnaît que des fraudes qui ressemblent à celles du passé. Un Isolation Forest, appris
  **sans étiquette, sur les seuls paiements légitimes** de `entrainement`, repère ce qui ne ressemble à rien de connu.
- **Score d'anomalie** ∈ [0, 1] : part des paiements normaux d'apprentissage moins étranges que ce paiement
  (0,99 = plus étrange que 99 % d'entre eux). Seuil d'alerte : **0,99** (« le 1 % le plus étrange »).
- **H3** : part des fraudes manquées par LightGBM (score < 0,50) que l'Isolation Forest signale. Critère : ≥ 15 %.
- **Dans l'API** : si une anomalie est détectée, le score est relevé à **0,50** (au moins un contrôle 3-D Secure) et la
  raison « Comportement très inhabituel » passe en tête. Le détecteur n'est **activé** que si, sur la validation, il fait
  baisser le coût total (fraudes manquées + 5 € par faux positif + 3 € par alerte) ; sinon il est enregistré mais inactif.
- **MLflow** : le détecteur est un artefact du même run (`anomalie/detecteur.joblib`, `anomalie/config.json`) ;
  `ModeleFraudGuard.charger()` le recharge avec le modèle.
- Code : [`ml/anomalie.py`](../ml/anomalie.py).

## 6. Explications SHAP

Les valeurs SHAP disent de combien chaque feature pousse le score vers « fraude » ou vers « légitime ». Elles sont
calculées par LightGBM lui-même (TreeSHAP exact) : pas de dépendance au paquet `shap`.

- **Local** : les 3 raisons de chaque décision (`ModeleFraudGuard.evaluer`), affichées dans le site et les alertes.
- **Global** : `ml/resultats/shap_importance.png` (ce qui pèse le plus) et `ml/resultats/shap_nuage.png` (sens de l'effet
  selon la valeur), calculés sur la période `rejeu` (toutes les fraudes + 20 000 paiements légitimes). Aussi dans MLflow.
- Code : [`ml/explication.py`](../ml/explication.py).

## 7. Seuils de décision (M5-05, H4)

Deux seuils découpent le score en trois décisions (comme `api/decision.py`) : **accepter** (score < `seuil_3ds`),
**3-D Secure** (score < `seuil_refus`), **refuser** (sinon). Ils sont choisis par `python -m ml.seuils` en
**minimisant le coût total sur la validation**, puis jugés sur la période rejouée.

| Décision | Paiement légitime | Fraude |
|---|---|---|
| accepter | 0 | montant perdu |
| 3-D Secure | 5 € (gêne) + 3 € (alerte) | 3 € + 10 % du montant (le 3-D Secure stoppe 90 % des fraudes) |
| refuser | 25 € (vente perdue, client mécontent) + 3 € | 3 € |

Les deux valeurs nouvelles par rapport au Livrable 1 (efficacité du 3-D Secure, coût d'un refus à tort) sont des
**hypothèses** : le rapport montre les seuils optimaux pour 9 combinaisons (efficacité 70 / 90 / 99 %, refus 10 / 25 / 50 €).

- Le réglage recommandé est écrit en **étiquettes de la version du modèle** dans MLflow (`seuil_3ds`, `seuil_refus`,
  `utiliser_anomalie`). `ModeleFraudGuard.charger()` les relit : `modele.seuils_recommandes`.
- Le détecteur d'anomalie (§ 5) est réévalué avec ces seuils : il n'est gardé que s'il fait encore baisser le coût.
  Une anomalie relève le score au `seuil_3ds` recommandé.
- **Côté API (M2)** : `SEUIL_3DS` / `SEUIL_REFUS` (variables d'environnement) ou `PUT /config/thresholds` ; les valeurs
  recommandées sont dans `ml/resultats/seuils.md`. `ml.seuils.simuler()` calcule l'effet d'un réglage (pour M5-09).
- Résultats : [`ml/resultats/seuils.md`](../ml/resultats/seuils.md).
