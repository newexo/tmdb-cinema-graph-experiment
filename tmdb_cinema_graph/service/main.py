"""The service's entry point, for uvicorn.

    uvicorn --factory tmdb_cinema_graph.service.main:app_from_environment

Nothing is built at import: the factory reads the environment, sets up logging,
and builds the cached client and the app, when uvicorn starts.

- ``LOG_LEVEL``: the level of the service's own logs, ``INFO`` by default.
  Uvicorn's own lines are left as uvicorn writes them.
"""

import json
import logging
import os
import sys
from typing import TextIO

from fastapi import FastAPI

from .app import create_app
from .settings import client_from_environment


class _JsonLines(logging.Formatter):
    """One JSON object per record, whose ``severity`` Cloud Run reads."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message = f"{message}\n{self.formatException(record.exc_info)}"
        return json.dumps(
            {"severity": record.levelname, "message": message, "logger": record.name}
        )


class _ServiceHandler(logging.StreamHandler):
    """Marks the handler this module adds, so it is added only once."""


def configure_logging(*, level: str, stream: TextIO) -> None:
    """Log records at ``level`` and above to ``stream``, as JSON lines."""
    root = logging.getLogger()
    root.handlers[:] = [h for h in root.handlers if not isinstance(h, _ServiceHandler)]
    handler = _ServiceHandler(stream)
    handler.setFormatter(_JsonLines())
    root.addHandler(handler)
    root.setLevel(level)


def app_from_environment() -> FastAPI:
    """The service, answering from the cached client the environment names."""
    configure_logging(level=os.environ.get("LOG_LEVEL", "INFO"), stream=sys.stderr)
    return create_app(client=client_from_environment())
