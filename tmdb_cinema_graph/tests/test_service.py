"""The TMDb data-source service's API (cinema-game ADR 0011)."""

from fastapi.testclient import TestClient

from tmdb_cinema_graph.service.app import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_answers_ok():
    response = _client().get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_about_names_the_source():
    about = _client().get("/v1/about").json()

    assert about["source"] == "tmdb"


def test_about_says_the_data_may_not_be_used_with_ai():
    about = _client().get("/v1/about").json()

    assert about["ai_allowed"] is False


def test_about_gives_the_attribution_tmdb_requires():
    attribution = _client().get("/v1/about").json()["attribution"]

    assert attribution == {
        "name": "TMDB",
        "notice": (
            "This product uses TMDB and the TMDB APIs but is not endorsed, "
            "certified, or otherwise approved by TMDB."
        ),
        "logos_url": "https://www.themoviedb.org/about/logos-attribution",
    }


def test_the_api_is_described_by_its_openapi_schema():
    schema = _client().get("/openapi.json").json()

    assert set(schema["paths"]) == {"/v1/health", "/v1/about"}
