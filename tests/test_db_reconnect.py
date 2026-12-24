import pathlib
import sys

import psycopg2
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import app as app_module


class FakeCursor:
    def __init__(self, conn):
        self._conn = conn
        self.closed = False

    def execute(self, query, params=None):
        self._conn.execute_calls.append(query)
        if self._conn.fail_on_probe:
            error = self._conn.fail_on_probe
            self._conn.fail_on_probe = None
            raise error

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, fail_on_probe=None, closed=0):
        self.fail_on_probe = fail_on_probe
        self.closed = closed
        self.autocommit = False
        self.execute_calls = []
        self.closed_by_app = False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed_by_app = True
        self.closed = 1


@pytest.fixture(autouse=True)
def reset_db():
    app_module._db = None
    yield
    app_module._db = None


def _fake_config(monkeypatch):
    monkeypatch.setattr(app_module, "config", lambda: {"db": {"dsn": "postgresql://test"}})


def test_db_reuses_healthy_connection(monkeypatch):
    _fake_config(monkeypatch)
    healthy = FakeConnection()
    connect_calls = []
    monkeypatch.setattr(
        app_module.psycopg2, "connect", lambda **kw: connect_calls.append(kw) or healthy
    )

    first = app_module.db()
    second = app_module.db()

    assert first is healthy
    assert second is healthy
    assert len(connect_calls) == 1
    assert "SELECT 1" in healthy.execute_calls


def test_db_replaces_connection_closed_by_server(monkeypatch):
    _fake_config(monkeypatch)
    stale = FakeConnection(fail_on_probe=psycopg2.InterfaceError("connection already closed"))
    fresh = FakeConnection()
    connect_calls = []

    def fake_connect(**kwargs):
        connect_calls.append(kwargs)
        return fresh

    monkeypatch.setattr(app_module.psycopg2, "connect", fake_connect)
    app_module._db = stale

    result = app_module.db()

    assert result is fresh
    assert len(connect_calls) == 1
    assert stale.closed_by_app is True
    assert fresh.autocommit is True
    assert app_module._db is fresh


def test_db_replaces_connection_on_operational_error(monkeypatch):
    _fake_config(monkeypatch)
    stale = FakeConnection(fail_on_probe=psycopg2.OperationalError("server closed the connection"))
    fresh = FakeConnection()
    monkeypatch.setattr(app_module.psycopg2, "connect", lambda **kw: fresh)
    app_module._db = stale

    assert app_module.db() is fresh


def test_db_replaces_connection_when_closed_flag_is_set(monkeypatch):
    _fake_config(monkeypatch)
    stale = FakeConnection(closed=1)
    fresh = FakeConnection()
    monkeypatch.setattr(app_module.psycopg2, "connect", lambda **kw: fresh)
    app_module._db = stale

    assert app_module.db() is fresh
    assert stale.execute_calls == []
