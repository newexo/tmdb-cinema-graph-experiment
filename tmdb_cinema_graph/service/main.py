"""The service's entry point, for uvicorn.

    uvicorn --factory tmdb_cinema_graph.service.main:app_from_environment

Nothing is built at import: the factory reads the environment, and builds the
cached client and the app, when uvicorn starts.
"""

from fastapi import FastAPI

from .app import create_app
from .settings import client_from_environment


def app_from_environment() -> FastAPI:
    """The service, answering from the cached client the environment names."""
    return create_app(client=client_from_environment())
