from fastapi import APIRouter, Depends, Query

from backend import repository
from backend.db import get_connection
from backend.schemas import Bucket, HistoryPoint, Kpis, StatusBreakdown

router = APIRouter(prefix="/api/stats", tags=["statistiques"])

BATTERY_LEVELS = ("critique", "faible", "correct", "inconnu")


def to_buckets(counts: dict[int, int], step: int, last: int, unit: str) -> list[Bucket]:
    """Transforme {début_tranche: nombre} en liste complète, tranches vides comprises."""
    buckets = []
    for start in range(0, last + 1, step):
        label = f"{start}+ {unit}" if start == last else f"{start}-{start + step} {unit}"
        buckets.append(Bucket(label=label, count=counts.get(start, 0)))
    return buckets


@router.get("/kpis", response_model=Kpis)
def kpis(conn=Depends(get_connection)):
    return repository.kpis(conn)


@router.get("/battery-distribution", response_model=list[Bucket])
def battery_distribution(conn=Depends(get_connection)):
    return to_buckets(repository.battery_histogram(conn), 10, 90, "%")


@router.get("/range-distribution", response_model=list[Bucket])
def range_distribution(conn=Depends(get_connection)):
    return to_buckets(repository.range_histogram(conn), 10, 100, "km")


@router.get("/status", response_model=StatusBreakdown)
def status(conn=Depends(get_connection)):
    levels = repository.battery_levels(conn)
    k = repository.kpis(conn)
    return StatusBreakdown(
        by_battery_level={level: levels.get(level, 0) for level in BATTERY_LEVELS},
        by_status={"disponible": k["available"], "désactivé": k["disabled"], "réservé": k["reserved"]},
    )


@router.get("/history", response_model=list[HistoryPoint])
def history(hours: int = Query(24, ge=1, le=24 * 30), conn=Depends(get_connection)):
    """Évolution des indicateurs (une ligne par collecte de l'ETL)."""
    return repository.history(conn, hours)
