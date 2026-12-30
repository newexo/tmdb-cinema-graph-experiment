"""The service's TMDb client, built from the environment.

- ``TMDB_API_KEY``: the TMDb API key. Required.
- ``TMDB_CACHE_URL``: the cache's database URL, Postgres in a deployment or a
  SQLite URL locally. Required: the cache is the service's own (cinema-game
  ADR 0011 and 0012).
"""

import logging
import os
from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from ..cache.cached_client import CachedTMDbClient
from ..cache.operations import purge_expired
from ..tmdb.config import TMDbConfig

logger = logging.getLogger(__name__)

# How long cached TMDb data stays usable, comfortably inside the six months
# TMDb's API terms allow (cinema-game ADR 0006). Older data is fetched again,
# and deleted at startup.
TMDB_CACHE_MAX_AGE = timedelta(days=90)

# Identifies the advisory lock that serialises creating the cache's tables
# (Postgres only).
_CACHE_INIT_LOCK_KEY = 0x746D6462  # "tmdb"


def cache_url(url: str) -> str:
    """``url``, with a bare Postgres URL pinned to the psycopg driver.

    Hosts hand out ``postgres://`` and ``postgresql://`` URLs. SQLAlchemy
    rejects the first, and would load psycopg2 for the second.
    """
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def _required(environ: Mapping[str, str], name: str, what: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} must be set: {what}.")
    return value


def _build(config: TMDbConfig, engine: Engine) -> CachedTMDbClient:
    """The cached client, built while no other instance is creating tables.

    The client's constructor creates the cache's tables, which is not safe to
    race on Postgres: instances starting together during a rollout would fail
    on duplicate tables. A transaction-scoped advisory lock keeps them out
    until the tables are committed.
    """
    if engine.dialect.name != "postgresql":
        return CachedTMDbClient(config, engine=engine, max_age=TMDB_CACHE_MAX_AGE)
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CACHE_INIT_LOCK_KEY}
        )
        return CachedTMDbClient(config, engine=engine, max_age=TMDB_CACHE_MAX_AGE)


def client_from_environment(
    *, environ: Mapping[str, str] = os.environ
) -> CachedTMDbClient:
    """The cached TMDb client the service answers from.

    Expired rows are deleted once the client is built. A failed purge is
    logged and does not stop the service: reads already ignore expired rows.

    Raises:
        RuntimeError: If a required setting is missing.
        StaleCacheSchema: If an older version made the cache's tables.
    """
    config = TMDbConfig(api_key=_required(environ, "TMDB_API_KEY", "the TMDb API key"))
    url = _required(environ, "TMDB_CACHE_URL", "the TMDb cache's database URL")
    engine = create_engine(cache_url(url), pool_pre_ping=True)
    client = _build(config, engine)
    try:
        deleted = purge_expired(engine, TMDB_CACHE_MAX_AGE)
    except SQLAlchemyError:
        logger.exception("Could not purge expired TMDb cache rows")
    else:
        logger.info("Deleted expired TMDb cache rows: %s", deleted)
    return client
