from datetime import date

import sqlalchemy
from sqlalchemy.orm import Session

from tmdb_cinema_graph.cache.operations import (
    get_cached_movie_cast,
    get_cached_person_movies,
    store_movie_cast,
    store_person_movies,
    upsert_credit,
    upsert_movie,
    upsert_person,
)
from tmdb_cinema_graph.cache.orm_models import (
    Base,
    MovieRecord,
    PersonRecord,
)
from tmdb_cinema_graph.tmdb_models import (
    CastMember,
    Genre,
    Movie,
    MovieCreditRole,
    Person,
)


def in_memory_engine():
    engine = sqlalchemy.create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return engine


class TestUpsert:
    def test_upsert_person_insert(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_person(session, 6193, "Leonardo DiCaprio", popularity=80.0)
            session.commit()

        with Session(bind=engine) as session:
            person = session.get(PersonRecord, 6193)
            assert person.name == "Leonardo DiCaprio"
            assert person.popularity == 80.0

    def test_upsert_person_update(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_person(session, 6193, "Leonardo DiCaprio", popularity=80.0)
            session.commit()

        with Session(bind=engine) as session:
            upsert_person(session, 6193, "Leonardo DiCaprio", popularity=85.0)
            session.commit()

        with Session(bind=engine) as session:
            person = session.get(PersonRecord, 6193)
            assert person.popularity == 85.0

    def test_upsert_movie_insert(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_movie(session, 27205, "Inception", release_date=date(2010, 7, 16))
            session.commit()

        with Session(bind=engine) as session:
            movie = session.get(MovieRecord, 27205)
            assert movie.title == "Inception"
            assert movie.release_date == date(2010, 7, 16)

    def test_upsert_movie_update(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_movie(session, 27205, "Inception", popularity=80.0)
            session.commit()

        with Session(bind=engine) as session:
            upsert_movie(session, 27205, "Inception", popularity=90.0)
            session.commit()

        with Session(bind=engine) as session:
            movie = session.get(MovieRecord, 27205)
            assert movie.popularity == 90.0

    def test_upsert_credit_insert(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_person(session, 6193, "Leonardo DiCaprio")
            upsert_movie(session, 27205, "Inception")
            upsert_credit(session, 6193, 27205, character="Cobb", credit_order=0)
            session.commit()

        with Session(bind=engine) as session:
            credits = get_cached_movie_cast(session, 27205)
            assert len(credits) == 1
            assert credits[0].character == "Cobb"

    def test_upsert_credit_update(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            upsert_person(session, 6193, "Leonardo DiCaprio")
            upsert_movie(session, 27205, "Inception")
            upsert_credit(session, 6193, 27205, character="Cobb", credit_order=0)
            session.commit()

        with Session(bind=engine) as session:
            upsert_credit(session, 6193, 27205, character="Dom Cobb", credit_order=0)
            session.commit()

        with Session(bind=engine) as session:
            credits = get_cached_movie_cast(session, 27205)
            assert len(credits) == 1
            assert credits[0].character == "Dom Cobb"


class TestStorePersonMovies:
    def test_stores_person_and_movies(self):
        engine = in_memory_engine()
        person = Person(id=6193, name="Leonardo DiCaprio", popularity=80.0)
        movies = [
            MovieCreditRole(
                id=27205,
                title="Inception",
                release_date=date(2010, 7, 16),
                popularity=90.0,
                character="Cobb",
                order=0,
            ),
            MovieCreditRole(
                id=597,
                title="Titanic",
                release_date=date(1997, 12, 19),
                popularity=85.0,
                character="Jack Dawson",
                order=0,
            ),
        ]

        with Session(bind=engine) as session:
            store_person_movies(session, person, movies)

        with Session(bind=engine) as session:
            cached = get_cached_person_movies(session, 6193)
            assert len(cached) == 2
            titles = {c.movie.title for c in cached}
            assert titles == {"Inception", "Titanic"}

    def test_returns_none_for_uncached_person(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            assert get_cached_person_movies(session, 9999) is None


class TestStoreMovieCast:
    def test_stores_movie_and_cast(self):
        engine = in_memory_engine()
        movie = Movie(id=27205, title="Inception", release_date=date(2010, 7, 16))
        cast = [
            CastMember(id=6193, name="Leonardo DiCaprio", character="Cobb", order=0),
            CastMember(
                id=24045, name="Joseph Gordon-Levitt", character="Arthur", order=1
            ),
        ]

        with Session(bind=engine) as session:
            store_movie_cast(session, movie, cast)

        with Session(bind=engine) as session:
            cached = get_cached_movie_cast(session, 27205)
            assert len(cached) == 2
            names = {c.person.name for c in cached}
            assert names == {"Leonardo DiCaprio", "Joseph Gordon-Levitt"}

    def test_returns_none_for_uncached_movie(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            assert get_cached_movie_cast(session, 9999) is None


class TestOverlappingData:
    def test_shared_movie_across_two_people(self):
        """Two actors in the same movie — the movie record should be shared."""
        engine = in_memory_engine()
        person_a = Person(id=6193, name="Leonardo DiCaprio")
        person_b = Person(id=24045, name="Joseph Gordon-Levitt")
        inception_a = MovieCreditRole(
            id=27205,
            title="Inception",
            character="Cobb",
            order=0,
        )
        inception_b = MovieCreditRole(
            id=27205,
            title="Inception",
            character="Arthur",
            order=1,
        )

        with Session(bind=engine) as session:
            store_person_movies(session, person_a, [inception_a])
            store_person_movies(session, person_b, [inception_b])

        with Session(bind=engine) as session:
            cast = get_cached_movie_cast(session, 27205)
            assert len(cast) == 2

            person_a_movies = get_cached_person_movies(session, 6193)
            assert len(person_a_movies) == 1
            assert person_a_movies[0].character == "Cobb"


# -- what the game uses (cinema-game ADR 0012) --------------------------------


def film(id: int, **fields) -> MovieCreditRole:
    return MovieCreditRole(id=id, title=f"Film {id}", **fields)


class TestStoredFields:
    def test_a_film_keeps_its_language_and_votes(self):
        engine = in_memory_engine()
        person = Person(id=1, name="Someone")
        rated = film(100, original_language="fr", vote_average=7.5, vote_count=1200)

        with Session(bind=engine) as session:
            store_person_movies(session, person, [rated])

        with Session(bind=engine) as session:
            stored = session.get(MovieRecord, 100)
            assert stored.original_language == "fr"
            assert stored.vote_average == 7.5
            assert stored.vote_count == 1200

    def test_a_cast_keeps_its_films_language_and_votes(self):
        engine = in_memory_engine()
        movie = Movie(id=100, title="Film", vote_average=6.0, vote_count=300)

        with Session(bind=engine) as session:
            store_movie_cast(session, movie, [CastMember(id=1, name="Someone")])

        with Session(bind=engine) as session:
            stored = session.get(MovieRecord, 100)
            assert stored.original_language == "en"
            assert (stored.vote_average, stored.vote_count) == (6.0, 300)


class TestUnusedFilmsAreNotStored:
    def test_a_filmography_keeps_only_films_the_game_uses(self):
        engine = in_memory_engine()
        person = Person(id=1, name="Someone")
        films = [
            film(100),
            film(101, adult=True),
            film(102, softcore=True),
            film(103, genre_ids=[18, 99]),  # a documentary
            film(104, genre_ids=[10770]),  # a TV film
        ]

        with Session(bind=engine) as session:
            store_person_movies(session, person, films)

        with Session(bind=engine) as session:
            assert [c.movie_id for c in get_cached_person_movies(session, 1)] == [100]
            assert session.query(MovieRecord).count() == 1

    def test_an_unused_films_cast_is_not_stored(self):
        engine = in_memory_engine()
        adult = Movie(id=100, title="Film", adult=True)

        with Session(bind=engine) as session:
            store_movie_cast(session, adult, [CastMember(id=1, name="Someone")])

        with Session(bind=engine) as session:
            assert get_cached_movie_cast(session, 100) is None
            assert session.query(PersonRecord).count() == 0

    def test_genres_as_film_details_give_them(self):
        """A film fetched directly lists ``genres``, not ``genre_ids``."""
        engine = in_memory_engine()
        documentary = Movie(
            id=100, title="Film", genres=[Genre(id=99, name="Documentary")]
        )

        with Session(bind=engine) as session:
            store_movie_cast(session, documentary, [CastMember(id=1, name="Someone")])

        with Session(bind=engine) as session:
            assert get_cached_movie_cast(session, 100) is None


class TestCastOrder:
    def test_a_cast_comes_back_in_billing_order(self):
        """Even when a cast member's filmography was cached first."""
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            store_person_movies(
                session, Person(id=3, name="Third"), [film(100, order=2)]
            )
        with Session(bind=engine) as session:
            store_movie_cast(
                session,
                Movie(id=100, title="Film 100"),
                [
                    CastMember(id=1, name="First", order=0),
                    CastMember(id=2, name="Second", order=1),
                    CastMember(id=3, name="Third", order=2),
                ],
            )

        with Session(bind=engine) as session:
            names = [c.person.name for c in get_cached_movie_cast(session, 100)]
            assert names == ["First", "Second", "Third"]

    def test_unbilled_cast_members_come_last(self):
        engine = in_memory_engine()
        with Session(bind=engine) as session:
            store_movie_cast(
                session,
                Movie(id=100, title="Film 100"),
                [
                    CastMember(id=1, name="Unbilled", order=None),
                    CastMember(id=2, name="Billed", order=0),
                ],
            )

        with Session(bind=engine) as session:
            names = [c.person.name for c in get_cached_movie_cast(session, 100)]
            assert names == ["Billed", "Unbilled"]
