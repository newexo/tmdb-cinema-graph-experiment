"""The service logs one JSON line per record, which Cloud Run reads by severity."""

import io
import json
import logging

import httpx
import pytest

from tmdb_cinema_graph.service.main import app_from_environment, configure_logging
from tmdb_cinema_graph.tmdb.client import TMDbClient
from tmdb_cinema_graph.tmdb.config import TMDbConfig

pytestmark = pytest.mark.usefixtures("restore_root_logger")


def _lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_a_record_is_one_json_line_with_its_severity():
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)

    logging.getLogger("tmdb_cinema_graph.example").info("Deleted %s rows", 3)

    assert _lines(stream) == [
        {
            "severity": "INFO",
            "message": "Deleted 3 rows",
            "logger": "tmdb_cinema_graph.example",
        }
    ]


def test_an_exception_is_logged_with_its_traceback():
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)

    try:
        raise ValueError("the cause")
    except ValueError:
        logging.getLogger("tmdb_cinema_graph.example").exception("It failed")

    [line] = _lines(stream)
    assert line["severity"] == "ERROR"
    assert line["message"].startswith("It failed\nTraceback")
    assert "ValueError: the cause" in line["message"]


def test_records_below_the_level_are_dropped():
    stream = io.StringIO()
    configure_logging(level="WARNING", stream=stream)

    logging.getLogger("tmdb_cinema_graph.example").info("Not shown")
    logging.getLogger("tmdb_cinema_graph.example").warning("Shown")

    assert [line["message"] for line in _lines(stream)] == ["Shown"]


def test_configuring_again_replaces_the_handler():
    first, second = io.StringIO(), io.StringIO()
    configure_logging(level="INFO", stream=first)
    configure_logging(level="INFO", stream=second)

    logging.getLogger("tmdb_cinema_graph.example").info("Once")

    assert first.getvalue() == ""
    assert len(_lines(second)) == 1


async def test_a_tmdb_request_is_logged_without_the_key(monkeypatch):
    stream = io.StringIO()
    configure_logging(level="INFO", stream=stream)
    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        ),
    )

    await TMDbClient(TMDbConfig(api_key="s3cret-key-value"))._get("/movie/11")

    [line] = _lines(stream)
    assert line["logger"] == "httpx"
    assert "api_key=REDACTED" in line["message"]
    assert "s3cret-key-value" not in stream.getvalue()


def test_the_factory_logs_at_info_by_default(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TMDB_API_KEY", "test-key")
    monkeypatch.setenv("TMDB_CACHE_URL", f"sqlite:///{tmp_path / 'cache.db'}")
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    app_from_environment()

    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert {"severity": "INFO", "logger": "tmdb_cinema_graph.service.settings"} in [
        {"severity": line["severity"], "logger": line["logger"]} for line in lines
    ]
    assert any(line["message"].startswith("Deleted expired") for line in lines)


def test_the_factory_takes_the_level_from_the_environment(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("TMDB_API_KEY", "test-key")
    monkeypatch.setenv("TMDB_CACHE_URL", f"sqlite:///{tmp_path / 'cache.db'}")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")

    app_from_environment()

    assert capsys.readouterr().err == ""
