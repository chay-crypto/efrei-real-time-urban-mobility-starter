"""Préparation des données pour l'affichage (sans Streamlit, donc testable)."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

# Couleurs du cahier des charges : critique = rouge, faible = orange, correct = vert
LEVEL_COLORS = {
    "critique": [220, 38, 38],
    "faible": [245, 158, 11],
    "correct": [22, 163, 74],
    "inconnu": [148, 163, 184],
}
LEVEL_HEX = {level: "#{:02x}{:02x}{:02x}".format(*rgb) for level, rgb in LEVEL_COLORS.items()}

AVAILABILITY_CHOICES = {"Tous": None, "Disponibles": True, "Indisponibles": False}


def vehicle_status(is_disabled: bool, is_reserved: bool) -> str:
    if is_disabled:
        return "désactivé"
    if is_reserved:
        return "réservé"
    return "disponible"


def vehicles_frame(vehicles: list[dict]) -> pd.DataFrame:
    columns = ["vehicle_id", "vehicle_type", "lat", "lon", "battery_pct", "range_km",
               "battery_level", "is_disabled", "is_reserved", "last_reported"]
    df = pd.DataFrame(vehicles, columns=columns)
    df["color"] = df["battery_level"].map(lambda lvl: LEVEL_COLORS.get(lvl, LEVEL_COLORS["inconnu"]))
    df["status"] = [vehicle_status(d, r) for d, r in zip(df["is_disabled"], df["is_reserved"])]
    df["battery_label"] = df["battery_pct"].map(lambda v: "inconnue" if pd.isna(v) else f"{v:.0f} %")
    df["range_label"] = df["range_km"].map(lambda v: "inconnue" if pd.isna(v) else f"{v:.1f} km")
    return df


def count_by_type(df: pd.DataFrame) -> pd.DataFrame:
    counts = df["vehicle_type"].fillna("inconnu").value_counts()
    return counts.rename_axis("type").reset_index(name="véhicules")


def history_frame(history: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(history)
    if df.empty:
        return df
    df["ingested_at"] = pd.to_datetime(df["ingested_at"], utc=True).dt.tz_convert("Europe/Paris")
    return df


def freshness(last_ingestion: str | None, now: datetime | None = None) -> str:
    """Âge de la dernière collecte, en clair : « il y a 3 min »."""
    if not last_ingestion:
        return "aucune collecte"
    now = now or datetime.now(timezone.utc)
    minutes = int((now - pd.Timestamp(last_ingestion).to_pydatetime()).total_seconds() // 60)
    if minutes < 1:
        return "à l'instant"
    if minutes < 60:
        return f"il y a {minutes} min"
    return f"il y a {minutes // 60} h {minutes % 60:02d}"


def format_datetime(value: str | None) -> str:
    if not value:
        return "—"
    return pd.Timestamp(value).tz_convert("Europe/Paris").strftime("%d/%m/%Y %H:%M:%S")


def fmt(value: float | None, unit: str, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f} {unit}"


MAP_COLUMNS = ["vehicle_id", "vehicle_type", "lat", "lon", "battery_level", "battery_label",
               "range_label", "status", "color"]


def map_records(df: pd.DataFrame) -> list[dict]:
    """Données de la carte. pydeck les envoie au navigateur en JSON, où NaN est
    invalide : on ne garde que des colonnes sans valeur manquante."""
    return df[MAP_COLUMNS].to_dict("records")
