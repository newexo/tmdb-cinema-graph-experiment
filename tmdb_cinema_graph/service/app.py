"""The service's HTTP API, version 1.

This module is the only one that imports FastAPI.
"""

from fastapi import FastAPI
from pydantic import BaseModel

SOURCE = "tmdb"

# TMDb's API Terms of Use (3) require this notice, with one of TMDb's approved
# logos, "prominently in or on Your Application". "product" is one of the
# words the terms offer. The game shows it; the logos are on the linked page.
ATTRIBUTION_NOTICE = (
    "This product uses TMDB and the TMDB APIs but is not endorsed, certified, "
    "or otherwise approved by TMDB."
)
LOGOS_URL = "https://www.themoviedb.org/about/logos-attribution"


class Health(BaseModel):
    status: str


class Attribution(BaseModel):
    """What a game must show to use this source's data."""

    name: str
    notice: str
    logos_url: str


class About(BaseModel):
    """The source, and how its data may be used."""

    source: str
    ai_allowed: bool
    attribution: Attribution


def create_app() -> FastAPI:
    app = FastAPI(title="TMDb data source", version="1")

    @app.get("/v1/health")
    def health() -> Health:
        return Health(status="ok")

    @app.get("/v1/about")
    def about() -> About:
        # TMDb's terms forbid using its data "in connection with" an AI-based
        # application (cinema-game ADR 0007).
        return About(
            source=SOURCE,
            ai_allowed=False,
            attribution=Attribution(
                name="TMDB", notice=ATTRIBUTION_NOTICE, logos_url=LOGOS_URL
            ),
        )

    return app
