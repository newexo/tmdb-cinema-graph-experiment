"""Async HTTP client for the TMDb API.

Returns the rich pydantic models defined in ``tmdb_models``. Image paths are
returned as raw TMDb paths; callers can prefix them with ``config.image_base``
or ``config.backdrop_base`` via ``build_image_url``.
"""

import logging
import re

import httpx

from ..tmdb_models import (
    CastMember,
    Movie,
    MovieCreditRole,
    MovieCredits,
    Person,
    PersonMovieCredits,
)
from .config import TMDbConfig

# TMDb's v3 API takes the key as a URL parameter. httpx logs each request's URL,
# and puts it in the message of every HTTPStatusError.
_API_KEY = re.compile(r"(api_key=)[^&\s'\"]+")


def redact(text: str) -> str:
    """``text`` with the value of every ``api_key`` URL parameter hidden."""
    return _API_KEY.sub(r"\1REDACTED", text)


class _RedactKey(logging.Filter):
    """Hides the key in httpx's log records before any handler sees them."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True


_httpx_logger = logging.getLogger("httpx")
if not any(isinstance(f, _RedactKey) for f in _httpx_logger.filters):
    _httpx_logger.addFilter(_RedactKey())


class TMDbClient:
    """Fetches people, movies and credits from the TMDb API.

    Every call makes one HTTP request. Nothing is cached; see
    ``CachedTMDbClient`` for that.
    """

    def __init__(self, config: TMDbConfig):
        self.config = config

    async def _get(self, path: str, params: dict | None = None) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.config.base_url}{path}",
                params={"api_key": self.config.api_key, **(params or {})},
                timeout=self.config.timeout,
            )
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as error:
                # from None: the original, chained, would print the key.
                raise httpx.HTTPStatusError(
                    redact(str(error)), request=error.request, response=error.response
                ) from None
            return response.json()

    async def search_person(self, name: str) -> Person | None:
        """The best match for ``name``, or None if TMDb finds nobody."""
        data = await self._get("/search/person", {"query": name})
        results = data.get("results", [])
        if not results:
            return None
        return Person(**results[0])

    async def get_person_movies(
        self, person_id: int, limit: int = 20
    ) -> list[MovieCreditRole]:
        """The movies a person acted in, most popular first.

        Args:
            person_id: The person's TMDb id.
            limit: The most movies to return.
        """
        data = await self._get(f"/person/{person_id}/movie_credits")
        credits = PersonMovieCredits(**data)
        credits.cast.sort(key=lambda m: m.popularity, reverse=True)
        return credits.cast[:limit]

    async def get_person_with_movies(
        self, person_id: int
    ) -> tuple[Person, list[MovieCreditRole]]:
        """A person and every movie they acted in, most popular first.

        One request: the person's details with their filmography appended.
        """
        data = await self._get(
            f"/person/{person_id}", {"append_to_response": "movie_credits"}
        )
        # An appended object need not repeat the person's id.
        credits = PersonMovieCredits(**{**data["movie_credits"], "id": person_id})
        credits.cast.sort(key=lambda m: m.popularity, reverse=True)
        return Person(**data), credits.cast

    async def search_movie(self, title: str) -> Movie | None:
        """The best match for ``title``, or None if TMDb finds nothing."""
        results = await self.search_movies(title)
        return results[0] if results else None

    async def search_movies(self, title: str) -> list[Movie]:
        """The first page of movies matching ``title``, best match first."""
        data = await self._get("/search/movie", {"query": title})
        return [Movie(**m) for m in data.get("results", [])]

    async def get_movie_cast(self, movie_id: int) -> list[CastMember]:
        """A movie's cast, in billing order."""
        credits = await self.get_movie_credits(movie_id)
        return credits.cast

    async def get_movie_with_cast(
        self, movie_id: int
    ) -> tuple[Movie, list[CastMember]]:
        """A movie and its cast, in billing order.

        One request: the movie's details with its credits appended.
        """
        data = await self._get(f"/movie/{movie_id}", {"append_to_response": "credits"})
        # An appended object need not repeat the movie's id.
        credits = MovieCredits(**{**data["credits"], "id": movie_id})
        return Movie(**data), credits.cast

    async def get_movie_credits(self, movie_id: int) -> MovieCredits:
        """A movie's cast and crew."""
        data = await self._get(f"/movie/{movie_id}/credits")
        return MovieCredits(**data)

    async def get_person_details(self, person_id: int) -> Person | None:
        """A person's details, or None if the request fails for any reason."""
        try:
            data = await self._get(f"/person/{person_id}")
            return Person(**data)
        except Exception:
            return None

    async def get_popular_people(self, page: int = 1) -> list[Person]:
        """One page of TMDb's list of currently popular people."""
        data = await self._get("/person/popular", {"page": page})
        return [Person(**p) for p in data.get("results", [])]
