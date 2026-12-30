"""Client-side filters for TMDb data.

TMDb API endpoints offer almost no server-side filtering (only response
language and pagination). These filters are applied after fetching results
from the API or cache.
"""

from dataclasses import dataclass, field

from .tmdb_models import Movie

# Documentary and TV film. The game does not use them (cinema-game ADR 0012).
UNUSED_GENRE_IDS = frozenset({99, 10770})


def is_adult(movie: Movie) -> bool:
    """Whether TMDb flags ``movie`` as adult or softcore.

    Puzzles never use such a film (cinema-game ADR 0012). Unlike a
    ``MovieFilter``, this is a rule, not a threshold to relax.
    """
    return movie.adult or movie.softcore


def is_unused(movie: Movie) -> bool:
    """Whether the game never uses ``movie``, so it is never cached.

    That is an adult or softcore film, a documentary or a TV film (cinema-game
    ADR 0012). A film's genres come as ``genre_ids`` in a credits list, and as
    ``genres`` when the film itself is fetched; either is read.
    """
    genre_ids = set(movie.genre_ids or []) | {g.id for g in movie.genres or []}
    return is_adult(movie) or bool(genre_ids & UNUSED_GENRE_IDS)


@dataclass
class MovieFilter:
    """Criteria for filtering movies returned by TMDb.

    All thresholds use >= comparison. An empty ``allowed_languages`` set
    disables language filtering (accepts all languages). Genres 99
    (Documentary) and 10770 (TV Movie) are excluded by default.
    """

    allowed_languages: set[str] = field(default_factory=lambda: {"en"})
    min_vote_average: float = 0.0
    min_vote_count: int = 0
    min_popularity: float = 0.0
    excluded_genre_ids: set[int] = field(default_factory=lambda: set(UNUSED_GENRE_IDS))

    def accepts(self, movie: Movie) -> bool:
        """Whether ``movie`` meets every criterion."""
        if (
            self.allowed_languages
            and movie.original_language not in self.allowed_languages
        ):
            return False
        if movie.vote_average < self.min_vote_average:
            return False
        if movie.vote_count < self.min_vote_count:
            return False
        if movie.popularity < self.min_popularity:
            return False
        if self.excluded_genre_ids and movie.genre_ids:
            if self.excluded_genre_ids & set(movie.genre_ids):
                return False
        return True
