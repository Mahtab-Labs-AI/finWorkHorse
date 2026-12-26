"""Every route checks the sign-in, and every route that changes data checks the CSRF token (#212).

It calls each route, so a check that is written but never wired up is caught too.
"""

import re
from collections.abc import Callable

import pytest
from fastapi import Depends, FastAPI, WebSocket
from fastapi.responses import RedirectResponse
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from api.auth.session import COOKIE, SessionStore, current_session
from api.main import app
from api.tests.conftest import USER_ID

# The only routes that answer someone who isn't signed in. Add one here only on purpose.
PUBLIC = {
    *("/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"),
    # Nobody is signed in yet at these. One-time state and a cookie protect the last two (#213).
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
