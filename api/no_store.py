"""Keeps every answer of the API out of browser and proxy caches."""

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import Message, Receive, Scope, Send


class NoStoreApi(FastAPI):
    """Adds `Cache-Control: no-store` to every answer under /api/v1.

    Here and not in a middleware or on a router, because the answer to a crash comes from outside
    both. So no new route can forget it.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        api = scope["type"] == "http" and scope["path"].startswith("/api/v1")
        await super().__call__(scope, receive, send_no_store if api else send)
