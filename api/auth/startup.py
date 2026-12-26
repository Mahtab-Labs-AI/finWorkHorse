"""What the app sets up for sign-in when it starts."""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import unquote

from fastapi import FastAPI

from api.auth.config import load_settings
from api.auth.provider import ProviderClient
from api.auth.session import SessionStore


def hide_sign_in_queries(record: logging.LogRecord) -> bool:
    """Cut the query string, which holds the code and state, from uvicorn's access log."""
    if isinstance(record.args, tuple):
        # Decoded first: uvicorn logs the path as it was sent, and /api/v1/%61uth/ works too.
        record.args = tuple(
            arg.partition("?")[0]
            if isinstance(arg, str) and "/api/v1/auth/" in unquote(arg)
            else arg
            for arg in record.args
        )
    return True


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.getLogger("uvicorn.access").addFilter(hide_sign_in_queries)
    settings = app.state.auth = load_settings(os.environ)
    app.state.providers = {
        provider.name: ProviderClient(
            provider, public_url=settings.public_url, require_mfa=settings.require_mfa
        )
        for provider in settings.providers
    }
    sessions = (
        SessionStore.connect(settings.redis_url, settings.fingerprint())
        if settings.providers
        else None
    )
    app.state.sessions = sessions
    try:
        yield
    finally:
        if sessions:
            sessions.close()
