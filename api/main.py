"""FastAPI application. docker compose runs it with `uvicorn api.main:app`."""

from fastapi import FastAPI

app = FastAPI(title="finWorkHorse API")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness only: the process is up. Database and Redis checks arrive when the API uses them."""
    return {"status": "ok"}
