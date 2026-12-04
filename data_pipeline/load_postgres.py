"""Chargement des données transformées dans PostgreSQL."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import pandas as pd

# Valeur par défaut pour le développement local uniquement (docker-compose.dev.yml).
# En production, l'adresse vient de la variable d'environnement DATABASE_URL (Secret Kubernetes).
DEFAULT_DATABASE_URL = "postgresql://mobility:mobility_dev@localhost:5432/mobility"

VEHICLE_COLUMNS = [
    "vehicle_id", "vehicle_type", "lat", "lon", "battery_pct", "range_km",
    "battery_level", "is_disabled", "is_reserved", "is_available", "is_critical",
    "last_reported",
]

INSERT_VEHICLE = f"""
    INSERT INTO vehicles_current ({", ".join(VEHICLE_COLUMNS)}, ingested_at)
    VALUES ({", ".join(["%s"] * (len(VEHICLE_COLUMNS) + 1))})
"""

INSERT_RUN = """
    INSERT INTO ingestion_runs (
        ingested_at, total_vehicles, available, critical, disabled, reserved,
        avg_battery, avg_range_km, temperature_c, humidity_pct, precipitation_mm, wind_kmh
    ) VALUES (
        %(ingested_at)s, %(total_vehicles)s, %(available)s, %(critical)s, %(disabled)s,
        %(reserved)s, %(avg_battery)s, %(avg_range_km)s, %(temperature_c)s,
        %(humidity_pct)s, %(precipitation_mm)s, %(wind_kmh)s
    )
    ON CONFLICT (ingested_at) DO NOTHING
"""


def database_url() -> str:
    """Adresse de la base : variable d'environnement, sinon valeur de dev."""
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


def _to_python(value: Any) -> Any:
    """Convertit les valeurs pandas/numpy (NaN, NaT, numpy.bool_...) en types Python simples."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if hasattr(value, "item"):  # nombres et booléens numpy
        return value.item()
    return value


def vehicle_rows(df: pd.DataFrame, ingested_at: datetime) -> list[tuple]:
    """Prépare les lignes à insérer dans vehicles_current."""
    return [
        tuple(_to_python(v) for v in record) + (ingested_at,)
        for record in df[VEHICLE_COLUMNS].itertuples(index=False, name=None)
    ]


def _mean(series: pd.Series) -> float | None:
    value = series.mean()
    return None if pd.isna(value) else round(float(value), 2)


def build_run_summary(
    df: pd.DataFrame, weather: dict[str, Any] | None, ingested_at: datetime
) -> dict[str, Any]:
    """Calcule les indicateurs d'une collecte (une ligne de ingestion_runs).

    Si la météo est indisponible, les colonnes météo restent vides :
    on ne bloque pas la collecte des véhicules pour autant.
    """
    current = (weather or {}).get("current") or {}
    return {
        "ingested_at": ingested_at,
        "total_vehicles": int(len(df)),
        "available": int(df["is_available"].sum()),
        "critical": int(df["is_critical"].sum()),
        "disabled": int(df["is_disabled"].sum()),
        "reserved": int(df["is_reserved"].sum()),
        "avg_battery": _mean(df["battery_pct"]),
        "avg_range_km": _mean(df["range_km"]),
        "temperature_c": current.get("temperature_2m"),
        "humidity_pct": current.get("relative_humidity_2m"),
        "precipitation_mm": current.get("precipitation"),
        "wind_kmh": current.get("wind_speed_10m"),
    }


def save_snapshot(conn: Any, df: pd.DataFrame, summary: dict[str, Any]) -> int:
    """Remplace la photo courante de la flotte et ajoute la ligne d'historique.

    Tout se fait dans UNE transaction : si une étape échoue, rien n'est modifié
    et l'API continue de servir les données précédentes. On utilise DELETE
    plutôt que TRUNCATE pour ne pas bloquer les lectures de l'API pendant
    l'écriture. La connexion doit être en autocommit=True pour que
    conn.transaction() fasse un vrai BEGIN/COMMIT.
    """
    rows = vehicle_rows(df, summary["ingested_at"])
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("DELETE FROM vehicles_current")
            if rows:
                cur.executemany(INSERT_VEHICLE, rows)
            cur.execute(INSERT_RUN, summary)
    return len(rows)