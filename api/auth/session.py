"""Sign-in sessions in Redis, and the check that every request passes (ADR-0007 decision 2)."""

import hmac
import json
import logging
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from redis import Redis, RedisError

logger = logging.getLogger(__name__)

# __Host- makes browsers refuse the cookie unless it is Secure, for Path=/ and from this exact host.
COOKIE = "__Host-fwh_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
IDLE_SECONDS = 3600
MAX_SECONDS = 12 * 3600
REDIS_TIMEOUT_SECONDS = 2


@dataclass(frozen=True)
class Session:
    user_id: UUID
    provider: str
    amr: tuple[str, ...]
    auth_time: int | None
    csrf_token: str = field(repr=False)
    started_at: int
    settings: str  # AuthSettings.fingerprint() at sign-in


@contextmanager
def _redis_errors() -> Iterator[None]:
    """Redis down is an outage: neither a crash nor a sign-out."""
    try:
        yield
    except RedisError as error:
        logger.error("Session store: %s", type(error).__name__)
        raise HTTPException(
            status_code=503, detail="Sign-in is unavailable", headers={"Retry-After": "5"}
        ) from None


def _key(cookie: str) -> str:
    # Hashed, so a copy of Redis holds nothing that a browser could send.
    return f"session:{sha256(cookie.encode(errors='surrogatepass')).hexdigest()}"


class SessionStore:
    def __init__(self, redis: Redis, settings: str) -> None:
        self._redis: Any = redis  # redis-py types every answer as possibly awaitable
        self._settings = settings

    @classmethod
    def connect(cls, url: str, settings: str) -> Self:
        """Connects on first use, so the app starts without Redis."""
        timeout = REDIS_TIMEOUT_SECONDS
        return cls(
            Redis.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout), settings
        )

    def close(self) -> None:
        self._redis.close()

    def create(
        self, user_id: UUID, provider: str, amr: tuple[str, ...], auth_time: int | None
    ) -> str:
        """Start a session. Returns the cookie value, which is always new."""
        cookie = secrets.token_urlsafe(32)
        session = Session(
            user_id,
            provider,
            amr,
            auth_time,
            csrf_token=secrets.token_urlsafe(32),
            started_at=int(time.time()),
            settings=self._settings,
        )
        with _redis_errors():
            self._redis.set(_key(cookie), json.dumps(asdict(session), default=str), ex=IDLE_SECONDS)
        return cookie

    def read(self, cookie: str) -> Session | None:
        """The session, now good for another hour, or None when it has ended."""
        key = _key(cookie)
        with _redis_errors():
            stored = self._redis.get(key)
            if stored is None:
                return None
            data = json.loads(stored, parse_float=Decimal)
            session = Session(
                **{**data, "user_id": UUID(data["user_id"]), "amr": tuple(data["amr"])}
            )
            left = session.started_at + MAX_SECONDS - int(time.time())
            # Changed settings end it too: this person may no longer be allowed in.
            if left <= 0 or session.settings != self._settings:
                self._redis.delete(key)
                return None
            # Does nothing if a sign-out deleted the key meanwhile, so that is never undone.
            self._redis.expire(key, min(IDLE_SECONDS, left))
        return session

    def delete(self, cookie: str) -> None:
        with _redis_errors():
            self._redis.delete(_key(cookie))


def current_session(request: Request) -> Session:
    """The signed-in session. A request that may change data must also carry its CSRF token."""
    cookie = request.cookies.get(COOKIE)
    # No store means that no provider is configured, so nobody can be signed in.
    store: SessionStore | None = getattr(request.app.state, "sessions", None)
    session = store.read(cookie) if store and cookie else None
    if session is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), session.csrf_token.encode()):
            raise HTTPException(status_code=403, detail="The CSRF token is missing or wrong")
    return session


CurrentSession = Annotated[Session, Depends(current_session)]
