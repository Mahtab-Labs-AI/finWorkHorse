"""FastAPI application. docker compose runs it with `uvicorn api.main:app`."""

from fastapi import FastAPI

from api.auth.config import lifespan

app = FastAPI(title="finWorkHorse API", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness only: the process is up. Database and Redis checks arrive when the API uses them."""
    return {"status": "ok"}
