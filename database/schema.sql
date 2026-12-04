-- Schéma PostgreSQL : état courant de la flotte + historique des indicateurs

-- 1) Photo actuelle de la flotte : remplacée à chaque collecte
CREATE TABLE IF NOT EXISTS vehicles_current (
    vehicle_id     TEXT PRIMARY KEY,
    vehicle_type   TEXT,
    lat            DOUBLE PRECISION NOT NULL,
    lon            DOUBLE PRECISION NOT NULL,
    battery_pct    REAL,
    range_km       REAL,
    battery_level  TEXT NOT NULL,
    is_disabled    BOOLEAN NOT NULL,
    is_reserved    BOOLEAN NOT NULL,
    is_available   BOOLEAN NOT NULL,
    is_critical    BOOLEAN NOT NULL,
    last_reported  TIMESTAMPTZ,
    ingested_at    TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vehicles_current_critical
    ON vehicles_current (is_critical);

-- 2) Une ligne par collecte : sert aux graphiques d'évolution
CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id            BIGSERIAL PRIMARY KEY,
    ingested_at       TIMESTAMPTZ NOT NULL UNIQUE,
    total_vehicles    INTEGER NOT NULL,
    available         INTEGER NOT NULL,
    critical          INTEGER NOT NULL,
    disabled          INTEGER NOT NULL,
    reserved          INTEGER NOT NULL,
    avg_battery       REAL,
    avg_range_km      REAL,
    temperature_c     REAL,
    humidity_pct      REAL,
    precipitation_mm  REAL,
    wind_kmh          REAL
);