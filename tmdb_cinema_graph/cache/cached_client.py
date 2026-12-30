"""A TMDb client that caches results in a database.

Database work is synchronous, so the async methods run it in a worker thread
with ``asyncio.to_thread`` rather than blocking the caller's event loop.
"""

import asyncio
from datetime import timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from ..filters import is_unused
from ..tmdb.client import TMDbClient
from ..tmdb.config import TMDbConfig
from ..tmdb_models import CastMember, Movie, MovieCreditRole, Person
from .operations import (
    get_cached_movie_cast,
    get_cached_person_movies,
    store_movie_cast,
    store_person_movies,
)
from .orm_models import MovieRecord, PersonRecord, utcnow
from .schema import ensure_schema


class CachedTMDbClient(TMDbClient):
    """A TMDb client that answers filmographies and casts from a cache.

    A filmography or cast missing from the cache, or older than ``max_age``,
    is fetched from TMDb in one request, together with its person or movie,
    and cached in full. Films the game never uses are not cached, and are left
    out of filmographies, so that a cached answer and a fresh one agree
    (cinema-game ADR 0012).
    """

    def __init__(self, config: TMDbConfig, engine: Engine, *, max_age: timedelta):
        """Create the client, and create or upgrade the cache tables.

        Args:
            config: The TMDb configuration.
            engine: The cache database, PostgreSQL or SQLite. The client has no
                opinion about how it is configured, with one exception: the
                database work runs in worker threads, so an in-memory SQLite
                engine must use ``StaticPool`` and
                ``check_same_thread=False``, or each thread sees its own empty
                database. On Postgres, serialise construction across
                processes; see ``ensure_schema``.
            max_age: How long cached data stays usable. Older data is treated
                as absent and fetched again. The client never deletes it: call
                ``operations.purge_expired`` for that, when the service that
                owns the database chooses.

        Raises:
            ValueError: If ``max_age`` is not positive.
        """
        if max_age <= timedelta(0):
            raise ValueError(f"max_age must be positive, not {max_age}")
        super().__init__(config)
        self.engine = engine
        self.max_age = max_age
        ensure_schema(engine)

    def _fresh_since(self):
        return utcnow() - self.max_age

    # -- synchronous database work, run in a worker thread ------------------

    def _read_person_movies(
        self, person_id: int, limit: int
    ) -> list[MovieCreditRole] | None:
        with Session(bind=self.engine) as session:
            since = self._fresh_since()
            person = session.get(PersonRecord, person_id)
            if (
                person is None
                or person.filmography_fetched_at is None
                or person.filmography_fetched_at < since
            ):
                return None
            cached = get_cached_person_movies(session, person_id, since=since)
            if not cached:
                return None
            results = [
                MovieCreditRole(
                    id=credit.movie.tmdb_id,
                    title=credit.movie.title,
                    release_date=credit.movie.release_date,
                    poster_path=credit.movie.poster_path,
                    popularity=credit.movie.popularity,
                    original_language=credit.movie.original_language,
                    vote_average=credit.movie.vote_average,
                    vote_count=credit.movie.vote_count,
                    character=credit.character,
                    order=credit.credit_order,
                )
                for credit in cached
            ]
            results.sort(key=lambda m: m.popularity, reverse=True)
            return results[:limit]

    def _write_person_movies(
        self, person: Person, movies: list[MovieCreditRole]
    ) -> None:
        with Session(bind=self.engine) as session:
            store_person_movies(session, person, movies)

    def _read_movie_cast(self, movie_id: int) -> list[CastMember] | None:
        with Session(bind=self.engine) as session:
            since = self._fresh_since()
            movie = session.get(MovieRecord, movie_id)
            if (
                movie is None
                or movie.cast_fetched_at is None
                or movie.cast_fetched_at < since
            ):
                return None
            cached = get_cached_movie_cast(session, movie_id, since=since)
            if not cached:
                return None
            return [
                CastMember(
                    id=credit.person.tmdb_id,
                    name=credit.person.name,
                    profile_path=credit.person.profile_path,
                    popularity=credit.person.popularity,
                    character=credit.character,
                    order=credit.credit_order,
                )
                for credit in cached
            ]

    def _write_movie_cast(self, movie: Movie, cast: list[CastMember]) -> None:
        with Session(bind=self.engine) as session:
            store_movie_cast(session, movie, cast)

    # -- API ----------------------------------------------------------------

    async def get_person_movies(
        self, person_id: int, limit: int = 20, trust_cache: bool = True
    ) -> list[MovieCreditRole]:
        """The movies a person acted in, most popular first.

        Films the game never uses are left out.

        Args:
            person_id: The person's TMDb id.
            limit: The most movies to return.
            trust_cache: Whether to answer from the cache. On by default.
        """
        if trust_cache:
            cached = await asyncio.to_thread(self._read_person_movies, person_id, limit)
            if cached is not None:
                return cached

        person, movies = await self.get_person_with_movies(person_id)
        await asyncio.to_thread(self._write_person_movies, person, movies)
        return [m for m in movies if not is_unused(m)][:limit]

    async def get_movie_cast(
        self, movie_id: int, trust_cache: bool = True
    ) -> list[CastMember]:
        """A movie's cast, in billing order.

        Args:
            movie_id: The movie's TMDb id.
            trust_cache: Whether to return a cached cast. On by default.
        """
        if trust_cache:
            cached = await asyncio.to_thread(self._read_movie_cast, movie_id)
            if cached is not None:
                return cached

        # The cast of a film the game never uses is answered, but not cached.
        movie, cast = await self.get_movie_with_cast(movie_id)
        await asyncio.to_thread(self._write_movie_cast, movie, cast)
        return cast
