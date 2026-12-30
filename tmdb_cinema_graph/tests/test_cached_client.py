"""Tests for CachedTMDbClient: what it asks TMDb, and what it caches.

Uses an in-memory SQLite database, and a fake TMDb behind the client's
``_get`` that records every request, so no real HTTP calls are made.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
import sqlalchemy
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tmdb_cinema_graph.cache.cached_client import CachedTMDbClient
from tmdb_cinema_graph.cache.operations import store_person_movies
from tmdb_cinema_graph.cache.orm_models import (
    Base,
    MovieRecord,
    PersonRecord,
)
from tmdb_cinema_graph.filters import MovieFilter
from tmdb_cinema_graph.service.puzzles import _random_walk
from tmdb_cinema_graph.tmdb.config import TMDbConfig
from tmdb_cinema_graph.tmdb_models import MovieCreditRole, Person


@pytest.fixture
def engine():
    # The client does its database work in worker threads, so every thread must
    # share the one in-memory database.
    eng = sqlalchemy.create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=eng)
    return eng


@pytest.fixture
def config():
    return TMDbConfig(api_key="test-key")


MAX_AGE = timedelta(days=90)


@pytest.fixture
def client(config, engine):
    return CachedTMDbClient(config, engine=engine, max_age=MAX_AGE)


# -- a fake TMDb ----------------------------------------------------------------

PERSON = {"id": 6193, "name": "Leonardo DiCaprio", "popularity": 80.0}
FILMOGRAPHY = [
    {
        "id": 597,
        "title": "Titanic",
        "release_date": "1997-12-19",
        "popularity": 85.0,
        "vote_average": 7.9,
        "vote_count": 25000,
        "character": "Jack Dawson",
        "order": 0,
    },
    {
        "id": 27205,
        "title": "Inception",
        "release_date": "2010-07-16",
        "popularity": 90.0,
        "vote_average": 8.4,
        "vote_count": 36000,
        "character": "Cobb",
        "order": 0,
    },
]
FILM = {"id": 27205, "title": "Inception", "popularity": 90.0}
CAST = [
    {"id": 6193, "name": "Leonardo DiCaprio", "character": "Cobb", "order": 0},
    {"id": 24045, "name": "Joseph Gordon-Levitt", "character": "Arthur", "order": 1},
]


class FakeTMDb:
    """Answers the client's requests from tables, and records each one.

    Appended credits carry no id, as the most a test may assume of TMDb. The
    separate credits endpoints are served too, so that a test can show what a
    client using them asks for.
    """

    def __init__(self) -> None:
        self.people = {PERSON["id"]: (PERSON, FILMOGRAPHY)}
        self.films = {FILM["id"]: (FILM, CAST)}
        self.requests: list[tuple[str, dict | None]] = []

    async def get(self, path: str, params: dict | None = None) -> dict:
        self.requests.append((path, params))
        kind, tmdb_id, *rest = path.strip("/").split("/")
        tmdb_id = int(tmdb_id)
        append = (params or {}).get("append_to_response")
        if kind == "person" and not rest:
            person, films = self.people[tmdb_id]
            if append == "movie_credits":
                return {**person, "movie_credits": {"cast": films, "crew": []}}
            return person
        if kind == "person" and rest == ["movie_credits"]:
            return {"id": tmdb_id, "cast": self.people[tmdb_id][1], "crew": []}
        if kind == "movie" and not rest:
            film, cast = self.films[tmdb_id]
            if append == "credits":
                return {**film, "credits": {"cast": cast, "crew": []}}
            return film
        if kind == "movie" and rest == ["credits"]:
            return {"id": tmdb_id, "cast": self.films[tmdb_id][1], "crew": []}
        raise AssertionError(f"unexpected request: {path} {params}")


@pytest.fixture
def tmdb(client, monkeypatch):
    fake = FakeTMDb()
    monkeypatch.setattr(client, "_get", fake.get)
    return fake


FILMOGRAPHY_REQUEST = ("/person/6193", {"append_to_response": "movie_credits"})
CAST_REQUEST = ("/movie/27205", {"append_to_response": "credits"})


def _age(engine, model, column, tmdb_id):
    old = datetime.now(UTC).replace(tzinfo=None) - MAX_AGE - timedelta(days=1)
    with engine.begin() as conn:
        conn.execute(
            sqlalchemy.update(model)
            .where(model.tmdb_id == tmdb_id)
            .values({column: old})
        )


# -- filmographies --------------------------------------------------------------


class TestGetPersonMovies:
    async def test_a_miss_is_one_request(self, client, tmdb):
        result = await client.get_person_movies(6193)

        assert tmdb.requests == [FILMOGRAPHY_REQUEST]
        assert [m.title for m in result] == ["Inception", "Titanic"]

    async def test_a_hit_makes_no_request(self, client, tmdb):
        await client.get_person_movies(6193)
        tmdb.requests.clear()

        result = await client.get_person_movies(6193)

        assert tmdb.requests == []
        assert [m.title for m in result] == ["Inception", "Titanic"]

    async def test_a_cached_filmography_keeps_its_votes(self, client, tmdb):
        await client.get_person_movies(6193)

        result = await client.get_person_movies(6193)

        assert [(m.vote_average, m.vote_count) for m in result] == [
            (8.4, 36000),
            (7.9, 25000),
        ]

    async def test_trust_cache_false_asks_tmdb(self, client, tmdb):
        await client.get_person_movies(6193)

        await client.get_person_movies(6193, trust_cache=False)

        assert tmdb.requests == [FILMOGRAPHY_REQUEST, FILMOGRAPHY_REQUEST]

    async def test_the_whole_filmography_is_cached(self, client, tmdb):
        films = [
            {"id": i, "title": f"Film {i}", "popularity": float(i)} for i in range(30)
        ]
        tmdb.people[6193] = (PERSON, films)

        first = await client.get_person_movies(6193, limit=15)
        second = await client.get_person_movies(6193, limit=20)

        assert len(first) == 15
        assert len(second) == 20
        assert tmdb.requests == [FILMOGRAPHY_REQUEST]

    async def test_unused_films_are_not_returned_fresh_or_cached(self, client, tmdb):
        films = [*FILMOGRAPHY, {"id": 1, "title": "Adult", "adult": True}]
        tmdb.people[6193] = (PERSON, films)

        fresh = await client.get_person_movies(6193)
        cached = await client.get_person_movies(6193)

        assert [m.id for m in fresh] == [m.id for m in cached] == [27205, 597]

    async def test_a_person_from_a_cast_has_no_filmography(self, client, tmdb):
        """Caching a cast writes its people, not their filmographies."""
        await client.get_movie_cast(27205)

        await client.get_person_movies(6193)

        assert tmdb.requests == [CAST_REQUEST, FILMOGRAPHY_REQUEST]


# -- casts ------------------------------------------------------------------------


class TestGetMovieCast:
    async def test_a_miss_is_one_request(self, client, tmdb):
        result = await client.get_movie_cast(27205)

        assert tmdb.requests == [CAST_REQUEST]
        assert [c.name for c in result] == ["Leonardo DiCaprio", "Joseph Gordon-Levitt"]

    async def test_a_hit_makes_no_request(self, client, tmdb):
        await client.get_movie_cast(27205)
        tmdb.requests.clear()

        result = await client.get_movie_cast(27205)

        assert tmdb.requests == []
        assert [c.name for c in result] == ["Leonardo DiCaprio", "Joseph Gordon-Levitt"]

    async def test_trust_cache_false_asks_tmdb(self, client, tmdb):
        await client.get_movie_cast(27205)

        await client.get_movie_cast(27205, trust_cache=False)

        assert tmdb.requests == [CAST_REQUEST, CAST_REQUEST]

    async def test_a_film_from_a_filmography_has_no_cast(self, client, tmdb):
        """Caching a filmography writes its films, not their casts."""
        await client.get_person_movies(6193)

        await client.get_movie_cast(27205)

        assert tmdb.requests == [FILMOGRAPHY_REQUEST, CAST_REQUEST]

    async def test_an_unused_films_cast_is_answered_but_not_cached(self, client, tmdb):
        tmdb.films[27205] = ({**FILM, "adult": True}, CAST)

        first = await client.get_movie_cast(27205)
        second = await client.get_movie_cast(27205)

        assert [c.name for c in first] == [c.name for c in second]
        assert tmdb.requests == [CAST_REQUEST, CAST_REQUEST]


# -- the walk ---------------------------------------------------------------------


async def test_the_walk_is_answered_from_cached_filmographies(client, tmdb):
    """A filmography the walk has fetched once is not fetched again (GEN-444)."""
    tmdb.people[24045] = (
        {"id": 24045, "name": "Joseph Gordon-Levitt", "popularity": 50.0},
        [],
    )
    start = Person(**PERSON)

    with patch("tmdb_cinema_graph.service.puzzles.random") as chosen:
        chosen.choice.side_effect = lambda options: options[0]
        for _ in range(2):
            await _random_walk(client, start, hops=1, min_popularity=5.0)

    filmographies = [
        (path, params)
        for path, params in tmdb.requests
        if path.startswith("/person/6193")
        and ("movie_credits" in path or params == FILMOGRAPHY_REQUEST[1])
    ]
    assert len(filmographies) == 1, filmographies


# -- the database work runs off the event loop -----------------------------------


class TestDatabaseWorkIsOffTheEventLoop:
    async def test_reads_and_writes_run_in_a_worker_thread(
        self, client, tmdb, monkeypatch
    ):
        import threading

        from tmdb_cinema_graph.cache import cached_client

        loop_thread = threading.get_ident()
        seen = {}

        def spy(name, real):
            def wrapper(*args, **kwargs):
                seen[name] = threading.get_ident()
                return real(*args, **kwargs)

            monkeypatch.setattr(cached_client, name, wrapper)

        for name in (
            "store_person_movies",
            "get_cached_person_movies",
            "store_movie_cast",
            "get_cached_movie_cast",
        ):
            spy(name, getattr(cached_client, name))

        await client.get_person_movies(6193)
        await client.get_person_movies(6193)
        await client.get_movie_cast(27205)
        await client.get_movie_cast(27205)

        assert set(seen) == {
            "store_person_movies",
            "get_cached_person_movies",
            "store_movie_cast",
            "get_cached_movie_cast",
        }
        assert all(thread != loop_thread for thread in seen.values()), seen


# -- expiry -----------------------------------------------------------------------


class TestMaxAge:
    def test_max_age_is_required(self, config, engine):
        with pytest.raises(TypeError):
            CachedTMDbClient(config, engine=engine)

    @pytest.mark.parametrize("bad", [timedelta(0), timedelta(days=-1)])
    def test_max_age_must_be_positive(self, config, engine, bad):
        with pytest.raises(ValueError):
            CachedTMDbClient(config, engine=engine, max_age=bad)

    def test_a_long_max_age_is_allowed(self, config, engine):
        CachedTMDbClient(config, engine=engine, max_age=timedelta(days=3650))

    async def test_an_expired_filmography_is_a_miss(self, client, engine, tmdb):
        await client.get_person_movies(6193)
        _age(engine, PersonRecord, "filmography_fetched_at", 6193)

        await client.get_person_movies(6193)

        assert tmdb.requests == [FILMOGRAPHY_REQUEST, FILMOGRAPHY_REQUEST]

    async def test_a_refreshed_person_row_does_not_refresh_the_filmography(
        self, client, engine, tmdb
    ):
        """Fetching a cast rewrites the person row, not their filmography."""
        await client.get_person_movies(6193)
        _age(engine, PersonRecord, "filmography_fetched_at", 6193)
        await client.get_movie_cast(27205)

        await client.get_person_movies(6193)

        assert tmdb.requests == [
            FILMOGRAPHY_REQUEST,
            CAST_REQUEST,
            FILMOGRAPHY_REQUEST,
        ]

    async def test_an_expired_cast_is_a_miss(self, client, engine, tmdb):
        await client.get_movie_cast(27205)
        _age(engine, MovieRecord, "cast_fetched_at", 27205)

        await client.get_movie_cast(27205)

        assert tmdb.requests == [CAST_REQUEST, CAST_REQUEST]


async def test_a_cached_film_passes_the_filter_a_fresh_one_passes(client, engine):
    """Cached films keep their votes and language (cinema-game ADR 0012)."""
    rated = MovieCreditRole(
        id=100,
        title="Rated",
        original_language="en",
        vote_average=7.0,
        vote_count=900,
        popularity=30.0,
    )
    easy = MovieFilter(min_vote_average=5.5, min_vote_count=500, min_popularity=5.0)
    assert easy.accepts(rated)
    with Session(bind=engine) as session:
        store_person_movies(session, Person(**PERSON), [rated])

    cached = await client.get_person_movies(PERSON["id"], trust_cache=True)

    assert [m.id for m in cached] == [100]
    assert easy.accepts(cached[0])
