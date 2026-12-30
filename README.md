# TMDb Cinema Graph Experiment

A client for [The Movie Database (TMDb)](https://www.themoviedb.org) API, with
a database cache, for building graphs of films and the people who made them.
It is the home of the TMDb client the
[Cinema Game](https://github.com/ChiPowers/cinema_game) uses, which was
previously part of [Art Graph](https://github.com/newexo/artist-graph).

## The client

`tmdb_cinema_graph` provides an async client for the
[TMDb API](https://www.themoviedb.org/documentation/api):

- **`TMDbClient`** -- async HTTP client for searching people, movies, credits
- **`CachedTMDbClient`** -- wraps `TMDbClient` with SQLAlchemy-backed caching
  (person, movie, and credit tables). The caller provides the database engine.
- **`MovieFilter`** -- client-side filtering for movies by language, rating,
  vote count, popularity, and genre

See [docs/tmdb_fields.md](docs/tmdb_fields.md) for field descriptions and
typical value ranges.

TMDb's API takes the key as a URL parameter. The client hides it, as
`api_key=REDACTED`, in httpx's request log and in the message of every
`httpx.HTTPStatusError` it raises, so logging can be turned up safely.

## Cache behaviour

`CachedTMDbClient` answers `get_person_movies` and `get_movie_cast` from its
cache (cinema-game ADR 0012):

- **One request per miss.** A filmography is fetched with its person, and a
  cast with its movie, in a single request (`append_to_response`), and cached
  in full: `limit` applies only to what is returned.
- **What is kept.** A movie keeps its title, release date, poster, popularity,
  original language and votes; a person their name, profile image and
  popularity; a credit its character and billing order. A cached cast comes
  back in billing order.
- **What is never kept.** Adult, softcore, documentary and TV films are not
  cached, and are left out of filmographies. The cast of such a film is
  returned, but not cached.
- **Trusted by default.** Both methods answer from the cache within
  `max_age`. Pass `trust_cache=False` to fetch from TMDb regardless.
- **An old cache is refused.** If the tables were made by an older version,
  the client raises `StaleCacheSchema` and changes nothing. Drop the tables,
  or use a new database.

## Cache expiry

Every cached row records when it was fetched. `CachedTMDbClient` requires a
`max_age`, and treats anything older as absent, fetching it from TMDb again:

```python
from datetime import timedelta

client = CachedTMDbClient(config, engine=engine, max_age=timedelta(days=90))
```

The client never deletes expired data. To delete it, call `purge_expired`
when your service chooses, for example at startup or on a schedule:

```python
from tmdb_cinema_graph.cache.operations import purge_expired

purge_expired(engine, max_age=timedelta(days=90))  # rows deleted, per table
```

It is safe to run while other processes are writing to the cache. The library
sets no limit of its own: the right `max_age` depends on the data source's
terms. TMDb's API terms, for example, forbid caching its data for longer than
six months.

## The data-source service

`tmdb_cinema_graph.service` serves TMDb to the Cinema Game as a data source
over HTTP, so that the game holds no TMDb code, key or cache of its own
(cinema-game ADR 0011). It is installed with the `service` extra; the client
and cache need none of it:

```bash
pip install "tmdb_cinema_graph[service]"
```

`create_app(client=...)` in `tmdb_cinema_graph.service.app` builds the FastAPI
application, answering from a TMDb client, cached or not. Version 1 of its
API:

| Endpoint | Answers |
| --- | --- |
| `GET /v1/health` | `{"status": "ok"}` |
| `GET /v1/about` | the source (`"tmdb"`), whether its data may be used with AI (`false`, under TMDb's terms), and the attribution TMDb requires |
| `GET /v1/movies?title=&limit=` | candidate films for a typed title, best first; at most `limit`, from 1 to 20 |
| `GET /v1/people?name=` | TMDb's best match for a typed name, or nobody |
| `GET /v1/movies/{id}/cast/match?name=...&name=...` | for each typed name, the film's cast members it means: everyone with the matched name, so that two people of one name can be told apart by ID |
| `GET /v1/puzzles?difficulty=` | a puzzle of that difficulty (`easy`, `medium` or `hard`): its two ends, a known solution alternating actors and films, and `min_moves` |

People are `{id, name, image_url}` and films are `{id, title, year,
poster_url}`, with IDs as strings. Typed titles and names are
trimmed. Names are matched against a cast exactly, then fuzzily, with
`rapidfuzz`; never with an AI model. An unknown film is a 404, and a refusal
from TMDb (429 or 5xx) is a 503.

Puzzles are posed by the Cinema Game's random walk over TMDb, moved here
with its popularity thresholds, film filters and difficulty table
(`tmdb_cinema_graph.service.puzzles`). Since the move, it never uses a film
that TMDb flags as adult or softcore. A walk that gives up after its 15
attempts is a 503. Its `min_moves` is the walk's length, which can be longer
than the shortest connection.

Where the walk relaxes its own rules, it records a fallback: a start actor
below the popularity floor, a step taken from a filmography no film of which
passed the filter, or an end actor below the floor. A puzzle carries its walk's
fallbacks under `fallbacks`, which the API does not return, and the service
logs each as a warning naming its kind, hop and difficulty but no person or
film.

`tmdb_cinema_graph.service.puzzle_checks` checks a finished puzzle for failures
the filters miss: films in a language or with fewer votes than the difficulty
allows, credits as oneself (galas, award shows, specials), titles starting with
a cast member's name, people below the popularity floor or with no film in an
allowed language, and structural faults. `gather_facts` reads what the checks
need through the cached client, from the casts and filmographies the walk
fetched, and `check_puzzle` returns the flags by their place in the solution,
never by name. They are for counting failed puzzles in a sample (GEN-441).

FastAPI publishes the API's schema at `/openapi.json`.

## Running the service

The service reads its settings from its environment. It will not start
without the first two:

| Setting | What it is |
| --- | --- |
| `TMDB_API_KEY` | the TMDb API key |
| `TMDB_CACHE_URL` | the cache's database URL: Postgres in a deployment, or a SQLite URL locally. A bare `postgres://` URL is given the psycopg driver. |
| `LOG_LEVEL` | the level of the service's own logs: `INFO` by default, or `DEBUG`, `WARNING`, `ERROR` |

The service writes its own logs, and httpx's line for each TMDb request, to
standard error as one JSON object per line, with `severity`, `message` and
`logger`. Cloud Run reads the severity, so the logs can be filtered by level.
Uvicorn's own lines are left as uvicorn writes them.

At startup it creates the cache's tables, holding a Postgres advisory lock so
that instances starting together cannot race, and deletes rows older than the
cache's 90 days. A cache made by an older version stops it with
`StaleCacheSchema` (see "Cache behaviour").

Locally, after `poetry install --extras service`:

```bash
TMDB_API_KEY=... TMDB_CACHE_URL=sqlite:///tmdb_cache.db \
  uvicorn --factory tmdb_cinema_graph.service.main:app_from_environment
```

The `Dockerfile` builds an image that runs the same command as a non-root
user, listening on `$PORT` (8080 by default, as Cloud Run sets it):

```bash
docker build -t tmdb-cinema-graph-service .
docker run -p 8080:8080 -e TMDB_API_KEY=... -e TMDB_CACHE_URL=... \
  tmdb-cinema-graph-service
```

A deployment gives the service:

- **its own database,** which no other version of the cache shares;
- **the key as a secret,** never in the image or its settings in plain text.
  The client hides it in httpx's request log and in TMDb errors (see "The
  client"), so logging can be turned up safely;
- **no public access.** Only the game calls it, under its own identity.

## Moving from Art Graph

Art Graph shipped this client as `art_graph.cinema_data_providers` up to
v0.5.2, and removed it in v1.0.1. The modules and classes keep their names, so
replace that prefix with `tmdb_cinema_graph`:

```python
# before
from art_graph.cinema_data_providers.tmdb.client import TMDbClient

# after
from tmdb_cinema_graph.tmdb.client import TMDbClient
```

The cache's tables are the same, so an existing cache database keeps working.

## Setup

```bash
conda create -n tmdb-graph python=3.12
conda activate tmdb-graph
pip install poetry==2.5.1
poetry install --extras service
```

Without `--extras service`, the client and cache install alone, and the
service's tests cannot run.

## Development

`make check` runs the formatting check, the linter and the tests, as CI does.
`make format` fixes formatting and import order. The other targets, and the
conventions they enforce, come from [the template](https://github.com/newexo/template)
this project was created from; its README explains them.

## Acknowledgements

This code began as part of [Art Graph](https://github.com/newexo/artist-graph),
and before that the [Cinema Game](https://github.com/ChiPowers/cinema_game),
developed by Chivon Powers and Reuben Brasher. It behaves as it did in Art Graph
v0.5.2; only its import paths changed, and its annotations and import order
were modernized by the linter.

Movie and actor data provided by [TMDb](https://www.themoviedb.org). This
product uses the TMDb API but is not endorsed or certified by TMDb.
