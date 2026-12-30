"""The seven checks on a finished puzzle (GEN-441), on made-up puzzles."""

from datetime import timedelta

import pytest
import sqlalchemy
from sqlalchemy.pool import StaticPool

from tmdb_cinema_graph.cache.cached_client import CachedTMDbClient
from tmdb_cinema_graph.cache.orm_models import Base
from tmdb_cinema_graph.service.puzzle_checks import (
    FilmFacts,
    Flag,
    PersonFacts,
    PuzzleFacts,
    check_puzzle,
    gather_facts,
)
from tmdb_cinema_graph.tmdb.config import TMDbConfig


def _puzzle(difficulty: str = "easy", **overrides) -> dict:
    """Ann -> First Film -> Bo -> Second Film -> Cy."""
    solution = overrides.pop(
        "known_solution",
        [
            {"type": "actor", "name": "Ann", "id": "1"},
            {"type": "movie", "title": "First Film", "id": "10", "year": "2001"},
            {"type": "actor", "name": "Bo", "id": "2"},
            {"type": "movie", "title": "Second Film", "id": "20", "year": "2002"},
            {"type": "actor", "name": "Cy", "id": "3"},
        ],
    )
    return {
        "difficulty": difficulty,
        "min_moves": 2,
        "known_solution": solution,
        **overrides,
    }


def _film(**overrides) -> FilmFacts:
    fields = {
        "original_language": "en",
        "vote_count": 5000,
        "cast_names": ("Ann", "Bo", "Cy"),
        "characters": {"1": "Hero", "2": "Friend", "3": "Villain"},
    }
    return FilmFacts(**{**fields, **overrides})


def _person(**overrides) -> PersonFacts:
    fields = {"popularity": 30.0, "film_languages": frozenset({"en"})}
    return PersonFacts(**{**fields, **overrides})


def _facts(films=None, people=None) -> PuzzleFacts:
    return PuzzleFacts(
        films={"10": _film(), "20": _film(), **(films or {})},
        people={"1": _person(), "2": _person(), "3": _person(), **(people or {})},
    )


def test_a_sound_puzzle_has_no_flags():
    assert check_puzzle(_puzzle(), _facts()) == []


def test_a_film_in_a_language_the_difficulty_does_not_allow():
    facts = _facts(films={"10": _film(original_language="zh")})

    assert check_puzzle(_puzzle(), facts) == [Flag("film_language", 1)]


def test_a_film_with_fewer_votes_than_the_difficultys_floor():
    facts = _facts(films={"20": _film(vote_count=499)})

    assert check_puzzle(_puzzle("easy"), facts) == [Flag("film_votes", 3)]
    assert check_puzzle(_puzzle("medium"), facts) == []


@pytest.mark.parametrize(
    "character",
    ["Self", "Himself", "Herself - Host", "Self (archive footage)", "Themselves"],
)
def test_a_credit_as_oneself(character):
    facts = _facts(films={"10": _film(characters={"1": character, "2": "Friend"})})

    assert check_puzzle(_puzzle(), facts) == [Flag("self_credit", 1)]


def test_a_character_merely_containing_self_is_not_a_self_credit():
    facts = _facts(films={"10": _film(characters={"1": "Selfridge", "2": "Friend"})})

    assert check_puzzle(_puzzle(), facts) == []


def test_a_title_starting_with_a_cast_members_name():
    facts = _facts(films={"20": _film(cast_names=("Bo", "Cy Star"))})
    solution = _puzzle()["known_solution"]
    solution[3] = {**solution[3], "title": "Cy Star: Live at Last"}

    assert check_puzzle(_puzzle(known_solution=solution), facts) == [
        Flag("title_names_cast", 3)
    ]


def test_a_person_below_the_difficultys_popularity_floor():
    facts = _facts(people={"2": _person(popularity=7.9)})

    assert check_puzzle(_puzzle("easy"), facts) == [Flag("person_popularity", 2)]
    assert check_puzzle(_puzzle("medium"), facts) == []


def test_a_person_whose_films_are_all_in_disallowed_languages():
    facts = _facts(people={"3": _person(film_languages=frozenset({"zh", "cn"}))})

    assert check_puzzle(_puzzle(), facts) == [Flag("person_language", 4)]


def test_a_person_with_one_allowed_film_is_not_flagged_for_language():
    facts = _facts(people={"3": _person(film_languages=frozenset({"zh", "en"}))})

    assert check_puzzle(_puzzle(), facts) == []


def test_structural_faults():
    solution = _puzzle()["known_solution"]
    solution[3] = {**solution[1]}  # the same film twice
    solution[4] = {**solution[0]}  # the same person at both ends
    puzzle = _puzzle(known_solution=solution, min_moves=3)

    assert sorted(check_puzzle(puzzle, _facts()), key=lambda f: f.detail) == [
        Flag("structure", None, "min_moves_mismatch"),
        Flag("structure", None, "repeated_film"),
        Flag("structure", None, "repeated_person"),
        Flag("structure", None, "same_ends"),
    ]


def test_a_step_without_facts_is_reported_unchecked_not_passed():
    facts = PuzzleFacts(
        films={"10": _film(), "20": _film(original_language=None, vote_count=None)},
        people={"1": _person(), "3": _person()},
    )

    assert check_puzzle(_puzzle(), facts) == [
        Flag("unchecked", 2),
        Flag("unchecked", 3),
    ]


def test_flags_carry_no_names_or_titles():
    facts = _facts(films={"10": _film(original_language="zh")})

    [flag] = check_puzzle(_puzzle(), facts)
    assert "First Film" not in repr(flag) and "Ann" not in repr(flag)


# -- gathering the facts from the cache ------------------------------------------


class FakeTMDb:
    """A TMDb with two people sharing one film, recording every request."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.film = {"id": 10, "title": "First Film", "popularity": 9.0}
        self.cast = [
            {
                "id": 1,
                "name": "Ann",
                "character": "Herself",
                "order": 0,
                "popularity": 12.0,
            },
            {
                "id": 2,
                "name": "Bo",
                "character": "Friend",
                "order": 1,
                "popularity": 3.0,
            },
        ]
        role = {
            "id": 10,
            "title": "First Film",
            "popularity": 9.0,
            "original_language": "zh",
            "vote_count": 7,
            "vote_average": 6.0,
        }
        self.films_of = {
            1: [{**role, "character": "Herself", "order": 0}],
            2: [{**role, "character": "Friend", "order": 1}],
        }

    async def get(self, path: str, params: dict | None = None) -> dict:
        self.requests.append(path)
        kind, tmdb_id = path.strip("/").split("/")[:2]
        tmdb_id = int(tmdb_id)
        if kind == "person":
            person = next(c for c in self.cast if c["id"] == tmdb_id)
            return {
                **person,
                "movie_credits": {"cast": self.films_of[tmdb_id], "crew": []},
            }
        return {**self.film, "credits": {"cast": self.cast, "crew": []}}


@pytest.fixture
def cached_client():
    engine = sqlalchemy.create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    client = CachedTMDbClient(
        TMDbConfig(api_key="test-key"), engine=engine, max_age=timedelta(days=90)
    )
    fake = FakeTMDb()
    client._get = fake.get
    return client, fake


SHORT = {
    "difficulty": "easy",
    "min_moves": 1,
    "known_solution": [
        {"type": "actor", "name": "Ann", "id": "1"},
        {"type": "movie", "title": "First Film", "id": "10", "year": "2001"},
        {"type": "actor", "name": "Bo", "id": "2"},
    ],
}


async def test_facts_come_from_the_casts_and_filmographies(cached_client):
    client, _ = cached_client

    facts = await gather_facts(client, SHORT)

    assert facts.films["10"] == FilmFacts(
        original_language="zh",
        vote_count=7,
        cast_names=("Ann", "Bo"),
        characters={"1": "Herself", "2": "Friend"},
    )
    assert facts.people["1"] == PersonFacts(
        popularity=12.0, film_languages=frozenset({"zh"})
    )
    assert facts.people["2"].popularity == 3.0


async def test_gathering_makes_no_request_once_the_walk_has_filled_the_cache(
    cached_client,
):
    client, fake = cached_client
    # What the walk fetches: each person's filmography and each film's cast.
    await client.get_person_movies(1)
    await client.get_person_movies(2)
    await client.get_movie_cast(10)
    fake.requests.clear()

    await gather_facts(client, SHORT)

    assert fake.requests == []
