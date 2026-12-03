"""Couche Gold : features, taux de fraude et indicateurs (M3-05).

Lit Silver (transactions, décisions) et la base Sparkov préparée par M5 (étiquettes, tranche
d'âge, historique), puis écrit les 7 tables du contrat docs/datalake.md dans gold/<table>/.

Les features sont calculées avec le code de Karim (ml.features.calculer_features) : Gold donne
donc exactement les valeurs de l'entraînement (H8). Les taux de fraude de la dernière nuit
peuvent être poussés dans Redis pour l'API (--redis, docs/redis_keys.md § 3.3).

Relancer ne crée jamais de doublon : chaque jour recalculé remplace ce jour dans Gold.
Mode d'emploi : batch/GOLD.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ml import metrics
from ml.features import (
    DELAI_ETIQUETTE,
    FEATURES,
    calculer_features,
    taux_lisse,
)

VERSION_FEATURES = "v1"  # liste de docs/features.md (M5-02)
DECISIONS = ("accepter", "3ds", "refuser")
CLES = ["tenant_id", "transaction_id"]

# Colonnes de chaque table, dans l'ordre : c'est le contrat de docs/datalake.md § 3
COLONNES = {
    "etiquettes": [
        "tenant_id", "transaction_id", "event_time", "is_fraud", "connue_le", "source", "event_date", "calcule_le",
    ],
    "features_transactions": [
        "tenant_id", "transaction_id", "card_id", "event_time", *FEATURES, "is_fraud", "periode",
        "version_features", "event_date", "calcule_le",
    ],
    "taux_fraude_commercant": [
        "tenant_id", "merchant", "paiements", "fraudes", "taux_fraude", "date_calcul", "calcule_le",
    ],
    "taux_fraude_categorie": [
        "tenant_id", "category", "paiements", "fraudes", "taux_fraude", "date_calcul", "calcule_le",
    ],
    "indicateurs_jour": [
        "tenant_id", "event_date", "transactions", "montant_total", "decisions_accepter", "decisions_3ds",
        "decisions_refuser", "taux_3ds", "taux_refus", "score_moyen", "latence_p95_ms", "fraudes_connues",
        "taux_fraude", "calcule_le",
    ],
    "indicateurs_categorie_jour": [
        "tenant_id", "event_date", "category", "transactions", "montant_total", "decisions_accepter",
        "decisions_3ds", "decisions_refuser", "taux_3ds", "taux_refus", "score_moyen", "fraudes_connues",
        "taux_fraude", "calcule_le",
    ],
    "performance_modele_jour": [
        "tenant_id", "event_date", "model_version", "etiquetees", "fraudes_bloquees", "fraudes_manquees",
        "fausses_alertes", "precision", "rappel", "montant_fraude_bloque", "montant_fraude_manque", "cout_total",
        "calcule_le",
    ],
}
TABLES = tuple(COLONNES)
PARTITION = {t: ("date_calcul" if t.startswith("taux_") else "event_date") for t in TABLES}

COLONNES_REFERENCE = ("transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                      "distance_km", "city_pop", "tranche_age", "is_fraud", "periode")
COLONNES_BASE = ["transaction_id", "card_id", "event_time", "amount", "category", "merchant",
                 "distance_km", "city_pop", "tranche_age", "is_fraud"]


# ------------------------------------------------------------------ préparation

def heure_telle_quelle(serie: pd.Series) -> pd.Series:
    """Enlève l'étiquette de fuseau SANS convertir : 23 h reste 23 h (docs/donnees.md § 5)."""
    s = pd.to_datetime(serie)
    if s.dt.tz is not None:
        s = s.dt.tz_convert("UTC").dt.tz_localize(None)
    return s.astype("datetime64[ns]")


def preparer_transactions(tx: pd.DataFrame) -> pd.DataFrame:
    tx = tx.copy()
    tx["event_time"] = heure_telle_quelle(tx["event_time"])
    tx["event_date"] = tx["event_time"].dt.strftime("%Y-%m-%d")
    tx["category"] = tx["category"].astype(str)
    return tx.drop_duplicates(CLES).reset_index(drop=True)


def latence(valeur_json) -> float:
    """latence_ms lue dans le message JSON de la décision (absent : vide)."""
    try:
        v = json.loads(valeur_json).get("latence_ms")
        return float(v) if v is not None else np.nan
    except (TypeError, ValueError, AttributeError):
        return np.nan


def preparer_decisions(dec: pd.DataFrame | None) -> pd.DataFrame:
    colonnes = [*CLES, "decision", "score", "model_version", "latence_ms"]
    if dec is None or dec.empty:
        return pd.DataFrame(columns=colonnes)
    dec = dec.drop_duplicates(CLES).copy()
    dec["latence_ms"] = dec["valeur_json"].map(latence) if "valeur_json" in dec else np.nan
    return dec[colonnes]


def preparer_reference(ref: pd.DataFrame) -> pd.DataFrame:
    """Base Sparkov préparée (ml.donnees) : étiquettes, tranche d'âge et historique d'amorçage."""
    manquantes = [c for c in COLONNES_REFERENCE if c not in ref.columns]
    if manquantes:
        raise KeyError(f"référence Sparkov : colonnes manquantes : {', '.join(manquantes)}")
    ref = ref[list(COLONNES_REFERENCE)].copy()
    ref["event_time"] = heure_telle_quelle(ref["event_time"])
    for c in ("category", "tranche_age", "periode"):
        ref[c] = ref[c].astype(str)
    return ref.drop_duplicates("transaction_id").reset_index(drop=True)


def maintenant() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").tz_localize(None).floor("s")


# ------------------------------------------------------------------ étiquettes

def etiquettes(tx: pd.DataFrame, ref: pd.DataFrame, calcule_le: pd.Timestamp) -> pd.DataFrame:
    """La vérité de chaque paiement de Silver trouvé dans la référence Sparkov."""
    e = tx[[*CLES, "event_time", "event_date"]].merge(ref[["transaction_id", "is_fraud"]], on="transaction_id")
    e["is_fraud"] = e["is_fraud"].astype("int8")
    e["connue_le"] = e["event_time"] + DELAI_ETIQUETTE
    e["source"] = "sparkov"
    e["calcule_le"] = calcule_le
    return e[COLONNES["etiquettes"]]


# ------------------------------------------------------------------ features et taux

def base_de_calcul(tx_banque: pd.DataFrame, ref: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Historique d'amorçage (référence, avant le 1er paiement de Silver) puis paiements de Silver.

    Renvoie (base, nombre de lignes d'historique). Un paiement sans étiquette compte comme
    légitime dans les taux : une fraude non signalée au bout de 30 jours n'existe pas pour la banque.
    """
    debut = tx_banque["event_time"].min()
    historique = ref.loc[(ref["event_time"] < debut) & ~ref["transaction_id"].isin(tx_banque["transaction_id"]),
                         COLONNES_BASE]
    infos = ref.set_index("transaction_id")[["tranche_age", "is_fraud"]]
    courant = tx_banque[COLONNES_BASE[:8]].join(infos, on="transaction_id")
    base = pd.concat([historique, courant], ignore_index=True)
    base["etiquete"] = base["is_fraud"].notna()
    base["is_fraud"] = base["is_fraud"].fillna(0).astype(float)
    return base, len(historique)


def features_transactions(tx: pd.DataFrame, ref: pd.DataFrame, calcule_le: pd.Timestamp) -> pd.DataFrame:
    sorties = []
    periode = ref.set_index("transaction_id")["periode"]
    for tenant, t in tx.groupby("tenant_id", sort=True):
        base, n_hist = base_de_calcul(t, ref)
        f = calculer_features(base).iloc[n_hist:]
        b = base.iloc[n_hist:]
        s = pd.DataFrame({"tenant_id": tenant, "transaction_id": b["transaction_id"].to_numpy(),
                          "card_id": b["card_id"].to_numpy(), "event_time": b["event_time"].to_numpy()})
        for c in FEATURES:
            s[c] = f[c].to_numpy()
        s["categorie"] = s["categorie"].astype(str)
        s["is_fraud"] = pd.array(np.where(b["etiquete"], b["is_fraud"], np.nan), dtype="Int8")
        s["periode"] = b["transaction_id"].map(periode).to_numpy()
        sorties.append(s)
    if not sorties:
        return pd.DataFrame(columns=COLONNES["features_transactions"])
    s = pd.concat(sorties, ignore_index=True)
    s["version_features"] = VERSION_FEATURES
    s["event_date"] = s["event_time"].dt.strftime("%Y-%m-%d")
    s["calcule_le"] = calcule_le
    return s[COLONNES["features_transactions"]]


def taux_fraude(tx: pd.DataFrame, ref: pd.DataFrame, cle: str, date_calcul: pd.Timestamp,
                calcule_le: pd.Timestamp) -> pd.DataFrame:
    """Taux lissé par commerçant (cle='merchant') ou catégorie (cle='category').

    Seuls comptent les paiements dont l'étiquette est connue : event_time ≤ date_calcul - 30 jours,
    exactement la règle de ml.features (même valeur que la feature d'un paiement à date_calcul).
    """
    lignes = []
    for tenant, t in tx.groupby("tenant_id", sort=True):
        base, _ = base_de_calcul(t, ref)
        connus = base[base["event_time"] <= date_calcul - DELAI_ETIQUETTE]
        g = connus.groupby(connus[cle].astype(str))["is_fraud"].agg(["size", "sum"])
        tous = pd.Index(sorted(base[cle].astype(str).unique()), name=cle)
        g = g.reindex(tous, fill_value=0)
        lignes.append(pd.DataFrame({
            "tenant_id": tenant, cle: tous, "paiements": g["size"].astype("int64").to_numpy(),
            "fraudes": g["sum"].astype("int64").to_numpy(), "taux_fraude": taux_lisse(g["sum"], g["size"]),
        }))
    nom = "taux_fraude_commercant" if cle == "merchant" else "taux_fraude_categorie"
    if not lignes:
        return pd.DataFrame(columns=COLONNES[nom])
    s = pd.concat(lignes, ignore_index=True)
    s["date_calcul"] = date_calcul.strftime("%Y-%m-%d")
    s["calcule_le"] = calcule_le
    return s[COLONNES[nom]]


# ------------------------------------------------------------------ indicateurs

def _jointure(tx, dec, etiq, date_calcul):
    """Un paiement par ligne, avec sa décision et sa vérité si elle est déjà connue."""
    connues = etiq.loc[etiq["connue_le"] <= date_calcul, [*CLES, "is_fraud"]]
    return tx[[*CLES, "event_date", "category", "amount"]].merge(dec, on=CLES, how="left").merge(
        connues, on=CLES, how="left")


def _resume(g) -> pd.Series:
    n_dec = g["decision"].notna().sum()
    nb = {d: int((g["decision"] == d).sum()) for d in DECISIONS}
    etiquetees = g["is_fraud"].notna().sum()
    fraudes = int((g["is_fraud"] == 1).sum())
    return pd.Series({
        "transactions": len(g), "montant_total": round(float(g["amount"].sum()), 2),
        "decisions_accepter": nb["accepter"], "decisions_3ds": nb["3ds"], "decisions_refuser": nb["refuser"],
        "taux_3ds": nb["3ds"] / n_dec if n_dec else np.nan, "taux_refus": nb["refuser"] / n_dec if n_dec else np.nan,
        "score_moyen": float(g["score"].mean()) if n_dec else np.nan,
        "latence_p95_ms": float(g["latence_ms"].quantile(0.95)) if g["latence_ms"].notna().any() else np.nan,
        "fraudes_connues": fraudes, "taux_fraude": fraudes / etiquetees if etiquetees else np.nan,
    })


def indicateurs(tx, dec, etiq, date_calcul, calcule_le, par_categorie=False) -> pd.DataFrame:
    nom = "indicateurs_categorie_jour" if par_categorie else "indicateurs_jour"
    j = _jointure(tx, dec, etiq, date_calcul)
    if j.empty:
        return pd.DataFrame(columns=COLONNES[nom])
    groupes = ["tenant_id", "event_date"] + (["category"] if par_categorie else [])
    j["score"] = j["score"].astype(float)
    j["latence_ms"] = j["latence_ms"].astype(float)
    s = pd.DataFrame([{**dict(zip(groupes, k, strict=True)), **_resume(g)}
                      for k, g in j.groupby(groupes, sort=True)])
    for c in ("transactions", "decisions_accepter", "decisions_3ds", "decisions_refuser", "fraudes_connues"):
        s[c] = s[c].astype("int64")
    s["calcule_le"] = calcule_le
    return s[COLONNES[nom]]


def performance(tx, dec, etiq, date_calcul, calcule_le) -> pd.DataFrame:
    """Décision du modèle comparée à la vérité, une fois l'étiquette connue (ml.metrics)."""
    j = _jointure(tx, dec, etiq, date_calcul).dropna(subset=["decision", "is_fraud"])
    lignes = []
    for (tenant, jour, version), g in j.groupby(["tenant_id", "event_date", "model_version"], sort=True):
        y = g["is_fraud"].to_numpy(int).astype(bool)
        alerte = metrics.alertes_depuis_decisions(g["decision"])
        m = g["amount"].to_numpy(float)
        mc = metrics.matrice_confusion(y, alerte)
        lignes.append({
            "tenant_id": tenant, "event_date": jour, "model_version": version, "etiquetees": len(g),
            "fraudes_bloquees": mc["vp"], "fraudes_manquees": mc["fn"], "fausses_alertes": mc["fp"],
            "precision": mc["vp"] / (mc["vp"] + mc["fp"]) if mc["vp"] + mc["fp"] else np.nan,
            "rappel": mc["vp"] / (mc["vp"] + mc["fn"]) if mc["vp"] + mc["fn"] else np.nan,
            "montant_fraude_bloque": round(float(m[y & alerte].sum()), 2),
            "montant_fraude_manque": round(float(m[y & ~alerte].sum()), 2),
            "cout_total": metrics.cout_total(y, alerte, m),
        })
    if not lignes:
        return pd.DataFrame(columns=COLONNES["performance_modele_jour"])
    s = pd.DataFrame(lignes)
    s["calcule_le"] = calcule_le
    return s[COLONNES["performance_modele_jour"]]


# ------------------------------------------------------------------ calcul complet

def calculer(tx: pd.DataFrame, dec: pd.DataFrame | None, ref: pd.DataFrame, date_calcul: pd.Timestamp,
             tables=TABLES, calcule_le: pd.Timestamp | None = None) -> dict[str, pd.DataFrame]:
    """Les tables Gold demandées, à partir de Silver (tx, dec) et de la référence Sparkov."""
    calcule_le = calcule_le if calcule_le is not None else maintenant()
    tx, dec, ref = preparer_transactions(tx), preparer_decisions(dec), preparer_reference(ref)
    etiq = etiquettes(tx, ref, calcule_le)
    fabriques = {
        "etiquettes": lambda: etiq,
        "features_transactions": lambda: features_transactions(tx, ref, calcule_le),
        "taux_fraude_commercant": lambda: taux_fraude(tx, ref, "merchant", date_calcul, calcule_le),
        "taux_fraude_categorie": lambda: taux_fraude(tx, ref, "category", date_calcul, calcule_le),
        "indicateurs_jour": lambda: indicateurs(tx, dec, etiq, date_calcul, calcule_le),
        "indicateurs_categorie_jour": lambda: indicateurs(tx, dec, etiq, date_calcul, calcule_le, True),
        "performance_modele_jour": lambda: performance(tx, dec, etiq, date_calcul, calcule_le),
    }
    return {t: fabriques[t]() for t in tables}


def ecrire(df: pd.DataFrame, chemin: str, partition: str, filesystem=None) -> int:
    """Écrit une table découpée par `partition` ; seuls les jours présents dans df sont remplacés."""
    import pyarrow as pa
    import pyarrow.dataset as ds

    if df.empty:
        return 0
    ds.write_dataset(pa.Table.from_pandas(df, preserve_index=False), chemin, filesystem=filesystem,
                     format="parquet", partitioning=[partition], partitioning_flavor="hive",
                     existing_data_behavior="delete_matching", basename_template="part-{i}.parquet")
    return len(df)


def pousser_redis(tables: dict[str, pd.DataFrame], url: str | None = None) -> int:
    """Remplace en bloc les taux dans Redis (docs/redis_keys.md § 3.3). Renvoie le nombre de hash écrits."""
    from api.redis_etat import EtatCartesRedis

    etat = EtatCartesRedis.depuis_url(url)
    ecrits = 0
    for table, type_, cle in (("taux_fraude_commercant", "commercant", "merchant"),
                              ("taux_fraude_categorie", "categorie", "category")):
        df = tables.get(table)
        if df is None:
            continue
        for tenant, t in df.groupby("tenant_id"):
            etat.definir_taux(tenant, type_, dict(zip(t[cle], t["taux_fraude"], strict=True)))
            ecrits += 1
    return ecrits


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Couche Gold : features, taux de fraude, indicateurs (M3-05)")
    p.add_argument("--tables", default=",".join(TABLES), help="tables séparées par des virgules")
    p.add_argument("--jour", help="n'écrire que ce jour, AAAA-MM-JJ (le calcul utilise quand même le passé)")
    p.add_argument("--date-calcul", help="date du calcul, AAAA-MM-JJ (défaut : aujourd'hui) ; "
                   "pour un rejeu de Sparkov, mettre le jour rejoué")
    p.add_argument("--racine", help="dossier local du Data Lake, avec silver/ (défaut : s3://<bucket>)")
    p.add_argument("--reference", type=Path, help="base Sparkov préparée (défaut : data/ml/sparkov_prepare.parquet)")
    p.add_argument("--redis", action="store_true", help="pousser les taux dans Redis (REDIS_URL)")
    args = p.parse_args(argv)

    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    if not tables or any(t not in TABLES for t in tables):
        print(f"Erreur : tables possibles : {', '.join(TABLES)}", file=sys.stderr)
        return 2
    date_calcul = pd.Timestamp(args.date_calcul) if args.date_calcul else pd.Timestamp.now().normalize()

    from ml.donnees import SORTIE
    from quality.controles import charger

    reference = args.reference or SORTIE
    if not Path(reference).exists():
        print(f"{reference} introuvable : lance d'abord « python -m ml.donnees --source s3 ».", file=sys.stderr)
        return 1

    filesystem, racine = None, args.racine
    if not racine:
        from batch.s3 import config
        from quality.controles import systeme_fichiers

        try:
            cfg = config()
        except ValueError as e:
            print(f"Erreur : {e}", file=sys.stderr)
            return 1
        filesystem, racine = systeme_fichiers(cfg), cfg["bucket"]

    tx = charger(f"{racine}/silver/transactions", filesystem)
    if tx is None or tx.empty:
        print("silver/transactions : pas encore de données, rien à faire")
        return 0
    dec = charger(f"{racine}/silver/decisions", filesystem)
    resultat = calculer(tx, dec, pd.read_parquet(reference), date_calcul, tables)

    for table, df in resultat.items():
        partition = PARTITION[table]
        if args.jour and partition == "event_date":
            df = df[df["event_date"] == args.jour]
        n = ecrire(df, f"{racine}/gold/{table}", partition, filesystem)
        print(f"{table} : {n} lignes écrites")
    if args.redis:
        print(f"Redis : {pousser_redis(resultat)} tables de taux remplacées")
    return 0


if __name__ == "__main__":
    sys.exit(main())
