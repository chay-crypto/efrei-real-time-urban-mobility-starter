"""Tests de l'historisation Cassandra.

Les tests unitaires utilisent une fausse session. Le test d'intégration
(dernier test) est ignoré automatiquement si Cassandra n'est pas joignable.
"""
from datetime import date, datetime, timezone

import pytest
from cassandra import ConsistencyLevel, Unavailable
from cassandra.cluster import NoHostAvailable

from data_pipeline import load_cassandra, run_etl
from data_pipeline.load_cassandra import (
    cassandra_settings, ensure_schema, save_history, snapshot_rows,
)
from data_pipeline.transform import transform

NOW = datetime(2026, 12, 4, 10, 35, tzinfo=timezone.utc)


def raw_vehicle(vehicle_id, battery):
    return {"bike_id": vehicle_id, "vehicle_type_id": "dott_scooter",
            "lat": 48.85, "lon": 2.35, "current_fuel_percent": battery,
            "current_range_meters": 12000, "is_disabled": False,
            "is_reserved": False, "last_reported": 1796374800}


@pytest.fixture
def fleet():
    return transform([raw_vehicle("a", 0.10), raw_vehicle("b", 0.80), raw_vehicle("c", None)])


# --- configuration -----------------------------------------------------------

def test_default_settings_are_for_local_dev(monkeypatch):
    for var in ("CASSANDRA_HOSTS", "CASSANDRA_RF", "CASSANDRA_KEYSPACE"):
        monkeypatch.delenv(var, raising=False)
    s = cassandra_settings()
    assert s["hosts"] == ["127.0.0.1"] and s["rf"] == 1 and s["keyspace"] == "mobility"


def test_production_settings_from_environment(monkeypatch):
    monkeypatch.setenv("CASSANDRA_HOSTS", "cassandra-0.cassandra, cassandra-1.cassandra,")
    monkeypatch.setenv("CASSANDRA_RF", "3")
    monkeypatch.setenv("CASSANDRA_WRITE_CONSISTENCY", "quorum")
    s = cassandra_settings()
    assert s["hosts"] == ["cassandra-0.cassandra", "cassandra-1.cassandra"]
    assert s["rf"] == 3 and s["consistency"] == "QUORUM"


# --- préparation des lignes --------------------------------------------------

def test_rows_have_partition_key_day_and_hour(fleet):
    rows = snapshot_rows(fleet, NOW)
    assert len(rows) == 3
    day, hour, ingested_at, vehicle_id = rows[0][:4]
    assert (day, hour, ingested_at, vehicle_id) == (date(2026, 12, 4), 10, NOW, "a")


def test_rows_convert_missing_values_to_null(fleet):
    unknown = snapshot_rows(fleet, NOW)[2]
    assert unknown[7] is None          # battery_pct
    assert unknown[9] == "inconnu"     # battery_level
    assert type(unknown[10]) is bool   # is_available : bool Python


# --- fausse session Cassandra ------------------------------------------------

class FakePrepared:
    consistency_level = None


class FakeSession:
    def __init__(self):
        self.executed = []
        self.prepared = None

    def execute(self, cql):
        self.executed.append(" ".join(cql.split()))

    def prepare(self, cql):
        self.prepared = FakePrepared()
        self.prepared.cql = cql
        return self.prepared


def test_ensure_schema_uses_requested_replication_factor():
    session = FakeSession()
    ensure_schema(session, "mobility", "datacenter1", 3)
    keyspace_cql, table_cql = session.executed
    assert "'datacenter1': 3" in keyspace_cql
    assert "PRIMARY KEY ((day, hour), ingested_at, vehicle_id)" in table_cql
    assert "default_time_to_live = 2592000" in table_cql


def test_save_history_writes_all_rows_with_consistency(fleet, monkeypatch):
    calls = {}

    def fake_concurrent(session, statement, rows, **kwargs):
        calls["rows"] = rows
        calls["kwargs"] = kwargs

    monkeypatch.setattr(load_cassandra, "execute_concurrent_with_args", fake_concurrent)
    session = FakeSession()
    assert save_history(session, "mobility", fleet, NOW, "QUORUM") == 3
    assert session.prepared.consistency_level == ConsistencyLevel.QUORUM
    assert len(calls["rows"]) == 3
    assert calls["kwargs"]["raise_on_first_error"] is True


def test_save_history_with_empty_fleet_does_nothing():
    session = FakeSession()
    assert save_history(session, "mobility", transform([]), NOW) == 0
    assert session.prepared is None


def test_write_history_opens_and_always_closes_cluster(fleet, monkeypatch):
    events = []

    class FakeCluster:
        def __init__(self, hosts, port, **options):
            events.append(("init", tuple(hosts), port))

        def connect(self):
            return FakeSession()

        def shutdown(self):
            events.append(("shutdown",))

    monkeypatch.setattr(load_cassandra, "Cluster", FakeCluster)
    monkeypatch.setattr(load_cassandra, "execute_concurrent_with_args", lambda *a, **k: None)
    monkeypatch.delenv("CASSANDRA_HOSTS", raising=False)
    assert load_cassandra.write_history(fleet, NOW) == 3
    assert events == [("init", ("127.0.0.1",), 9042), ("shutdown",)]


# --- ETL : comportement quand Cassandra tombe ---------------------------------

class FakePgConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def etl_without_postgres(monkeypatch):
    monkeypatch.setattr(run_etl, "get_vehicles", lambda: [raw_vehicle("a", 0.5)])
    monkeypatch.setattr(run_etl, "get_current_weather", lambda: None)
    monkeypatch.setattr(run_etl, "save_snapshot", lambda conn, df, summary: len(df))


def test_etl_writes_history_after_postgres(etl_without_postgres, monkeypatch):
    written = []
    monkeypatch.setattr(run_etl, "write_history", lambda df, ts: written.append(len(df)) or len(df))
    assert run_etl.run(connect=lambda url, autocommit: FakePgConnection()) == 0
    assert written == [1]


@pytest.mark.parametrize("error", [
    NoHostAvailable("aucun nœud joignable", {}),
    Unavailable("pas assez de réplicas", consistency=ConsistencyLevel.QUORUM,
                required_replicas=2, alive_replicas=1),
])
def test_etl_reports_failure_when_cassandra_is_down(etl_without_postgres, monkeypatch, error):
    def broken(df, ts):
        raise error
    monkeypatch.setattr(run_etl, "write_history", broken)
    assert run_etl.run(connect=lambda url, autocommit: FakePgConnection()) == 1


# --- intégration : vrai Cassandra (docker-compose.dev.yml) -------------------

def test_integration_write_and_read_back(fleet, monkeypatch):
    from cassandra.cluster import Cluster

    monkeypatch.setenv("CASSANDRA_KEYSPACE", "mobility_test")
    s = cassandra_settings()
    cluster = Cluster(s["hosts"], port=s["port"], connect_timeout=3)
    try:
        session = cluster.connect()
    except NoHostAvailable:
        cluster.shutdown()
        pytest.skip("Cassandra non disponible : test d'intégration ignoré")
    try:
        ensure_schema(session, "mobility_test", s["datacenter"], 1)
        when = datetime(2000, 1, 1, 8, 0, tzinfo=timezone.utc)
        assert save_history(session, "mobility_test", fleet, when, "ONE") == 3
        rows = session.execute(
            "SELECT vehicle_id, battery_level FROM mobility_test.vehicle_snapshots "
            "WHERE day = %s AND hour = %s", (date(2000, 1, 1), 8))
        assert {r.vehicle_id: r.battery_level for r in rows} == {
            "a": "critique", "b": "correct", "c": "inconnu"}
    finally:
        session.execute("DROP KEYSPACE IF EXISTS mobility_test")
        cluster.shutdown()