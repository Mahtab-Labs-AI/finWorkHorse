"""The sign-in endpoints. Each names its own check, because some must work while signed out."""

import asyncio
import logging
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from api.auth.discovery import ProviderUnavailable
from api.auth.provider import ProviderClient, SignInSecrets
from api.auth.session import COOKIE, CurrentSession
from api.schemas.session import ProviderList, SessionInfo

logger = logging.getLogger(__name__)

# Ties a callback to the browser that started the sign-in.
SIGN_IN_COOKIE = "__Host-fwh_sign_in"
SIGN_IN_SECONDS = 600
COOKIE_FLAGS: dict[str, Any] = {"path": "/", "secure": True, "httponly": True, "samesite": "lax"}

# How many of the 40 worker threads that all sync routes share may wait for a provider. Without a
# limit, strangers starting sign-ins during its outage would stall everyone who is signed in.
SIGN_IN_THREADS = 10
_sign_in_threads = asyncio.Semaphore(SIGN_IN_THREADS)

router = APIRouter(prefix="/api/v1/auth")


@router.get("/session")
def session_info(session: CurrentSession, response: Response) -> SessionInfo:
    """Whether and how this browser is signed in. 401 when it isn't."""
    response.headers["Cache-Control"] = "no-store"
    return SessionInfo(
        provider=session.provider,
        amr=list(session.amr),
        mfa_reported="mfa" in session.amr,
        csrf_token=session.csrf_token,
    )


@router.post("/sign-out", status_code=204)
def sign_out(_session: CurrentSession, request: Request, response: Response) -> None:
    """End this browser's session at once. The provider's own session is left alone."""
    request.app.state.sessions.delete(request.cookies[COOKIE])
    response.delete_cookie(COOKIE, **COOKIE_FLAGS)


@router.get("/providers")
def providers(request: Request) -> ProviderList:
    """The configured sign-in providers. Empty when nobody can sign in."""
    return ProviderList(providers=list(getattr(request.app.state, "providers", {})))


@router.get("/{provider}/sign-in", include_in_schema=False)
async def start_sign_in(provider: str, request: Request) -> Response:
    """Send the browser to the provider, which sends it back to the callback (#234)."""
    client = _client(request, provider)
    async with _sign_in_threads:
        return await run_in_threadpool(_start, client, provider, request)


def _start(client: ProviderClient, provider: str, request: Request) -> Response:
    secrets = SignInSecrets.new()
    try:
        response = _redirect(client.authorization_url(secrets))
        pending = request.app.state.sessions.remember(
            {"provider": provider, **asdict(secrets)}, SIGN_IN_SECONDS
        )
    except (ProviderUnavailable, HTTPException):
        return _failed(request, provider, "unavailable")
    response.set_cookie(SIGN_IN_COOKIE, pending, max_age=SIGN_IN_SECONDS, **COOKIE_FLAGS)
    return response


def _client(request: Request, provider: str) -> ProviderClient:
    client: ProviderClient | None = getattr(request.app.state, "providers", {}).get(provider)
    if client is None:
        raise HTTPException(status_code=404, detail="No such sign-in provider")
    return client


def _failed(request: Request, provider: str, code: str) -> Response:
    logger.warning("Sign-in failed: provider=%s reason=%s", provider, code)
    response = _redirect(f"{request.app.state.auth.public_url}/sign-in?error={code}")
    response.delete_cookie(SIGN_IN_COOKIE, **COOKIE_FLAGS)
    return response


def _redirect(url: str) -> Response:
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    return RedirectResponse(url, status_code=303, headers=headers)
