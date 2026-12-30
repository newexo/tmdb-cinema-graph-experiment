"""The service's HTTP API, version 1.

This module is the only one that imports FastAPI.
"""

from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, HTTPException, Path, Query
from pydantic import BaseModel

from ..tmdb.client import TMDbClient
from ..tmdb_models import Movie as TMDbMovie
from ..tmdb_models import Person as TMDbPerson
from .matching import find_actor_in_cast
from .puzzles import generate_puzzle

SOURCE = "tmdb"

# TMDb's API Terms of Use (3) require this notice, with one of TMDb's approved
# logos, "prominently in or on Your Application". "product" is one of the
# words the terms offer. The game shows it; the logos are on the linked page.
ATTRIBUTION_NOTICE = (
    "This product uses TMDB and the TMDB APIs but is not endorsed, certified, "
    "or otherwise approved by TMDB."
)
LOGOS_URL = "https://www.themoviedb.org/about/logos-attribution"

# TMDb's search answers with one page of up to 20 results.
MAX_MOVIES = 20


class Health(BaseModel):
    status: str


class Attribution(BaseModel):
    """What a game must show to use this source's data."""

    name: str
    notice: str
    logos_url: str


class About(BaseModel):
    """The source, and how its data may be used."""

    source: str
    ai_allowed: bool
    attribution: Attribution


class Person(BaseModel):
    id: str
    name: str
    image_url: str | None


class Movie(BaseModel):
    id: str
    title: str
    year: str | None
    poster_url: str | None
    backdrop_url: str | None


class Movies(BaseModel):
    movies: list[Movie]


class People(BaseModel):
    people: list[Person]


class Match(BaseModel):
    """The cast members a typed name means: everyone with the matched name, so
    that the game can tell two people of one name apart by ID."""

    name: str
    people: list[Person]


class Matches(BaseModel):
    matches: list[Match]


Difficulty = Literal["easy", "medium", "hard"]


class ActorStep(Person):
    type: Literal["actor"]


class MovieStep(Movie):
    type: Literal["movie"]


class Puzzle(BaseModel):
    """Two people to connect, and one known way to connect them."""

    start: Person
    end: Person
    difficulty: Difficulty
    min_moves: int
    known_solution: list[ActorStep | MovieStep]


def _person(person: TMDbPerson) -> Person:
    return Person(id=str(person.id), name=person.name, image_url=person.profile_url)


def _movie(movie: TMDbMovie) -> Movie:
    return Movie(
        id=str(movie.id),
        title=movie.title,
        year=movie.year,
        poster_url=movie.poster_url,
        backdrop_url=movie.backdrop_url,
    )


def _actor(step: dict) -> Person:
    return Person(id=step["id"], name=step["name"], image_url=step["profile_url"])


def _step(step: dict) -> ActorStep | MovieStep:
    if step["type"] == "actor":
        return ActorStep(type="actor", **_actor(step).model_dump())
    return MovieStep(
        type="movie",
        id=step["id"],
        title=step["title"],
        year=step["year"],
        poster_url=step["poster_url"],
        backdrop_url=step["backdrop_url"],
    )


def _unavailable(error: httpx.HTTPStatusError) -> HTTPException:
    """A refusal from TMDb (429 or 5xx) is the service being unavailable.

    Any other error is not TMDb refusing, so it is raised again.
    """
    status = error.response.status_code
    if status == 429 or status >= 500:
        return HTTPException(503, detail=f"TMDb answered {status}")
    raise error


def create_app(*, client: TMDbClient) -> FastAPI:
    """The service, answering from ``client``, which may be a cached client."""
    app = FastAPI(title="TMDb data source", version="1")

    @app.get("/v1/health")
    def health() -> Health:
        return Health(status="ok")

    @app.get("/v1/about")
    def about() -> About:
        # TMDb's terms forbid using its data "in connection with" an AI-based
        # application (cinema-game ADR 0007).
        return About(
            source=SOURCE,
            ai_allowed=False,
            attribution=Attribution(
                name="TMDB", notice=ATTRIBUTION_NOTICE, logos_url=LOGOS_URL
            ),
        )

    @app.get("/v1/movies")
    async def movies(
        title: str,
        limit: Annotated[int, Query(ge=1, le=MAX_MOVIES)] = MAX_MOVIES,
    ) -> Movies:
        """Candidate films for a typed title, best first."""
        title = title.strip()
        if not title:
            return Movies(movies=[])
        try:
            found = await client.search_movies(title)
        except httpx.HTTPStatusError as error:
            raise _unavailable(error) from error
        return Movies(movies=[_movie(m) for m in found[:limit]])

    @app.get("/v1/people")
    async def people(name: str) -> People:
        """TMDb's best match for a typed name: TMDb's search gives no more."""
        name = name.strip()
        if not name:
            return People(people=[])
        try:
            person = await client.search_person(name)
        except httpx.HTTPStatusError as error:
            raise _unavailable(error) from error
        return People(people=[] if person is None else [_person(person)])

    @app.get("/v1/movies/{movie_id}/cast/match")
    async def match(
        movie_id: Annotated[int, Path()],
        name: Annotated[list[str], Query()],
    ) -> Matches:
        """For each typed name, the cast members it means, if anyone."""
        try:
            cast = await client.get_movie_cast(movie_id)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise HTTPException(404, detail="No such film") from error
            raise _unavailable(error) from error
        names = [member.name for member in cast]
        matches = []
        for typed in name:
            found = find_actor_in_cast(typed, names)
            people = (
                []
                if found is None
                else [_person(m) for m in cast if m.name == found.matched_name]
            )
            matches.append(Match(name=typed, people=people))
        return Matches(matches=matches)

    @app.get("/v1/puzzles")
    async def puzzles(difficulty: Difficulty) -> Puzzle:
        """A puzzle of ``difficulty``, posed by a random walk over TMDb."""
        try:
            walked = await generate_puzzle(client, difficulty)
        except httpx.HTTPStatusError as error:
            raise _unavailable(error) from error
        except RuntimeError as error:
            # The walk gives up after 15 attempts.
            raise HTTPException(
                503, detail=f"Could not make a {difficulty} puzzle"
            ) from error
        return Puzzle(
            start=_actor(walked["start_actor"]),
            end=_actor(walked["end_actor"]),
            difficulty=walked["difficulty"],
            min_moves=walked["min_moves"],
            known_solution=[_step(step) for step in walked["known_solution"]],
        )

    return app
