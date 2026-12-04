"""Transformations ETL des véhicules Dott (flux GBFS free_bike_status).

Ce module ne contient que des fonctions « pures » : pas d'appel réseau,
pas d'accès base de données. Elles sont donc faciles à tester.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

# Zone large autour de Paris : on rejette les coordonnées aberrantes (0,0 etc.)
LAT_MIN, LAT_MAX = 48.60, 49.10
LON_MIN, LON_MAX = 2.00, 2.70

# Seuils de batterie (en %) imposés par le cahier des charges
CRITICAL_THRESHOLD = 20
LOW_THRESHOLD = 40

# Nom du champ GBFS -> nom de colonne dans notre modèle
COLUMNS = {
    "bike_id": "vehicle_id",
    "vehicle_type_id": "vehicle_type",
    "lat": "lat",
    "lon": "lon",
    "current_fuel_percent": "battery_pct",
    "current_range_meters": "range_m",
    "is_disabled": "is_disabled",
    "is_reserved": "is_reserved",
    "last_reported": "last_reported",
}


def to_dataframe(vehicles: list[dict[str, Any]]) -> pd.DataFrame:
    """Transforme la liste brute de l'API en DataFrame aux colonnes renommées.

    Un champ absent de la réponse devient une colonne vide : le reste du
    pipeline n'a pas à gérer ce cas.
    """
    df = pd.DataFrame(vehicles)
    for source in COLUMNS:
        if source not in df.columns:
            df[source] = pd.NA
    return df[list(COLUMNS)].rename(columns=COLUMNS)


def _parse_bool(value: Any) -> bool:
    """GBFS peut renvoyer true/false, 1/0 ou "true"/"false". Valeur absente = False."""
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1"}
    try:
        return False if pd.isna(value) else bool(value)
    except (TypeError, ValueError):
        return False


def clean_vehicles(df: pd.DataFrame) -> pd.DataFrame:
    """Nettoie et normalise les véhicules.

    - supprime les lignes sans identifiant ou sans coordonnées valides ;
    - supprime les doublons d'identifiant (on garde la dernière occurrence) ;
    - batterie : fraction 0-1 (norme GBFS) -> pourcentage 0-100 ;
    - autonomie : mètres -> kilomètres ;
    - last_reported : timestamp Unix -> date UTC.
    """
    out = df.copy()

    out["vehicle_id"] = out["vehicle_id"].astype("string").str.strip()
    out["vehicle_type"] = out["vehicle_type"].astype("string")
    out["lat"] = pd.to_numeric(out["lat"], errors="coerce")
    out["lon"] = pd.to_numeric(out["lon"], errors="coerce")

    out = out.dropna(subset=["vehicle_id", "lat", "lon"])
    out = out[out["vehicle_id"] != ""]
    in_zone = out["lat"].between(LAT_MIN, LAT_MAX) & out["lon"].between(LON_MIN, LON_MAX)
    out = out[in_zone]
    out = out.drop_duplicates(subset="vehicle_id", keep="last").copy()

    # Une batterie hors de [0, 1] est invalide : on la met à vide plutôt que d'inventer
    battery = pd.to_numeric(out["battery_pct"], errors="coerce")
    out["battery_pct"] = (battery.where(battery.between(0, 1)) * 100).round(1)

    range_m = pd.to_numeric(out["range_m"], errors="coerce")
    out["range_km"] = (range_m.where(range_m >= 0) / 1000).round(2)
    out = out.drop(columns="range_m")

    out["is_disabled"] = out["is_disabled"].map(_parse_bool).astype(bool)
    out["is_reserved"] = out["is_reserved"].map(_parse_bool).astype(bool)

    timestamps = pd.to_numeric(out["last_reported"], errors="coerce")
    out["last_reported"] = pd.to_datetime(timestamps, unit="s", utc=True)

    return out.reset_index(drop=True)


def battery_level(battery_pct: float) -> str:
    """Catégorie d'affichage : critique (< 20 %), faible (20-40 %), correct (>= 40 %)."""
    if pd.isna(battery_pct):
        return "inconnu"
    if battery_pct < CRITICAL_THRESHOLD:
        return "critique"
    if battery_pct < LOW_THRESHOLD:
        return "faible"
    return "correct"


def add_business_flags(df: pd.DataFrame) -> pd.DataFrame:
    """Ajoute les indicateurs métier utilisés par l'API et le dashboard.

    Règle de disponibilité retenue (à documenter) : un véhicule est
    « disponible » s'il n'est ni désactivé ni réservé. C'est une estimation
    à partir des indicateurs GBFS, pas une garantie commerciale.
    """
    out = df.copy()
    out["battery_level"] = out["battery_pct"].map(battery_level).astype("string")
    out["is_critical"] = (out["battery_pct"] < CRITICAL_THRESHOLD).fillna(False).astype(bool)
    out["is_available"] = ~out["is_disabled"] & ~out["is_reserved"]
    return out


def transform(vehicles: list[dict[str, Any]]) -> pd.DataFrame:
    """Pipeline complet : données brutes de l'API -> DataFrame propre et enrichi."""
    return add_business_flags(clean_vehicles(to_dataframe(vehicles)))