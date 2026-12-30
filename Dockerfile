# syntax=docker/dockerfile:1
# The TMDb data-source service (cinema-game ADR 0011). See the README's
# "Running the service" for its settings.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1 \
    POETRY_VERSION=2.5.1 \
    PORT=8080

WORKDIR /app

RUN pip install "poetry==${POETRY_VERSION}"

# Dependencies first, so this layer is reused across source-only changes.
COPY pyproject.toml poetry.lock README.md ./
RUN poetry install --only main --extras service --no-root

COPY tmdb_cinema_graph ./tmdb_cinema_graph
RUN poetry install --only main --extras service

RUN useradd --create-home --uid 1000 appuser
USER appuser

# Cloud Run sets PORT; 8080 otherwise.
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://localhost:{os.environ[\"PORT\"]}/v1/health', timeout=3)" || exit 1

# The shell form expands PORT. exec hands uvicorn the process, so it receives
# the container's stop signal.
CMD exec uvicorn --factory tmdb_cinema_graph.service.main:app_from_environment \
    --host 0.0.0.0 --port "$PORT"
