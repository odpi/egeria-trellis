"""Resource Explorer names itself on its PostgreSQL connections: the product and nothing else, and a name the person who
runs it has set is the one used."""
from __future__ import annotations

import pytest

from resource_explorer.surveyors.database.connection import CONNECTION_NAME, PostgreSQLConnection


def _pg():
    from resource_explorer.config import get_config

    return get_config().pgvector


def _name(conn) -> str:
    """What the server itself lists this connection as."""
    with conn.cursor() as cur:
        cur.execute("SELECT application_name FROM pg_stat_activity WHERE pid = pg_backend_pid()")
        return cur.fetchone()[0]


def test_the_name_is_fixed_and_fits():
    assert CONNECTION_NAME == "Egeria Resource Explorer"
    assert CONNECTION_NAME.isascii() and len(CONNECTION_NAME) < 64      # PostgreSQL cuts a longer one


def test_a_survey_connection_passes_it_as_the_fallback_and_never_overrides(monkeypatch):
    import psycopg2

    got = {}
    monkeypatch.setattr(psycopg2, "connect", lambda **k: got.update(k) or object())
    PostgreSQLConnection("h", 5432, "d", "u", "fake-pw", connect_timeout=3).connect()
    assert got["fallback_application_name"] == CONNECTION_NAME and "application_name" not in got
    assert got["connect_timeout"] == 3


@pytest.mark.requires_pgvector
def test_the_server_lists_a_surveys_connection_by_that_name(monkeypatch):
    monkeypatch.delenv("PGAPPNAME", raising=False)
    cfg = _pg()
    c = PostgreSQLConnection(cfg.host, cfg.port, cfg.dbname, cfg.db_user, cfg.password, connect_timeout=5)
    conn = c.connect()
    try:
        assert _name(conn) == CONNECTION_NAME
    finally:
        conn.close()
    monkeypatch.setenv("PGAPPNAME", "nightly run")
    conn = c.connect()
    try:
        assert _name(conn) == "nightly run", "a name the person set wins"
    finally:
        conn.close()


@pytest.mark.requires_pgvector
def test_the_schema_step_and_the_step_reader_say_it_too(monkeypatch):
    from urllib.parse import quote

    from resource_explorer.schema_stores import _pg_connect
    from resource_explorer.surveyors.survey_step_host import _open_read_only

    monkeypatch.delenv("PGAPPNAME", raising=False)
    cfg = _pg()
    url = f"postgresql://{quote(cfg.db_user)}:{quote(cfg.password)}@{cfg.host}:{cfg.port}/{cfg.dbname}"
    for conn, want in ((_pg_connect(cfg), CONNECTION_NAME), (_open_read_only(url)[0], CONNECTION_NAME),
                       (_open_read_only(url + "?application_name=mine")[0], "mine")):
        try:
            assert _name(conn) == want
        finally:
            conn.close()
