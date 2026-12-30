"""The service builds its cached TMDb client from the environment."""

import logging
import os
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from tmdb_cinema_graph.cache.cached_client import CachedTMDbClient
from tmdb_cinema_graph.cache.operations import store_person_movies
from tmdb_cinema_graph.cache.orm_models import Base, PersonRecord
from tmdb_cinema_graph.cache.schema import StaleCacheSchema
from tmdb_cinema_graph.service import settings
from tmdb_cinema_graph.service.main import app_from_environment
from tmdb_cinema_graph.service.settings import cache_url, client_from_environment
from tmdb_cinema_graph.tmdb_models import MovieCreditRole, Person


@pytest.fixture
def sqlite_url(tmp_path):
    return f"sqlite:///{tmp_path / 'cache.db'}"


@pytest.fixture
def environ(sqlite_url):
    return {"TMDB_API_KEY": "test-key", "TMDB_CACHE_URL": sqlite_url}


def test_the_key_is_required(environ):
    del environ["TMDB_API_KEY"]

    with pytest.raises(RuntimeError, match="TMDB_API_KEY"):
        client_from_environment(environ=environ)


def test_the_cache_url_is_required(environ):
    environ["TMDB_CACHE_URL"] = "  "

    with pytest.raises(RuntimeError, match="TMDB_CACHE_URL"):
        client_from_environment(environ=environ)


@pytest.mark.parametrize(
    ("given", "used"),
    [
        ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("sqlite:////tmp/cache.db", "sqlite:////tmp/cache.db"),
    ],
)
def test_a_postgres_url_uses_psycopg(given, used):
    assert cache_url(given) == used


def test_the_client_is_cached_for_ninety_days(environ, sqlite_url):
    client = client_from_environment(environ=environ)

    assert isinstance(client, CachedTMDbClient)
    assert client.config.api_key == "test-key"
    assert client.max_age == timedelta(days=90)
    tables = sqlalchemy.inspect(sqlalchemy.create_engine(sqlite_url)).get_table_names()
    assert set(tables) == set(Base.metadata.tables)


def test_expired_rows_are_purged_at_startup(environ, sqlite_url):
    client_from_environment(environ=environ)
    engine = sqlalchemy.create_engine(sqlite_url)
    with Session(engine) as session:
        store_person_movies(
            session, Person(id=1, name="Someone"), [MovieCreditRole(id=2, title="F")]
        )
    old = (datetime.now(UTC) - timedelta(days=91)).strftime("%Y-%m-%d %H:%M:%S")
    with engine.begin() as conn:
        for table in ("credit", "movie", "person"):
            conn.execute(
                sqlalchemy.text(f"UPDATE {table} SET fetched_at = :old"), {"old": old}
            )

    client_from_environment(environ=environ)

    with Session(engine) as session:
        assert session.get(PersonRecord, 1) is None


def test_a_failed_purge_does_not_stop_the_service(environ, monkeypatch, caplog):
    def fails(*args, **kwargs):
        raise SQLAlchemyError("purge failed")

    monkeypatch.setattr(settings, "purge_expired", fails)

    with caplog.at_level(logging.ERROR):
        client = client_from_environment(environ=environ)

    assert isinstance(client, CachedTMDbClient)
    assert "purge" in caplog.text


def test_an_old_cache_stops_the_service(environ, sqlite_url):
    engine = sqlalchemy.create_engine(sqlite_url)
    with engine.begin() as conn:
        conn.execute(
            sqlalchemy.text(
                "CREATE TABLE credit (id INTEGER PRIMARY KEY, person_id INTEGER, "
                "movie_id INTEGER)"
            )
        )

    with pytest.raises(StaleCacheSchema):
        client_from_environment(environ=environ)


def test_the_client_is_built_on_postgres():
    url = os.getenv("TEST_DATABASE_URL", "")
    if not url.startswith("postgres"):
        pytest.skip("needs a real Postgres in TEST_DATABASE_URL")
    engine = sqlalchemy.create_engine(url)
    Base.metadata.drop_all(engine)

    client = client_from_environment(
        environ={"TMDB_API_KEY": "test-key", "TMDB_CACHE_URL": url}
    )

    assert isinstance(client, CachedTMDbClient)
    assert set(sqlalchemy.inspect(engine).get_table_names()) >= set(
        Base.metadata.tables
    )
    Base.metadata.drop_all(engine)


@pytest.mark.usefixtures("restore_root_logger")
def test_the_app_is_built_from_the_environment(environ, monkeypatch):
    for name, value in environ.items():
        monkeypatch.setenv(name, value)

    http = TestClient(app_from_environment())

    assert http.get("/v1/health").json() == {"status": "ok"}
    assert http.get("/v1/about").json()["source"] == "tmdb"
