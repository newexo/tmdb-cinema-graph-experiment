"""The TMDb data-source service's API (cinema-game ADR 0011)."""

import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from tmdb_cinema_graph.service.app import create_app
from tmdb_cinema_graph.tmdb_models import CastMember, Movie, Person


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://api.themoviedb.org/3/x")
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


class FakeClient:
    """Answers as the TMDb client would, from tables, recording each query."""

    def __init__(
        self,
        *,
        movies: dict[str, list[Movie]] | None = None,
        people: dict[str, Person] | None = None,
        casts: dict[int, list[CastMember]] | None = None,
        error: int | None = None,
    ) -> None:
        self.movies = movies or {}
        self.people = people or {}
        self.casts = casts or {}
        self.error = error
        self.queries: list[str] = []

    async def search_movies(self, title: str) -> list[Movie]:
        self.queries.append(title)
        if self.error:
            raise _status_error(self.error)
        return self.movies.get(title, [])

    async def search_person(self, name: str) -> Person | None:
        self.queries.append(name)
        if self.error:
            raise _status_error(self.error)
        return self.people.get(name)

    async def get_movie_cast(self, movie_id: int) -> list[CastMember]:
        if self.error:
            raise _status_error(self.error)
        if movie_id not in self.casts:
            raise _status_error(404)
        return self.casts[movie_id]


def _client(fake: FakeClient | None = None) -> TestClient:
    return TestClient(create_app(client=fake or FakeClient()))


def _movie(movie_id: int, title: str, year: int = 2006) -> Movie:
    return Movie(
        id=movie_id,
        title=title,
        release_date=datetime.date(year, 10, 6),
        poster_path=f"/poster{movie_id}.jpg",
        backdrop_path=None,
    )


def _member(person_id: int, name: str) -> CastMember:
    return CastMember(
        id=person_id, name=name, profile_path=f"/p{person_id}.jpg", character="x"
    )


# -- health and about ----------------------------------------------------------


def test_health_answers_ok():
    response = _client().get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_about_names_the_source():
    about = _client().get("/v1/about").json()

    assert about["source"] == "tmdb"


def test_about_says_the_data_may_not_be_used_with_ai():
    about = _client().get("/v1/about").json()

    assert about["ai_allowed"] is False


def test_about_gives_the_attribution_tmdb_requires():
    attribution = _client().get("/v1/about").json()["attribution"]

    assert attribution == {
        "name": "TMDB",
        "notice": (
            "This product uses TMDB and the TMDB APIs but is not endorsed, "
            "certified, or otherwise approved by TMDB."
        ),
        "logos_url": "https://www.themoviedb.org/about/logos-attribution",
    }


def test_the_api_is_described_by_its_openapi_schema():
    schema = _client().get("/openapi.json").json()

    assert set(schema["paths"]) == {
        "/v1/health",
        "/v1/about",
        "/v1/movies",
        "/v1/people",
        "/v1/movies/{movie_id}/cast/match",
        "/v1/puzzles",
    }


def test_a_film_is_described_without_a_backdrop():
    """The game shows a film's poster, never its backdrop (ADR 0012)."""
    schemas = _client().get("/openapi.json").json()["components"]["schemas"]

    assert set(schemas["Movie"]["properties"]) == {"id", "title", "year", "poster_url"}
    assert "backdrop_url" not in schemas["MovieStep"]["properties"]


# -- films by title ------------------------------------------------------------


def test_movies_are_the_candidates_for_a_title_best_first():
    fake = FakeClient(
        movies={"The Departed": [_movie(1422, "The Departed"), _movie(7, "Other")]}
    )

    movies = _client(fake).get("/v1/movies", params={"title": "The Departed"}).json()

    assert movies == {
        "movies": [
            {
                "id": "1422",
                "title": "The Departed",
                "year": "2006",
                "poster_url": "https://image.tmdb.org/t/p/w500/poster1422.jpg",
            },
            {
                "id": "7",
                "title": "Other",
                "year": "2006",
                "poster_url": "https://image.tmdb.org/t/p/w500/poster7.jpg",
            },
        ]
    }


def test_movies_are_limited():
    fake = FakeClient(movies={"Batman": [_movie(i, "Batman") for i in range(1, 6)]})

    movies = (
        _client(fake).get("/v1/movies", params={"title": "Batman", "limit": 2}).json()
    )

    assert [m["id"] for m in movies["movies"]] == ["1", "2"]


def test_a_typed_title_is_trimmed_before_searching():
    fake = FakeClient(movies={"Hot Fuzz": [_movie(4638, "Hot Fuzz")]})

    movies = _client(fake).get("/v1/movies", params={"title": "  Hot Fuzz "}).json()

    assert fake.queries == ["Hot Fuzz"]
    assert [m["id"] for m in movies["movies"]] == ["4638"]


def test_a_blank_title_finds_nothing_without_asking_tmdb():
    fake = FakeClient()

    movies = _client(fake).get("/v1/movies", params={"title": "   "}).json()

    assert movies == {"movies": []}
    assert fake.queries == []


@pytest.mark.parametrize("limit", [0, 21])
def test_a_limit_outside_tmdbs_first_page_is_refused(limit):
    response = _client().get("/v1/movies", params={"title": "x", "limit": limit})

    assert response.status_code == 422


def test_a_tmdb_refusal_is_reported_as_unavailable():
    response = _client(FakeClient(error=429)).get("/v1/movies", params={"title": "x"})

    assert response.status_code == 503


# -- people by name ------------------------------------------------------------


def test_people_are_tmdbs_best_match_for_a_name():
    fake = FakeClient(people={"Matt Damon": Person(id=1892, name="Matt Damon")})

    people = _client(fake).get("/v1/people", params={"name": "Matt Damon "}).json()

    assert people == {
        "people": [{"id": "1892", "name": "Matt Damon", "image_url": None}]
    }
    assert fake.queries == ["Matt Damon"]


def test_nobody_found_is_an_empty_list():
    people = _client().get("/v1/people", params={"name": "Nobody"}).json()

    assert people == {"people": []}


# -- matching typed names against a film's cast --------------------------------

DEPARTED_CAST = [
    _member(6193, "Leonardo DiCaprio"),
    _member(1892, "Matt Damon"),
    _member(514, "Jack Nicholson"),
]


def _match(fake: FakeClient, movie_id: str, *names: str) -> httpx.Response:
    return _client(fake).get(
        f"/v1/movies/{movie_id}/cast/match", params=[("name", n) for n in names]
    )


def test_each_typed_name_is_matched_against_the_cast():
    fake = FakeClient(casts={1422: DEPARTED_CAST})

    matches = _match(fake, "1422", "Leonardo DiCaprio", "Matt Daimon").json()

    assert matches == {
        "matches": [
            {
                "name": "Leonardo DiCaprio",
                "people": [
                    {
                        "id": "6193",
                        "name": "Leonardo DiCaprio",
                        "image_url": "https://image.tmdb.org/t/p/w500/p6193.jpg",
                    }
                ],
            },
            {
                "name": "Matt Daimon",
                "people": [
                    {
                        "id": "1892",
                        "name": "Matt Damon",
                        "image_url": "https://image.tmdb.org/t/p/w500/p1892.jpg",
                    }
                ],
            },
        ]
    }


def test_a_name_that_matches_nobody_has_no_people():
    fake = FakeClient(casts={1422: DEPARTED_CAST})

    matches = _match(fake, "1422", "Tom Hanks").json()

    assert matches == {"matches": [{"name": "Tom Hanks", "people": []}]}


def test_every_cast_member_with_the_matched_name_is_returned():
    # Two people of one name: the game decides which is meant, by ID.
    fake = FakeClient(
        casts={
            9: [
                _member(1, "John Smith"),
                _member(2, "Jane Doe"),
                _member(3, "John Smith"),
            ]
        }
    )

    matches = _match(fake, "9", "John Smith").json()

    assert [p["id"] for p in matches["matches"][0]["people"]] == ["1", "3"]


def test_an_unknown_film_is_not_found():
    response = _match(FakeClient(), "999", "Matt Damon")

    assert response.status_code == 404


def test_a_film_id_that_is_not_tmdbs_is_refused():
    response = _match(FakeClient(), "Q35332", "Matt Damon")

    assert response.status_code == 422


def test_matching_needs_a_name():
    response = _match(FakeClient(casts={1422: DEPARTED_CAST}), "1422")

    assert response.status_code == 422


def test_a_tmdb_refusal_while_matching_is_reported_as_unavailable():
    response = _match(FakeClient(error=503), "1422", "Matt Damon")

    assert response.status_code == 503


# -- puzzles -------------------------------------------------------------------

WALKED = {
    "start_actor": {"name": "Matt Damon", "id": "1892", "profile_url": "/m.jpg"},
    "end_actor": {"name": "Jack Nicholson", "id": "514", "profile_url": None},
    "difficulty": "easy",
    "min_moves": 1,
    "known_solution": [
        {"type": "actor", "name": "Matt Damon", "id": "1892", "profile_url": "/m.jpg"},
        {
            "type": "movie",
            "title": "The Departed",
            "id": "1422",
            "year": "2006",
            "poster_url": "/p.jpg",
        },
        {"type": "actor", "name": "Jack Nicholson", "id": "514", "profile_url": None},
    ],
}


class Walk:
    """Stands in for the walk, recording what it was asked."""

    def __init__(self, answer: dict | BaseException) -> None:
        self.answer = answer
        self.asked: list[tuple[object, str]] = []

    async def __call__(self, client, difficulty: str) -> dict:
        self.asked.append((client, difficulty))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def walk(monkeypatch: pytest.MonkeyPatch):
    def install(answer: dict | BaseException) -> Walk:
        fake = Walk(answer)
        monkeypatch.setattr("tmdb_cinema_graph.service.app.generate_puzzle", fake)
        return fake

    return install


def test_a_puzzle_is_the_walks_in_the_apis_terms(walk):
    fake = FakeClient()
    made = walk(WALKED)

    puzzle = _client(fake).get("/v1/puzzles", params={"difficulty": "easy"}).json()

    assert made.asked == [(fake, "easy")]
    assert puzzle == {
        "start": {"id": "1892", "name": "Matt Damon", "image_url": "/m.jpg"},
        "end": {"id": "514", "name": "Jack Nicholson", "image_url": None},
        "difficulty": "easy",
        "min_moves": 1,
        "known_solution": [
            {
                "type": "actor",
                "id": "1892",
                "name": "Matt Damon",
                "image_url": "/m.jpg",
            },
            {
                "type": "movie",
                "id": "1422",
                "title": "The Departed",
                "year": "2006",
                "poster_url": "/p.jpg",
            },
            {"type": "actor", "id": "514", "name": "Jack Nicholson", "image_url": None},
        ],
    }


def test_an_unknown_difficulty_is_refused(walk):
    made = walk(WALKED)

    response = _client().get("/v1/puzzles", params={"difficulty": "impossible"})

    assert response.status_code == 422
    assert made.asked == []


def test_a_walk_that_gives_up_is_reported_as_unavailable(walk):
    walk(RuntimeError("Failed to generate a valid medium puzzle after 15 attempts."))

    response = _client().get("/v1/puzzles", params={"difficulty": "medium"})

    assert response.status_code == 503
    assert response.json() == {"detail": "Could not make a medium puzzle"}


def test_a_tmdb_refusal_while_walking_is_reported_as_unavailable(walk):
    walk(_status_error(429))

    response = _client().get("/v1/puzzles", params={"difficulty": "hard"})

    assert response.status_code == 503
