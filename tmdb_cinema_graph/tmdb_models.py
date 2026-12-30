"""Pydantic models of TMDb API responses."""

from datetime import date

from pydantic import BaseModel, Field, field_validator, model_validator

from .tmdb.config import DEFAULT_TMDB_BACKDROP_BASE, DEFAULT_TMDB_IMAGE_BASE


class BelongsToCollection(BaseModel):
    """The collection, such as a film series, that a movie belongs to."""

    id: int
    name: str
    poster_path: str | None
    backdrop_path: str | None


class Genre(BaseModel):
    """A TMDb genre."""

    id: int
    name: str


class ProductionCompany(BaseModel):
    """A company that produced a movie."""

    id: int
    logo_path: str | None
    name: str
    origin_country: str


class ProductionCountry(BaseModel):
    """A country in which a movie was produced."""

    iso_3166_1: str
    name: str


class SpokenLanguage(BaseModel):
    """A language spoken in a movie."""

    english_name: str
    iso_639_1: str
    name: str


class Movie(BaseModel):
    """A movie, as TMDb returns it in search results or in full from /movie/{id}.

    Fields only the full record has are optional. An empty ``release_date``
    becomes None, and a missing ``title`` falls back to ``name``.
    """

    adult: bool = False
    backdrop_path: str | None = None
    softcore: bool = False
    genre_ids: list[int] | None = Field(default_factory=list)
    id: int
    original_language: str = "en"
    original_title: str = ""
    overview: str = ""
    popularity: float = 0.0
    poster_path: str | None = None
    release_date: date | None = None
    title: str = ""
    name: str | None = None
    video: bool = False
    vote_average: float = 0.0
    vote_count: int = 0
    belongs_to_collection: BelongsToCollection | None = None
    budget: int | None = None
    genres: list[Genre] | None = Field(default_factory=list)
    homepage: str | None = None
    imdb_id: str | None = None
    production_companies: list[ProductionCompany] | None = Field(default_factory=list)
    production_countries: list[ProductionCountry] | None = Field(default_factory=list)
    revenue: int | None = None
    runtime: int | None = None
    spoken_languages: list[SpokenLanguage] | None = Field(default_factory=list)
    status: str | None = None
    tagline: str | None = None
    media_type: str | None = None

    @field_validator("release_date", mode="before")
    def check_release_date(cls, v):
        """Treat TMDb's empty release date as unknown."""
        if v == "":
            return None
        return v

    @model_validator(mode="after")
    def _default_title_and_original_title(self):
        if not self.title and self.name:
            self.title = self.name
        if not self.original_title:
            self.original_title = self.title
        return self

    @property
    def year(self) -> str | None:
        """The release year, or None if the release date is unknown."""
        return str(self.release_date.year) if self.release_date else None

    @property
    def poster_url(self) -> str | None:
        """The poster's URL at the default image size, or None."""
        return (
            f"{DEFAULT_TMDB_IMAGE_BASE}{self.poster_path}" if self.poster_path else None
        )

    @property
    def backdrop_url(self) -> str | None:
        """The backdrop's URL at the default backdrop size, or None."""
        return (
            f"{DEFAULT_TMDB_BACKDROP_BASE}{self.backdrop_path}"
            if self.backdrop_path
            else None
        )


class Person(BaseModel):
    """A person, as TMDb returns them in search results or from /person/{id}."""

    adult: bool = False
    gender: int = 0
    id: int
    # TMDb sometimes sends null, which is kept as given (GEN-443). "Acting"
    # is the default only when the field is absent.
    known_for_department: str | None = "Acting"
    name: str
    original_name: str = ""
    popularity: float = 0.0
    profile_path: str | None = None
    known_for: list[Movie] = Field(default_factory=list)

    @model_validator(mode="after")
    def _default_original_name(self):
        if not self.original_name:
            self.original_name = self.name
        return self

    @property
    def profile_url(self) -> str | None:
        """The profile picture's URL at the default image size, or None."""
        return (
            f"{DEFAULT_TMDB_IMAGE_BASE}{self.profile_path}"
            if self.profile_path
            else None
        )


class MovieSearchResults(BaseModel):
    """Response shape for /search/movie."""

    page: int
    results: list[Movie]
    total_pages: int
    total_results: int


class PersonSearchResults(BaseModel):
    """Response shape for /search/person."""

    page: int
    results: list[Person]
    total_pages: int
    total_results: int


class CastMember(Person):
    """A Person appearing in a movie's cast.

    Matches one entry in /movie/{id}/credits.cast.
    """

    cast_id: int | None = None
    character: str | None = None
    credit_id: str | None = None
    order: int | None = None


class CrewMember(Person):
    """A Person serving on a movie's crew (writer, director, producer, etc.).

    Matches one entry in /movie/{id}/credits.crew.
    """

    credit_id: str | None = None
    department: str | None = None
    job: str | None = None


class MovieCreditRole(Movie):
    """A Movie in which a person acted.

    Matches one entry in /person/{id}/movie_credits.cast.
    """

    character: str | None = None
    credit_id: str | None = None
    order: int | None = None


class MovieCrewRole(Movie):
    """A Movie in which a person served on the crew.

    Matches one entry in /person/{id}/movie_credits.crew.
    """

    credit_id: str | None = None
    department: str | None = None
    job: str | None = None


class MovieCredits(BaseModel):
    """Response shape for /movie/{id}/credits."""

    id: int
    cast: list[CastMember] = Field(default_factory=list)
    crew: list[CrewMember] = Field(default_factory=list)


class PersonMovieCredits(BaseModel):
    """Response shape for /person/{id}/movie_credits."""

    id: int
    cast: list[MovieCreditRole] = Field(default_factory=list)
    crew: list[MovieCrewRole] = Field(default_factory=list)
