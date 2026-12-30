"""Create the cache tables, and refuse a cache an older version made.

A cache is dropped only by a person, never by the code using it (cinema-game
ADR 0012). Two versions sharing one database would otherwise drop each other's
tables each time either started.
"""

from sqlalchemy import Engine, inspect

from .orm_models import Base

_CREDIT_KEY = {"person_id", "movie_id"}


class StaleCacheSchema(Exception):
    """The cache's tables were made by an older version of this package."""


def _credit_has_unique_pair(engine: Engine) -> bool:
    inspector = inspect(engine)
    unique = list(inspector.get_unique_constraints("credit"))
    unique += [i for i in inspector.get_indexes("credit") if i.get("unique")]
    return any(set(u["column_names"]) == _CREDIT_KEY for u in unique)


def _tables_with_other_columns(engine: Engine) -> list[str]:
    inspector = inspect(engine)
    return [
        name
        for name, table in Base.metadata.tables.items()
        if inspector.has_table(name)
        and {c["name"] for c in inspector.get_columns(name)}
        != set(table.columns.keys())
    ]


def _stale_tables(engine: Engine) -> list[str]:
    stale = _tables_with_other_columns(engine)
    if (
        inspect(engine).has_table("credit")
        and "credit" not in stale
        and not _credit_has_unique_pair(engine)
    ):
        stale.append("credit")
    return stale


def ensure_schema(engine: Engine) -> None:
    """Create the cache tables, unless an older version made them.

    Tables that already match are left as they are.

    On Postgres the caller should serialise this across instances (for example
    with an advisory lock); concurrent creates are not safe to race.

    Raises:
        StaleCacheSchema: If any table differs from this version's: other
            columns, or credits without their unique (person, movie) pair.
            Nothing is changed. The cache holds nothing that cannot be fetched
            from TMDb again, so a person may drop it, or point the service at
            a new database.
    """
    stale = _stale_tables(engine)
    if stale:
        raise StaleCacheSchema(
            "TMDb cache tables made by an older version: "
            f"{', '.join(sorted(stale))}. Drop them, or use a new database."
        )
    Base.metadata.create_all(bind=engine)
