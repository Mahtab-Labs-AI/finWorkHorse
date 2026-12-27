"""Every route checks the sign-in, and every route that changes data checks the CSRF token (#212).

It calls each route, so a check that is written but never wired up is caught too.
"""

import hmac
import re
from collections.abc import Callable, Iterator
from hashlib import sha256
from typing import Any

import pytest
from fastapi import Depends, FastAPI, HTTPException, Response, WebSocket
from fastapi.responses import RedirectResponse
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from api.auth.session import COOKIE, CSRF_HEADER, MARK_HEADER, SessionStore, current_session
from api.main import app
from api.tests.conftest import USER_ID

# The only routes that answer someone who isn't signed in. Add one here only on purpose.
PUBLIC = {
    *("/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"),
    # Nobody is signed in yet at these. One-time state and a cookie protect the last two (#234).
    "/api/v1/auth/providers",
    *("/api/v1/auth/{provider}/sign-in", "/api/v1/auth/{provider}/callback"),
}
SAFE = {"GET", "HEAD", "OPTIONS"}


def unprotected(app: FastAPI, sessions: SessionStore, public: set[str]) -> list[str]:
    app.state.sessions = sessions
    cookies = {COOKIE: sessions.create(USER_ID, "google", (), None)}
    signed_out, signed_in = (
        # A redirect is the route's own answer: following it would report another route's check.
        TestClient(
            app,
            "https://testserver",
            raise_server_exceptions=False,
            follow_redirects=False,
            cookies=sent,
        )
        for sent in ({}, cookies)
    )
    found: list[str] = []
    seen: set[str] = set()
    for route in iter_route_contexts(app.routes):
        path, methods = str(route.path), route.methods
        seen.add(path)
        if not methods:
            found.append(f"{path}: not an ordinary route, so this test can't check it")
            continue
        url = re.sub(r"{[^}]*}", "00000000-0000-4000-8000-000000000000", path)
        for method in sorted(methods):
            answer = signed_out.request(method, url).status_code
            if answer != 401 and path not in public:
                found.append(f"{method} {path}: {answer} without a sign-in")
            if method not in SAFE:
                answer = signed_in.request(method, url).status_code
                if answer != 403:
                    found.append(f"{method} {path}: {answer} without the CSRF token")
    return found + [f"{path}: public, but not a route" for path in sorted(public - seen)]


def test_every_route_of_the_app_is_protected(sessions: SessionStore) -> None:
    assert unprotected(app, sessions, PUBLIC) == []


def test_the_check_reaches_the_real_endpoints() -> None:
    paths = {route.path for route in iter_route_contexts(app.routes)}

    assert {"/api/v1/lots", "/api/v1/auth/session", "/api/v1/auth/sign-out"} <= paths


def test_only_sign_out_accepts_a_session_refused_since_the_settings_changed(
    sessions: SessionStore, redis: Any
) -> None:
    before = SessionStore(redis, "before the settings changed")
    accepted = []
    for method, path, url in requests(app):
        cookie = before.create(USER_ID, "google", (), None)
        found = before.read(cookie)
        assert found
        client = TestClient(app, "https://testserver", cookies={COOKIE: cookie})
        answer = client.request(method, url, headers={CSRF_HEADER: found.csrf_token})
        if path not in PUBLIC and answer.status_code != 401:
            accepted.append(f"{method} {path}: {answer.status_code}")

    assert accepted == ["POST /api/v1/auth/sign-out: 204"]


def requests(app: FastAPI) -> Iterator[tuple[str, str, str]]:
    """Method, path and a URL to call, for every route."""
    for route in iter_route_contexts(app.routes):
        url = re.sub(r"{[^}]*}", "00000000-0000-4000-8000-000000000000", str(route.path))
        for method in sorted(route.methods or ()):
            yield method, str(route.path), url


def mark_of(cookie: str) -> str:
    """Written out here, so that changing it, which ends every open tab, is noticed."""
    return hmac.new(cookie.encode(), b"finWorkHorse session mark", sha256).hexdigest()


def test_no_answer_of_the_api_may_be_stored(sessions: SessionStore) -> None:
    """Portfolio data must not stay in a browser's or a proxy's cache after a sign-out."""
    cookie = {COOKIE: sessions.create(USER_ID, "google", (), None)}
    stored = [
        f"{method} {path}: {answer.status_code}"
        for method, path, url in requests(app)
        if path.startswith("/api/v1")
        for cookies in ({}, cookie)
        for answer in [
            TestClient(app, "https://testserver", cookies=cookies, follow_redirects=False).request(
                method, url
            )
        ]
        if answer.headers.get_list("Cache-Control") != ["no-store"]
    ]
    assert stored == []


@pytest.mark.parametrize(
    ("method", "url", "status"),
    [
        ("GET", "/api/v1/works", 200),
        ("GET", "/api/v1/unknown", 404),
        ("DELETE", "/api/v1/works", 405),
        ("GET", "/api/v1/works/", 307),
        ("GET", "/api/v1/works?number=x", 422),
        ("GET", "/api/v1/sets-its-own", 200),
        ("HEAD", "/api/v1/works", 200),
        ("GET", "/api/v1/busy", 503),
        ("GET", "/api/v1/crash", 500),
        ("GET", "/%61pi/v1/works", 200),
    ],
)
def test_a_new_route_cannot_forget_the_headers(method: str, url: str, status: int) -> None:
    small = type(app)(openapi_url=None)

    @small.api_route("/api/v1/works", methods=["GET", "HEAD"])
    def works(number: int = 1) -> int:
        return number

    @small.get("/api/v1/sets-its-own")
    def sets_its_own(response: Response) -> None:
        response.headers["Cache-Control"] = "max-age=60"
        for _ in range(2):
            response.headers.append(MARK_HEADER, "another")

    @small.get("/api/v1/busy")
    def busy() -> None:
        raise HTTPException(503)

    @small.get("/api/v1/crash")
    def crash() -> None:
        raise RuntimeError

    @small.get("/other")
    def other() -> None:
        return None

    client = TestClient(small, raise_server_exceptions=False, follow_redirects=False)
    for cookie, marks in (({"Cookie": f"{COOKIE}=abc"}, [mark_of("abc")]), ({}, [])):
        answer = client.request(method, url, headers=cookie)
        found = [answer.headers.get_list(name) for name in ("Cache-Control", MARK_HEADER)]
        assert (answer.status_code, found) == (status, [["no-store"], marks])
    assert "Cache-Control" not in client.get("/other").headers


def handler() -> int:
    return 1


def open_get(app: FastAPI) -> None:
    app.add_api_route("/x/{id}", handler, include_in_schema=False)


def open_redirect(app: FastAPI) -> None:
    get_that_is_checked(app)
    app.add_api_route("/r", lambda: RedirectResponse("/x"), response_model=None)


def open_post(app: FastAPI) -> None:
    app.add_api_route("/x", handler, methods=["POST"])


def get_that_is_checked(app: FastAPI) -> None:
    app.add_api_route("/x", handler, dependencies=[Depends(current_session)])


def websocket(app: FastAPI) -> None:
    async def talk(websocket: WebSocket) -> None:
        await websocket.accept()

    app.add_api_websocket_route("/x", talk)


def mounted(app: FastAPI) -> None:
    app.mount("/x", FastAPI())


@pytest.mark.parametrize(
    ("add", "public", "problems"),
    [
        (get_that_is_checked, set(), []),
        (open_get, set(), ["GET /x/{id}: 200 without a sign-in"]),
        (open_get, {"/x/{id}"}, []),
        (open_redirect, set(), ["GET /r: 307 without a sign-in"]),
        (
            open_post,
            set(),
            ["POST /x: 200 without a sign-in", "POST /x: 200 without the CSRF token"],
        ),
        (open_post, {"/x"}, ["POST /x: 200 without the CSRF token"]),
        (websocket, set(), ["/x: not an ordinary route, so this test can't check it"]),
        (mounted, set(), ["/x: not an ordinary route, so this test can't check it"]),
        (get_that_is_checked, {"/gone"}, ["/gone: public, but not a route"]),
    ],
)
def test_the_check_catches_an_unprotected_route(
    sessions: SessionStore, add: Callable[[FastAPI], None], public: set[str], problems: list[str]
) -> None:
    small = FastAPI(openapi_url=None)
    add(small)

    assert unprotected(small, sessions, public) == problems
