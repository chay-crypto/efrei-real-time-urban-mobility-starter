"""Point d'entrée de l'ETL : collecte -> transformation -> chargement.

Lancement : python -m data_pipeline.run_etl
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

import psycopg
from cassandra import DriverException
from cassandra.cluster import NoHostAvailable

from data_pipeline.load_cassandra import write_history
from data_pipeline.load_postgres import build_run_summary, database_url, save_snapshot
from data_pipeline.transform import transform
from starter.api.dott_api import GBFSError, get_vehicles
from starter.api.weather_api import WeatherAPIError, get_current_weather

log = logging.getLogger("etl")


def fetch_weather() -> dict[str, Any] | None:
    """La météo est un enrichissement : si elle échoue, on continue sans."""
    try:
        return get_current_weather()
    except WeatherAPIError as exc:
        log.warning("Météo indisponible, collecte poursuivie sans météo : %s", exc)
        return None


def run(connect: Callable[..., Any] = psycopg.connect) -> int:
    """Exécute une collecte complète. Retourne 0 si tout va bien, 1 sinon."""
    ingested_at = datetime.now(timezone.utc)

    try:
        raw = get_vehicles()
    except GBFSError as exc:
        log.error("Collecte Dott impossible : %s", exc)
        return 1

    df = transform(raw)
    log.info("%d véhicules reçus, %d conservés après nettoyage", len(raw), len(df))

    summary = build_run_summary(df, fetch_weather(), ingested_at)

    # 1) PostgreSQL : photo courante (utilisée par l'API et le dashboard)
    try:
        with connect(database_url(), autocommit=True) as conn:
            saved = save_snapshot(conn, df, summary)
    except psycopg.Error as exc:
        log.error("Écriture PostgreSQL impossible : %s", exc)
        return 1

    log.info(
        "PostgreSQL : %d véhicules enregistrés | disponibles : %d | critiques : %d",
        saved, summary["available"], summary["critical"],
    )

    # 2) Cassandra : historique. Si elle échoue, PostgreSQL est déjà à jour ;
    #    on signale quand même l'échec (code 1) pour que la supervision le voie.
    try:
        history = write_history(df, ingested_at)
    except (DriverException, NoHostAvailable) as exc:
        log.error("Historisation Cassandra impossible : %s", exc)
        return 1

    log.info("Cassandra : %d lignes d'historique écrites", history)
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    return run()


if __name__ == "__main__":
    raise SystemExit(main())