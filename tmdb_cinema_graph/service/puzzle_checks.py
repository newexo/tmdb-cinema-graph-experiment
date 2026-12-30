"""Checks on a finished puzzle, for counting failed puzzles (GEN-441).

Each check reports the steps it flags by their place in the known solution,
never by name or title, so the flags can be counted, stored and logged without
anyone reading the puzzle. A person then looks at the flagged puzzles.

The seven checks:

1. ``film_language``: a film in a language the difficulty does not allow;
2. ``film_votes``: a film with fewer votes than the difficulty's floor;
3. ``self_credit``: a person on either side of a film credited as themselves
   or in archive footage, as at galas, award shows, specials and talk shows;
4. ``title_names_cast``: a film whose title starts with a cast member's name,
   as stand-up and concert specials do;
5. ``person_popularity``: a person below the difficulty's popularity floor;
6. ``person_language``: a person none of whose films are in an allowed
   language;
7. ``structure``: a repeated film or person, the same person at both ends, or
   ``min_moves`` not matching the films in the solution.

A step whose facts are missing is flagged ``unchecked``, rather than passed.

The facts come from the walk's own requests: films' language and votes from
the filmographies of the people beside them, credits and popularity from the
films' casts. Through the cached client, gathering them asks TMDb nothing more.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ..tmdb.client import TMDbClient
from .puzzles import MIN_ACTOR_POPULARITY, MOVIE_FILTERS

# A credit as oneself, or in footage of oneself: "Self", "Himself - Host",
# "Self (archive footage)", "Themselves".
_SELF = re.compile(
    r"\b(self|himself|herself|themselves|themself)\b|\barchiv(e|al)\b", re.IGNORECASE
)

# Enough for any filmography the cache holds: gathering wants them whole.
_WHOLE_FILMOGRAPHY = 10_000


@dataclass(frozen=True)
class Flag:
    """A check that failed, at a step of the known solution (or the whole
    puzzle, when ``step`` is None)."""

    check: str
    step: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class FilmFacts:
    original_language: str | None
    vote_count: int | None
    cast_names: tuple[str, ...]
    # Each cast member's character, by person ID.
    characters: Mapping[str, str | None]


@dataclass(frozen=True)
class PersonFacts:
    popularity: float | None
    film_languages: frozenset[str]


@dataclass(frozen=True)
class PuzzleFacts:
    """What the checks read, by film and person ID."""

    films: Mapping[str, FilmFacts]
    people: Mapping[str, PersonFacts]


def _check_film(
    step: dict, place: int, solution: list[dict], film: FilmFacts, difficulty: str
) -> list[Flag]:
    movie_filter = MOVIE_FILTERS[difficulty]
    flags = []
    if (
        movie_filter.allowed_languages
        and film.original_language not in movie_filter.allowed_languages
    ):
        flags.append(Flag("film_language", place))
    if film.vote_count < movie_filter.min_vote_count:
        flags.append(Flag("film_votes", place))
    beside = [solution[place - 1]["id"], solution[place + 1]["id"]]
    if any(_SELF.search(film.characters.get(p) or "") for p in beside):
        flags.append(Flag("self_credit", place))
    title = (step.get("title") or "").casefold()
    if any(name and title.startswith(name.casefold()) for name in film.cast_names):
        flags.append(Flag("title_names_cast", place))
    return flags


def _check_person(place: int, person: PersonFacts, difficulty: str) -> list[Flag]:
    allowed = MOVIE_FILTERS[difficulty].allowed_languages
    flags = []
    if person.popularity < MIN_ACTOR_POPULARITY[difficulty]:
        flags.append(Flag("person_popularity", place))
    if allowed and person.film_languages and not person.film_languages & allowed:
        flags.append(Flag("person_language", place))
    return flags


def _check_structure(puzzle: dict) -> list[Flag]:
    solution = puzzle["known_solution"]
    films = [s["id"] for s in solution if s["type"] == "movie"]
    people = [s["id"] for s in solution if s["type"] == "actor"]
    flags = []
    if len(set(films)) < len(films):
        flags.append(Flag("structure", None, "repeated_film"))
    if len(set(people)) < len(people):
        flags.append(Flag("structure", None, "repeated_person"))
    if solution[0]["id"] == solution[-1]["id"]:
        flags.append(Flag("structure", None, "same_ends"))
    if puzzle.get("min_moves") != len(films):
        flags.append(Flag("structure", None, "min_moves_mismatch"))
    return flags


def check_puzzle(puzzle: dict, facts: PuzzleFacts) -> list[Flag]:
    """The puzzle's failed checks, step by step, then its structural faults."""
    difficulty = puzzle["difficulty"]
    solution = puzzle["known_solution"]
    flags: list[Flag] = []
    for place, step in enumerate(solution):
        if step["type"] == "movie":
            film = facts.films.get(step["id"])
            if (
                film is None
                or film.original_language is None
                or film.vote_count is None
            ):
                flags.append(Flag("unchecked", place))
                continue
            flags += _check_film(step, place, solution, film, difficulty)
        else:
            person = facts.people.get(step["id"])
            if person is None or person.popularity is None:
                flags.append(Flag("unchecked", place))
                continue
            flags += _check_person(place, person, difficulty)
    return flags + _check_structure(puzzle)


async def gather_facts(tmdb: TMDbClient, puzzle: dict) -> PuzzleFacts:
    """The facts the checks read, from each film's cast and each person's
    filmography."""
    solution = puzzle["known_solution"]
    filmographies = {
        step["id"]: await tmdb.get_person_movies(
            int(step["id"]), limit=_WHOLE_FILMOGRAPHY
        )
        for step in solution
        if step["type"] == "actor"
    }
    films: dict[str, FilmFacts] = {}
    popularity: dict[str, float] = {}
    for place, step in enumerate(solution):
        if step["type"] != "movie":
            continue
        cast = await tmdb.get_movie_cast(int(step["id"]))
        for member in cast:
            popularity.setdefault(str(member.id), member.popularity)
        role = next(
            (
                m
                for p in (solution[place - 1]["id"], solution[place + 1]["id"])
                for m in filmographies[p]
                if str(m.id) == step["id"]
            ),
            None,
        )
        films[step["id"]] = FilmFacts(
            original_language=role.original_language if role else None,
            vote_count=role.vote_count if role else None,
            cast_names=tuple(m.name for m in cast),
            characters={str(m.id): m.character for m in cast},
        )
    people = {
        person_id: PersonFacts(
            popularity=popularity.get(person_id),
            film_languages=frozenset(
                m.original_language for m in movies if m.original_language
            ),
        )
        for person_id, movies in filmographies.items()
    }
    return PuzzleFacts(films=films, people=people)
