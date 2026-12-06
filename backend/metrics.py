"""Métriques Prometheus de l'API, exposées sur /metrics.

Deux familles :
- techniques : nombre de requêtes et temps de réponse, par route ;
- métier : état de la flotte, relu dans PostgreSQL à chaque passage de Prometheus
  (toutes les 30 s), pour que Grafana suive les véhicules critiques dans le temps.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily

from backend import db, repository

# Registre dédié : on n'expose que nos métriques (+ celles du processus).
REGISTRY = CollectorRegistry()
ProcessCollector(registry=REGISTRY)

REQUESTS = Counter(
    "api_requests_total", "Requêtes HTTP reçues",
    ["method", "route", "status"], registry=REGISTRY,
)
LATENCY = Histogram(
    "api_request_duration_seconds", "Temps de traitement des requêtes",
    ["route"], buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5), registry=REGISTRY,
)

FLEET_STATES = ("total", "available", "critical", "disabled", "reserved")


class FleetCollector:
    """Indicateurs de la flotte, calculés au moment où Prometheus les demande."""

    def describe(self):
        # Rien à décrire à l'avance : évite une requête SQL à l'enregistrement.
        return []

    def collect(self):
        up = GaugeMetricFamily("mobility_database_up", "1 si PostgreSQL répond, 0 sinon")
        try:
            with db.open_connection() as conn:
                k = repository.kpis(conn)
        except Exception:  # base indisponible : /metrics doit quand même répondre
            up.add_metric([], 0)
            yield up
            return
        up.add_metric([], 1)
        yield up

        vehicles = GaugeMetricFamily("mobility_vehicles", "Véhicules par état", labels=["state"])
        for state in FLEET_STATES:
            vehicles.add_metric([state], k[state] or 0)
        yield vehicles
        yield GaugeMetricFamily("mobility_battery_avg_pct", "Batterie moyenne (%)",
                                value=k["avg_battery"] or 0)
        yield GaugeMetricFamily("mobility_range_avg_km", "Autonomie moyenne (km)",
                                value=k["avg_range_km"] or 0)
        if k["last_ingestion"] is not None:
            yield GaugeMetricFamily("mobility_last_ingestion_timestamp_seconds",
                                    "Date de la dernière collecte ETL (timestamp Unix)",
                                    value=k["last_ingestion"].timestamp())


REGISTRY.register(FleetCollector())


async def track_requests(request: Request, call_next):
    """Middleware : compte chaque requête et mesure sa durée.

    On utilise le modèle de route (/api/vehicles/{vehicle_id}) et pas l'URL réelle,
    sinon chaque identifiant de véhicule créerait une nouvelle série.
    """
    start = time.perf_counter()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", "inconnue")
    LATENCY.labels(route).observe(time.perf_counter() - start)
    REQUESTS.labels(request.method, route, str(response.status_code)).inc()
    return response


router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
