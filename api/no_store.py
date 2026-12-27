"""Keeps every answer of the API out of caches, and names the session that it is for."""

from fastapi import FastAPI, Request
from starlette.datastructures import MutableHeaders
from starlette.types import Message, Receive, Scope, Send

from api.auth.session import MARK_HEADER, session_mark


class NoStoreApi(FastAPI):
    """Adds `Cache-Control: no-store` and `X-Session-Mark` to every answer under /api/v1.

    Here and not in a middleware or on a router, because the answer to a crash comes from outside
    both. So no new route can forget them.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                del headers[MARK_HEADER]
                if mark := session_mark(Request(scope)):
                    headers[MARK_HEADER] = mark
            await send(message)

        api = scope["type"] == "http" and scope["path"].startswith("/api/v1")
        await super().__call__(scope, receive, send_marked if api else send)
