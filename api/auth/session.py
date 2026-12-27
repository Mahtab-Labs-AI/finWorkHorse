"""Sign-in sessions in Redis, and the check that every request passes (ADR-0007 decision 2)."""

import hmac
import json
import logging
import secrets
import socket
import sys
import time
from collections.abc import Callable, Iterator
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
MARK_HEADER = "X-Session-Mark"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
IDLE_SECONDS = 3600
MAX_SECONDS = 12 * 3600
REDIS_TIMEOUT_SECONDS = 2
# Keeps a firewall from dropping an idle connection, which the next request would wait on.
KEEPALIVE = (
    {socket.TCP_KEEPIDLE: 60, socket.TCP_KEEPINTVL: 10, socket.TCP_KEEPCNT: 3}
    if sys.platform == "linux"
    else {}
)


@dataclass(frozen=True)
class Session:
    user_id: UUID
    provider: str
    amr: tuple[str, ...]
    auth_time: int | None
    csrf_token: str = field(repr=False)
    started_at: int
    settings: str  # AuthSettings.fingerprint() at sign-in

    def seconds_left(self) -> int:
        """Until the 12 hours are over. Nothing extends them."""
        return max(0, self.started_at + MAX_SECONDS - int(time.time()))


@contextmanager
def _redis_errors() -> Iterator[None]:
    """Redis down is an outage: neither a crash nor a sign-out."""
    try:
        yield
    except RedisError as error:
        # A fixed hint, never the server's own text, which can quote a command and its values.
        wrong_database = "DB index is out of range" in str(error)
        hint = ": REDIS_URL names a database this server doesn't have" if wrong_database else ""
        logger.error("Session store: %s%s", type(error).__name__, hint)
        raise HTTPException(
            status_code=503, detail="Sign-in is unavailable", headers={"Retry-After": "5"}
        ) from None


def _key(cookie: str, kind: str = "session") -> str:
    # Hashed, so a copy of Redis holds nothing that a browser could send.
    return f"{kind}:{sha256(cookie.encode(errors='surrogatepass')).hexdigest()}"


def session_cookie(request: Request) -> str | None:
    """The one that the sign-in check reads, also when a browser sends several."""
    return request.cookies.get(COOKIE)


def session_mark(request: Request) -> str | None:
    """Names the session in each answer, so a page can refuse one for another session (#277).

    It isn't secret: it opens nothing and can't be turned back into the cookie. Calculated and not
    stored, so it needs no Redis and older sessions have one too.
    """
    cookie = session_cookie(request)
    if not cookie:
        return None
    key = cookie.encode(errors="surrogatepass")
    return hmac.new(key, b"finWorkHorse session mark", sha256).hexdigest()


class SessionStore:
    def __init__(self, redis: Redis, settings: str) -> None:
        self._redis: Any = redis  # redis-py types every answer as possibly awaitable
        self._settings = settings

    @classmethod
    def connect(cls, url: str, settings: str) -> Self:
        """Connects on first use, so the app starts without Redis."""
        timeout = REDIS_TIMEOUT_SECONDS
        # Off by default in redis-py 5: any host's valid certificate would do.
        tls: dict[str, Any] = {"ssl_check_hostname": True} if url.startswith("rediss://") else {}
        return cls(
            Redis.from_url(
                url,
                socket_connect_timeout=timeout,
                socket_timeout=timeout,
                socket_keepalive=True,
                socket_keepalive_options=KEEPALIVE,
                **tls,
            ),
            settings,
        )

    def close(self) -> None:
        self._redis.close()

    def create(
        self,
        user_id: UUID,
        provider: str,
        amr: tuple[str, ...],
        auth_time: int | None,
        *,
        replaces: str | None = None,
    ) -> str:
        """Start a session and end the one it replaces, or do neither. Returns the new cookie."""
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
        with _redis_errors(), self._redis.pipeline(transaction=True) as both:
            stored = json.dumps(asdict(session), default=str)
            both.set(_key(cookie), stored, ex=IDLE_SECONDS)
            if replaces:
                both.delete(_key(replaces))
            both.execute()
        return cookie

    def read(self, cookie: str) -> Session | None:
        """The session, now good for another hour, or None when it has ended."""
        session = self.read_to_end(cookie)
        # Changed settings end it too: this person may no longer be allowed in. Not deleted,
        # because during a deploy it can belong to a newer server. It expires by itself.
        if session is None or session.settings != self._settings:
            return None
        with _redis_errors():
            # Does nothing if a sign-out deleted the key meanwhile, so that is never undone.
            self._redis.expire(_key(cookie), min(IDLE_SECONDS, session.seconds_left()))
        return session

    def read_to_end(self, cookie: str) -> Session | None:
        """Only for a sign-out: also a session that is refused since the settings changed. If they
        change back, it would work again. Doesn't extend it."""
        with _redis_errors():
            stored = self._redis.get(_key(cookie))
        if stored is None:
            return None
        try:
            data = json.loads(stored, parse_float=Decimal)
            session = Session(
                **{**data, "user_id": UUID(data["user_id"]), "amr": tuple(data["amr"])}
            )
            return session if session.seconds_left() else None
        except (AttributeError, KeyError, TypeError, ValueError):
            # Stored by a version of the app with other fields: sign in again, don't crash.
            return None

    def delete(self, cookie: str) -> None:
        with _redis_errors():
            self._redis.delete(_key(cookie))

    def remember(self, name: str, values: dict[str, str], seconds: int) -> str:
        """Keep a started sign-in for its callback. Returns the cookie value to take it with."""
        cookie = secrets.token_urlsafe(32)
        with _redis_errors():
            self._redis.set(_key(f"{cookie} {name}", "sign-in"), json.dumps(values), ex=seconds)
        return cookie

    def take(self, cookie: str, name: str) -> dict[str, str] | None:
        """The started sign-in, only once: reading it deletes it. A wrong name deletes nothing."""
        with _redis_errors():
            stored = self._redis.getdel(_key(f"{cookie} {name}", "sign-in"))
        values: dict[str, str] | None = json.loads(stored, parse_float=Decimal) if stored else None
        return values


def current_session(request: Request) -> Session:
    """The signed-in session. A request that may change data must also carry its CSRF token."""
    return _checked(request, SessionStore.read)


def session_to_end(request: Request) -> Session:
    """Only for a sign-out: the session, or one refused since the settings changed. It needs the
    session's own CSRF token too, so no other website can sign anyone out."""
    return _checked(request, SessionStore.read_to_end)


def _checked(request: Request, read: Callable[[SessionStore, str], Session | None]) -> Session:
    cookie = session_cookie(request)
    # No store means that no provider is configured, so nobody can be signed in.
    store: SessionStore | None = getattr(request.app.state, "sessions", None)
    session = read(store, cookie) if store and cookie else None
    if session is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), session.csrf_token.encode()):
            raise HTTPException(status_code=403, detail="The CSRF token is missing or wrong")
    return session


CurrentSession = Annotated[Session, Depends(current_session)]
SessionToEnd = Annotated[Session, Depends(session_to_end)]
