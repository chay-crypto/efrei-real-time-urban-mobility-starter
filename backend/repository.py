"""Requêtes SQL de l'API. Les routes n'écrivent jamais de SQL elles-mêmes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from psycopg import sql

VEHICLE_COLUMNS = sql.SQL(
    "vehicle_id, vehicle_type, lat, lon, battery_pct, range_km, battery_level, "
    "is_disabled, is_reserved, is_available, is_critical, last_reported"
)


@dataclass
class VehicleFilters:
    min_battery: float | None = None
    max_battery: float | None = None
    min_range_km: float | None = None
    available: bool | None = None
    vehicle_type: str | None = None
    battery_level: str | None = None
    limit: int = 5000


def _where(filters: VehicleFilters) -> tuple[sql.Composable, dict[str, Any]]:
    # Les conditions sont fixes ; seules les valeurs viennent de l'utilisateur,
    # et elles passent en paramètres (pas de risque d'injection SQL).
    conditions = {
        "min_battery": "battery_pct >= %(min_battery)s",
        "max_battery": "battery_pct <= %(max_battery)s",
        "min_range_km": "range_km >= %(min_range_km)s",
        "available": "is_available = %(available)s",
        "vehicle_type": "vehicle_type = %(vehicle_type)s",
        "battery_level": "battery_level = %(battery_level)s",
    }
    params = {k: v for k, v in vars(filters).items() if k in conditions and v is not None}
    if not params:
        return sql.SQL("TRUE"), params
    return sql.SQL(" AND ").join(sql.SQL(conditions[k]) for k in params), params


def list_vehicles(conn, filters: VehicleFilters) -> list[dict]:
    where, params = _where(filters)
    query = sql.SQL(
        "SELECT {cols} FROM vehicles_current WHERE {where} "
        "ORDER BY battery_pct ASC NULLS LAST, vehicle_id LIMIT %(limit)s"
    ).format(cols=VEHICLE_COLUMNS, where=where)
    return conn.execute(query, {**params, "limit": filters.limit}).fetchall()


def get_vehicle(conn, vehicle_id: str) -> dict | None:
    query = sql.SQL("SELECT {cols} FROM vehicles_current WHERE vehicle_id = %s").format(
        cols=VEHICLE_COLUMNS
    )
    return conn.execute(query, (vehicle_id,)).fetchone()


def vehicle_types(conn) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT vehicle_type FROM vehicles_current "
        "WHERE vehicle_type IS NOT NULL ORDER BY vehicle_type"
    ).fetchall()
    return [r["vehicle_type"] for r in rows]


def kpis(conn) -> dict:
    return conn.execute(
        """
        SELECT count(*)                                  AS total,
               count(*) FILTER (WHERE is_available)      AS available,
               count(*) FILTER (WHERE is_critical)       AS critical,
               count(*) FILTER (WHERE is_disabled)       AS disabled,
               count(*) FILTER (WHERE is_reserved)       AS reserved,
               round(avg(battery_pct)::numeric, 1)::float AS avg_battery,
               round(avg(range_km)::numeric, 2)::float    AS avg_range_km,
               max(ingested_at)                          AS last_ingestion
        FROM vehicles_current
        """
    ).fetchone()


def _histogram(conn, column: str, step: int, last: int) -> dict[int, int]:
    """Compte les véhicules par tranche de `step` ; tout ce qui dépasse `last` va dans la dernière."""
    query = sql.SQL(
        "SELECT LEAST(floor({col} / %(step)s) * %(step)s, %(last)s)::int AS start, count(*) AS n "
        "FROM vehicles_current WHERE {col} IS NOT NULL GROUP BY 1"
    ).format(col=sql.Identifier(column))
    rows = conn.execute(query, {"step": step, "last": last}).fetchall()
    return {r["start"]: r["n"] for r in rows}


def battery_histogram(conn) -> dict[int, int]:
    return _histogram(conn, "battery_pct", 10, 90)


def range_histogram(conn) -> dict[int, int]:
    return _histogram(conn, "range_km", 10, 100)


def battery_levels(conn) -> dict[str, int]:
    rows = conn.execute(
        "SELECT battery_level, count(*) AS n FROM vehicles_current GROUP BY 1"
    ).fetchall()
    return {r["battery_level"]: r["n"] for r in rows}


def history(conn, hours: int) -> list[dict]:
    return conn.execute(
        """
        SELECT ingested_at, total_vehicles, available, critical, avg_battery,
               avg_range_km, temperature_c, precipitation_mm, wind_kmh
        FROM ingestion_runs
        WHERE ingested_at >= now() - make_interval(hours => %(hours)s)
        ORDER BY ingested_at
        """,
        {"hours": hours},
    ).fetchall()
