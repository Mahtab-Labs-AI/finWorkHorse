# Development image for the API, used by docker-compose.yml (`make dev`). Build context: repo root.
FROM python:3.12.16-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/

# The venv lives outside /app, so compose's source bind mounts can't hide it.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first, so this layer is cached until uv.lock changes.
COPY pyproject.toml uv.lock .python-version ./
COPY api/pyproject.toml api/
COPY analytics/pyproject.toml analytics/
COPY workers/pyproject.toml workers/
RUN uv sync --frozen --no-dev --no-install-workspace

COPY api api
COPY analytics analytics
COPY workers workers
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
