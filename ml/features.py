"""Features du modèle de fraude (M5-02) — définition de référence.

Deux implémentations des MÊMES features, qui doivent donner les mêmes valeurs (H8) :

- `calculer_features(df)` : hors ligne, vectorisée, pour tout le jeu (entraînement, Gold, rapport) ;
- `ProfilCarte` : en ligne, une carte à la fois, pour l'API (M2) : `features(tx)` puis `ajouter(tx)`.

Règle d'or (point-in-time) : une feature n'utilise que ce qui était connu AVANT la transaction :
les paiements précédents de la carte, et les étiquettes de fraude vieilles d'au moins
DELAI_ETIQUETTE (30 jours, délai réel de confirmation d'une fraude). Jamais is_fraud de la
transaction elle-même. Ordre des paiements : (event_time, transaction_id).

Le détail de chaque feature (définition, fenêtre, source, valeur par défaut, raison) est dans
docs/features.md.

Usage :
    python -m ml.features          # data/ml/features.parquet + ml/resultats/features.md
"""

from __future__ import annotations

import argparse
import sys
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd

from ml import metrics
from ml.donnees import DOSSIER_DATA, SORTIE, charger

DOSSIER_RESULTATS = Path(__file__).resolve().parent / "resultats"
SORTIE_FEATURES = DOSSIER_DATA / "ml" / "features.parquet"

# ------------------------------------------------------------------ paramètres

UNE_HEURE = pd.Timedelta(hours=1)
UN_JOUR = pd.Timedelta(days=1)
TRENTE_JOURS = pd.Timedelta(days=30)
DELAI_ETIQUETTE = pd.Timedelta(days=30)  # une fraude n'est connue que 30 jours après
HEURES_NUIT = (22, 23, 0, 1, 2, 3)  # heure locale du porteur (voir docs/donnees.md § 5)
LISSAGE_A = 50.0  # poids de l'a priori dans les taux de fraude lissés
LISSAGE_P0 = 0.005  # a priori : taux de fraude moyen de Sparkov (~0,5 %)
TRANCHES_AGE = ("18-29", "30-39", "40-49", "50-59", "60-69", "70+")
CATEGORIES = (
    "entertainment", "food_dining", "gas_transport", "grocery_net", "grocery_pos", "health_fitness", "home",
    "kids_pets", "misc_net", "misc_pos", "personal_care", "shopping_net", "shopping_pos", "travel",
)

# Ordre des colonnes = ordre d'entrée du modèle (M5-03). Ne pas réordonner sans changer la version.
FEATURES_TRANSACTION = ("montant", "categorie", "heure", "nuit", "jour_semaine", "distance_km", "city_pop")
FEATURES_CLIENT = ("tranche_age",)
FEATURES_CARTE = (
    "nb_tx_1h", "nb_tx_24h", "montant_24h", "nb_tx_30j", "montant_moyen_30j", "montant_ecart_type_30j",
    "ratio_montant_moyenne_30j", "ecart_montant_30j", "activite_24h_vs_30j", "minutes_depuis_derniere_tx",
    "part_categorie_30j", "commercant_deja_vu_30j",
)
FEATURES_BATCH = ("taux_fraude_commercant", "taux_fraude_categorie")
FEATURES = FEATURES_TRANSACTION + FEATURES_CLIENT + FEATURES_CARTE + FEATURES_BATCH
FEATURES_CATEGORIELLES = ("categorie",)

# Features dérivées des moyennes/écarts : on compare avec une tolérance relative (sommes flottantes)
_TOLERANCE = 1e-6


def taux_lisse(fraudes, n):
    """Taux de fraude lissé (bayésien) : un commerçant peu connu tend vers la moyenne."""
    return (np.asarray(fraudes, float) + LISSAGE_A * LISSAGE_P0) / (np.asarray(n, float) + LISSAGE_A)


def _code_age(tranche) -> float:
    return float(TRANCHES_AGE.index(tranche)) if tranche in TRANCHES_AGE else np.nan


# ================================================================== hors ligne (vectorisé)

def _secondes(event_time: pd.Series) -> np.ndarray:
    t = event_time.to_numpy("datetime64[s]").astype(np.int64)
    return t - t.min() if len(t) else t


def _ordre(df: pd.DataFrame, groupe: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Positions triées par (groupe…, event_time, transaction_id) et code de groupe croissant le long du tri."""
    cols = [*groupe, "event_time", "transaction_id"]
    tmp = pd.DataFrame({c: (df[c].astype(str) if c in groupe else df[c]).to_numpy() for c in cols})
    ordre = tmp.sort_values(cols, kind="stable").index.to_numpy()
    if not groupe or len(df) == 0:
        return ordre, np.zeros(len(df), np.int64)
    tri = tmp.loc[ordre, groupe].to_numpy()
    change = np.r_[False, (tri[1:] != tri[:-1]).any(axis=1)]
    return ordre, np.cumsum(change).astype(np.int64)


def _passe(df: pd.DataFrame, groupe: list[str], fenetre: pd.Timedelta | None, valeurs=(),
           decalage: pd.Timedelta | None = None) -> dict[str, np.ndarray]:
    """Pour chaque ligne : nombre de lignes PRÉCÉDENTES du même groupe et sommes de `valeurs`.

    - fenetre=w, decalage=None : lignes du groupe dans ]t - w, t[ (strictement avant, ordre de tri) ;
    - decalage=d, fenetre=None : toutes les lignes du groupe avec event_time ≤ t - d.

    Astuce : clé numérique groupe × grand décalage + temps, puis recherche dichotomique.
    """
    ordre, code = _ordre(df, groupe)
    t = _secondes(df["event_time"])[ordre]
    etendue = np.int64((int(t.max()) if len(t) else 0) + 10**8)  # > étendue de Sparkov + toute fenêtre
    cle = code * etendue + t
    rang = np.arange(len(df))
    if decalage is None:
        debut = np.searchsorted(cle, cle - int(fenetre.total_seconds()), side="right")
        fin = rang
    else:
        debut = np.searchsorted(cle, code * etendue, side="left")
        fin = np.searchsorted(cle, cle - int(decalage.total_seconds()), side="right")
        fin = np.maximum(fin, debut)
    sortie = {"n": fin - debut}
    for nom in valeurs:
        v = df[nom].to_numpy(float)[ordre]
        cumul = np.r_[0.0, np.cumsum(v)]
        sortie[nom] = cumul[fin] - cumul[debut]
    inverse = np.empty_like(ordre)
    inverse[ordre] = rang
    return {k: v[inverse] for k, v in sortie.items()}


def calculer_features(df: pd.DataFrame) -> pd.DataFrame:
    """Toutes les features, alignées sur df.index (df = base préparée par ml.donnees)."""
    f = pd.DataFrame(index=df.index)
    t = df["event_time"]

    # --- transaction (message Kafka)
    f["montant"] = df["amount"].astype(float)
    f["categorie"] = pd.Categorical(df["category"].astype(str), categories=CATEGORIES)
    f["heure"] = t.dt.hour.astype(float)
    f["nuit"] = t.dt.hour.isin(HEURES_NUIT).astype(float)
    f["jour_semaine"] = t.dt.dayofweek.astype(float)
    f["distance_km"] = df["distance_km"].astype(float)
    f["city_pop"] = df["city_pop"].astype(float)

    # --- client (base clients, stable)
    f["tranche_age"] = df["tranche_age"].astype(str).map(_code_age).astype(float)

    # --- carte : passé de la carte
    x = df[["card_id", "category", "merchant", "event_time", "transaction_id", "amount"]].copy()
    # Variance sur des montants recentrés par carte (simple décalage constant : même résultat
    # mathématique, mais beaucoup moins d'erreurs d'arrondi que E[x²] - E[x]²)
    x["amount_c"] = x["amount"] - x.groupby("card_id", observed=True)["amount"].transform("mean")
    x["amount_c2"] = x["amount_c"] ** 2
    h1 = _passe(x, ["card_id"], UNE_HEURE)
    j1 = _passe(x, ["card_id"], UN_JOUR, ["amount"])
    j30 = _passe(x, ["card_id"], TRENTE_JOURS, ["amount", "amount_c", "amount_c2"])
    cat30 = _passe(x, ["card_id", "category"], TRENTE_JOURS)
    com30 = _passe(x, ["card_id", "merchant"], TRENTE_JOURS)

    n30 = j30["n"].astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        moyenne = np.where(n30 > 0, j30["amount"] / n30, np.nan)
        variance = np.where(n30 > 1, j30["amount_c2"] / n30 - (j30["amount_c"] / n30) ** 2, np.nan)
        ecart_type = np.sqrt(np.clip(variance, 0, None))
        montant = f["montant"].to_numpy()
        f["nb_tx_1h"] = h1["n"].astype(float)
        f["nb_tx_24h"] = j1["n"].astype(float)
        f["montant_24h"] = np.round(j1["amount"], 6)
        f["nb_tx_30j"] = n30
        f["montant_moyen_30j"] = moyenne
        f["montant_ecart_type_30j"] = ecart_type
        f["ratio_montant_moyenne_30j"] = np.where(n30 > 0, montant / moyenne, np.nan)
        f["ecart_montant_30j"] = np.where(ecart_type > 1e-9, (montant - moyenne) / ecart_type, np.nan)
        f["activite_24h_vs_30j"] = np.where(n30 > 0, j1["n"] / (n30 / 30.0), np.nan)
        f["part_categorie_30j"] = np.where(n30 > 0, cat30["n"] / n30, np.nan)
    f["commercant_deja_vu_30j"] = (com30["n"] > 0).astype(float)

    # minutes depuis le paiement précédent de la carte (dans les 30 derniers jours)
    ordre, _ = _ordre(x, ["card_id"])
    carte = x["card_id"].to_numpy()[ordre]
    ts = _secondes(t)[ordre].astype(float)
    ecart = np.r_[np.nan, np.diff(ts) / 60.0]
    ecart[np.r_[True, carte[1:] != carte[:-1]]] = np.nan
    ecart[ecart >= TRENTE_JOURS.total_seconds() / 60] = np.nan
    minutes = np.empty_like(ecart)
    minutes[ordre] = ecart
    f["minutes_depuis_derniere_tx"] = minutes

    # --- batch (Gold) : étiquettes connues depuis au moins 30 jours
    x["fraude"] = df["is_fraud"].astype(float)
    com = _passe(x, ["merchant"], None, ["fraude"], decalage=DELAI_ETIQUETTE)
    cat = _passe(x, ["category"], None, ["fraude"], decalage=DELAI_ETIQUETTE)
    f["taux_fraude_commercant"] = taux_lisse(com["fraude"], com["n"])
    f["taux_fraude_categorie"] = taux_lisse(cat["fraude"], cat["n"])
    return f[list(FEATURES)]


# ================================================================== en ligne (API, M2)

class ProfilCarte:
    """État en ligne d'UNE carte : ses paiements des 30 derniers jours.

    C'est le contenu du profil Redis (docs/features.md § 4). L'API fait, pour chaque paiement :
        valeurs = profil.features(tx, tranche_age=…, taux_commercant=…, taux_categorie=…)
        score = modele.predict(valeurs)
        profil.ajouter(tx)
    tx : dict avec event_time, amount, category, merchant, distance_km, city_pop (message Kafka).
    """

    def __init__(self, historique=()):
        # (event_time, montant, categorie, commercant), dans l'ordre chronologique
        self.historique: deque = deque(historique)

    def _oublier(self, maintenant: pd.Timestamp) -> None:
        while self.historique and self.historique[0][0] <= maintenant - TRENTE_JOURS:
            self.historique.popleft()

    def features(self, tx: dict, tranche_age: str | None = None, taux_commercant: float | None = None,
                 taux_categorie: float | None = None) -> dict:
        t = pd.Timestamp(tx["event_time"])
        self._oublier(t)
        montant = float(tx["amount"])
        passe = list(self.historique)
        dans_1h = [p for p in passe if p[0] > t - UNE_HEURE]
        dans_24h = [p for p in passe if p[0] > t - UN_JOUR]
        n30 = len(passe)
        montants = np.array([p[1] for p in passe], float)
        moyenne = float(montants.mean()) if n30 else np.nan
        ecart_type = float(montants.std()) if n30 > 1 else np.nan
        dernier = passe[-1][0] if passe else None
        v = {
            "montant": montant,
            "categorie": tx["category"],
            "heure": float(t.hour),
            "nuit": float(t.hour in HEURES_NUIT),
            "jour_semaine": float(t.dayofweek),
            "distance_km": float(tx["distance_km"]),
            "city_pop": float(tx["city_pop"]),
            "tranche_age": _code_age(tranche_age),
            "nb_tx_1h": float(len(dans_1h)),
            "nb_tx_24h": float(len(dans_24h)),
            "montant_24h": round(float(sum(p[1] for p in dans_24h)), 6),
            "nb_tx_30j": float(n30),
            "montant_moyen_30j": moyenne,
            "montant_ecart_type_30j": ecart_type,
            "ratio_montant_moyenne_30j": montant / moyenne if n30 else np.nan,
            "ecart_montant_30j": (montant - moyenne) / ecart_type if n30 > 1 and ecart_type > 1e-9 else np.nan,
            "activite_24h_vs_30j": len(dans_24h) / (n30 / 30.0) if n30 else np.nan,
            "minutes_depuis_derniere_tx": (t - dernier).total_seconds() / 60.0 if dernier is not None else np.nan,
            "part_categorie_30j": sum(p[2] == tx["category"] for p in passe) / n30 if n30 else np.nan,
            "commercant_deja_vu_30j": float(any(p[3] == tx["merchant"] for p in passe)),
            "taux_fraude_commercant": LISSAGE_P0 if taux_commercant is None else float(taux_commercant),
            "taux_fraude_categorie": LISSAGE_P0 if taux_categorie is None else float(taux_categorie),
        }
        return {k: v[k] for k in FEATURES}

    def ajouter(self, tx: dict) -> None:
        self.historique.append((pd.Timestamp(tx["event_time"]), float(tx["amount"]), tx["category"], tx["merchant"]))


def rejouer_en_ligne(df: pd.DataFrame, taux: pd.DataFrame | None = None) -> pd.DataFrame:
    """Rejoue df paiement par paiement avec ProfilCarte (pour vérifier H8 sur un échantillon).

    taux : DataFrame aligné sur df avec taux_fraude_commercant / taux_fraude_categorie (tables batch).
    """
    profils: dict[str, ProfilCarte] = {}
    lignes = {}
    for idx, r in df.sort_values(["event_time", "transaction_id"], kind="stable").iterrows():
        p = profils.setdefault(r["card_id"], ProfilCarte())
        tx = {"event_time": r["event_time"], "amount": r["amount"], "category": str(r["category"]),
              "merchant": r["merchant"], "distance_km": r["distance_km"], "city_pop": r["city_pop"]}
        lignes[idx] = p.features(
            tx, tranche_age=str(r["tranche_age"]),
            taux_commercant=None if taux is None else taux.at[idx, "taux_fraude_commercant"],
            taux_categorie=None if taux is None else taux.at[idx, "taux_fraude_categorie"],
        )
        p.ajouter(tx)
    sortie = pd.DataFrame.from_dict(lignes, orient="index").reindex(df.index)
    sortie["categorie"] = pd.Categorical(sortie["categorie"], categories=CATEGORIES)
    return sortie[list(FEATURES)]


def ecart_en_ligne_hors_ligne(hors_ligne: pd.DataFrame, en_ligne: pd.DataFrame) -> pd.Series:
    """Part des valeurs différentes, par feature (H8 : doit rester < 0,1 %)."""
    parts = {}
    for c in FEATURES:
        a, b = hors_ligne[c], en_ligne[c]
        if c in FEATURES_CATEGORIELLES:
            diff = a.astype(str) != b.astype(str)
        else:
            a, b = a.to_numpy(float), b.to_numpy(float)
            meme = (np.isnan(a) & np.isnan(b)) | np.isclose(a, b, rtol=_TOLERANCE, atol=1e-6)
            diff = ~meme
        parts[c] = float(np.mean(diff))
    return pd.Series(parts, name="part_differente")


# ================================================================== rapport

def rapport(df: pd.DataFrame, f: pd.DataFrame, periode: str = "entrainement") -> pd.DataFrame:
    """Pouvoir de chaque feature seule sur une période (PR-AUC univariée, valeurs manquantes)."""
    masque = df["periode"].eq(periode).to_numpy()
    y = df.loc[masque, "is_fraud"].to_numpy()
    lignes = []
    for c in FEATURES:
        v = f.loc[masque, c]
        if c in FEATURES_CATEGORIELLES:
            # score = taux de fraude de la modalité (calculé sur la même période : indicatif)
            v = v.astype(str).map(pd.Series(y, index=v.index).groupby(v.astype(str)).mean())
        v = v.astype(float)
        manquant = float(v.isna().mean())
        rempli = v.fillna(v.median() if v.notna().any() else 0).to_numpy()
        auc_plus, auc_moins = metrics.pr_auc(y, rempli), metrics.pr_auc(y, -rempli)
        lignes.append({
            "feature": c,
            "manquant_pct": round(100 * manquant, 2),
            "mediane_fraude": round(float(np.nanmedian(v[y == 1])), 3) if (y == 1).any() else np.nan,
            "mediane_legitime": round(float(np.nanmedian(v[y == 0])), 3) if (y == 0).any() else np.nan,
            "pr_auc_seule": max(auc_plus, auc_moins),
            "sens": "+" if auc_plus >= auc_moins else "-",
        })
    base = round(float(y.mean()), 4) if len(y) else 0.0
    t = pd.DataFrame(lignes).set_index("feature").sort_values("pr_auc_seule", ascending=False)
    t.attrs["pr_auc_hasard"] = base
    return t


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Calcule les features (M5-02) et leur rapport.")
    p.add_argument("--base", type=Path, default=SORTIE)
    p.add_argument("--sortie", type=Path, default=SORTIE_FEATURES)
    p.add_argument("--rapport", type=Path, default=DOSSIER_RESULTATS / "features.md")
    p.add_argument("--cartes-h8", type=int, default=30, help="cartes rejouées en ligne pour vérifier H8")
    args = p.parse_args(argv)
    if not args.base.exists():
        print(f"{args.base} introuvable : lance d'abord « python -m ml.donnees ».", file=sys.stderr)
        return 1

    df = charger(args.base)
    f = calculer_features(df)
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie = pd.concat([df[["transaction_id", "card_id", "event_time", "is_fraud", "periode"]], f], axis=1)
    sortie.to_parquet(args.sortie, index=False)
    print(f"Features écrites : {args.sortie} ({len(f):,} lignes × {len(FEATURES)} features)")

    # H8 (échantillon) : rejeu en ligne de quelques cartes complètes contre le calcul hors ligne
    rng = np.random.default_rng(0)
    cartes = rng.choice(df["card_id"].unique(), size=min(args.cartes_h8, df["card_id"].nunique()), replace=False)
    ech = df["card_id"].isin(cartes).to_numpy()
    en_ligne = rejouer_en_ligne(df[ech], taux=f.loc[ech, list(FEATURES_BATCH)])
    ecarts = ecart_en_ligne_hors_ligne(f[ech], en_ligne)
    print(f"H8 (en ligne = hors ligne) sur {ech.sum():,} paiements de {len(cartes)} cartes : "
          f"écart max {100 * ecarts.max():.4f} %")

    t = rapport(df, f)
    print(t.to_string())
    args.rapport.parent.mkdir(parents=True, exist_ok=True)
    args.rapport.write_text(
        "# Features — pouvoir de chaque feature seule (généré par `python -m ml.features`)\n\n"
        f"Période `entrainement`. PR-AUC d'un score aléatoire = taux de fraude = {t.attrs['pr_auc_hasard']}. "
        "`sens` : + si une valeur haute signale la fraude.\n\n"
        + t.astype(object).to_markdown() + "\n\n"
        f"## H8 — même valeur en ligne et hors ligne\n\nÉchantillon : {ech.sum():,} paiements de {len(cartes)} cartes "
        "rejoués un par un avec `ProfilCarte`.\n\n" + (100 * ecarts).round(4).rename("ecart_pct").to_frame().to_markdown()
        + "\n",
        encoding="utf-8",
    )
    print(f"Rapport : {args.rapport}")
    return 0 if ecarts.max() < 0.001 else 2


if __name__ == "__main__":
    sys.exit(main())
