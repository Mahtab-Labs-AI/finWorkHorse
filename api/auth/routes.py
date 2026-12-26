"""The sign-in endpoints. Each names its own check, because some must work while signed out."""

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.auth.discovery import ProviderUnavailable
from api.auth.id_token import TokenRejected, VerifiedIdentity
from api.auth.provider import CodeRejected, ProviderClient, SignInSecrets
from api.auth.session import COOKIE, CurrentSession
from api.db.request import connection_slot
from api.db.session import app_database
from api.schemas.session import ProviderList, SessionInfo

logger = logging.getLogger(__name__)

# Ties a callback to the browser that started the sign-in.
SIGN_IN_COOKIE = "__Host-fwh_sign_in"
SIGN_IN_SECONDS = 600
COOKIE_FLAGS: dict[str, Any] = {"path": "/", "secure": True, "httponly": True, "samesite": "lax"}

# What the sign-in page is told about a refused token. Any other reason is "try_again".
TOKEN_REFUSALS = {"email_unverified": "not_allowed", "mfa_required": "mfa_required"}

# How many of the 40 worker threads that all sync routes share may wait for a provider, in each of
# the two steps. Without a limit, strangers starting sign-ins during its outage would stall everyone
# who is signed in. The steps don't share one, so they can't hold up someone coming back either.
PROVIDER_THREADS = 10
_start_threads = asyncio.Semaphore(PROVIDER_THREADS)
_callback_threads = asyncio.Semaphore(PROVIDER_THREADS)

router = APIRouter(prefix="/api/v1/auth")
database_slot = asynccontextmanager(connection_slot)


class SignInFailed(Exception):
    """Carries the fixed code that the sign-in page shows a message for."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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
    """Send the browser to the provider, which sends it back to the callback."""
    client = _client(request, provider)
    async with _start_threads:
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


@router.get("/{provider}/callback", include_in_schema=False)
async def finish_sign_in(
    provider: str, request: Request, code: str = "", state: str = "", error: str = ""
) -> Response:
    """Check what the provider sent back, and start a session."""
    client = _client(request, provider)
    try:
        async with _callback_threads:
            identity = await run_in_threadpool(
                _identify, request, provider, client, code, state, error
            )
        # Waited for only now, so a slow provider never holds a database connection.
        async with database_slot():
            user_id = await run_in_threadpool(resolve_user, identity)
        cookie = await run_in_threadpool(
            request.app.state.sessions.create,
            user_id,
            provider,
            identity.amr,
            identity.auth_time,
            replaces=request.cookies.get(COOKIE),
        )
    except SignInFailed as failure:
        return _failed(request, provider, failure.code)
    except CodeRejected:
        return _failed(request, provider, "try_again")
    except TokenRejected as refusal:
        return _failed(request, provider, TOKEN_REFUSALS.get(refusal.reason, "try_again"))
    except (ProviderUnavailable, HTTPException):
        return _failed(request, provider, "unavailable")
    except SQLAlchemyError as problem:
        # Only the type: a constraint error quotes the row, with the email in it.
        logger.error("Sign-in resolver: %s", type(problem).__name__)
        return _failed(request, provider, "unavailable")
    # Always the start page. A return address would have to be checked against other sites.
    response = _redirect(f"{request.app.state.auth.public_url}/")
    response.set_cookie(COOKIE, cookie, **COOKIE_FLAGS)
    response.delete_cookie(SIGN_IN_COOKIE, **COOKIE_FLAGS)
    return response


def _identify(
    request: Request, provider: str, client: ProviderClient, code: str, state: str, error: str
) -> VerifiedIdentity:
    """The verified and invited person behind a callback that this browser asked for."""
    cookie = request.cookies.get(SIGN_IN_COOKIE)
    # Taken, not read, so a callback works once. Checked before anything goes to the provider.
    pending = request.app.state.sessions.take(cookie) if cookie else None
    if (
        pending is None
        or pending["provider"] != provider
        or not hmac.compare_digest(pending["state"].encode(), state.encode())
    ):
        raise SignInFailed("try_again")
    if error:
        raise SignInFailed("cancelled" if error == "access_denied" else "unavailable")
    if not code:
        raise SignInFailed("try_again")
    secrets = SignInSecrets(pending["state"], pending["nonce"], pending["verifier"])
    identity = client.identity(code, secrets)
    # Only A-Z: str.lower() also turns the Kelvin sign into k, which is another person's address.
    email = "".join(c.lower() if c.isascii() else c for c in identity.email)
    if email not in request.app.state.auth.allowed_emails:
        raise SignInFailed("not_allowed")
    return identity


def resolve_user(identity: VerifiedIdentity) -> UUID:
    """The user of a verified and invited identity, created at the first sign-in (ADR-0012)."""
    claims = {"iss": identity.issuer, "sub": identity.subject, "email": identity.email}
    with app_database().begin() as conn:
        row = conn.execute(text("SELECT public.auth_resolve_user(:iss, :sub, :email)"), claims)
        return UUID(str(row.scalar_one()))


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
