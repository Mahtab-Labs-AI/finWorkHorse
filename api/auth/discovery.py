"""OIDC discovery: where one provider's sign-in page, token endpoint and keys are (ADR-0007)."""

import json
import time
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any
from urllib.parse import urlencode

FETCH_TIMEOUT_SECONDS = 5
FETCH_ERRORS = (OSError, HTTPException, ValueError)  # unreachable, cut off or not JSON
CACHE_SECONDS = 3600


class ProviderUnavailable(Exception):
    """The provider can't be reached, or answers with something we can't use."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None


def fetch_json(url: str, form: dict[str, str] | None = None) -> Any:
    """GET a JSON document, or POST a form for one.

    Refuses redirects: one could lead to plain http or another host.
    """
    data = None if form is None else urlencode(form).encode()
    request = urllib.request.Request(url, data, {"Accept": "application/json"})
    with urllib.request.build_opener(_NoRedirect).open(
        request, timeout=FETCH_TIMEOUT_SECONDS
    ) as response:
        return json.load(response)


@dataclass(frozen=True)
class Endpoints:
    authorization: str
    token: str
    jwks: str


class Discovery:
    """One provider's endpoints, cached. Raises one of FETCH_ERRORS when they can't be read."""

    def __init__(self, issuer: str) -> None:
        self._issuer = issuer
        self._cached: tuple[float, Endpoints] | None = None

    def endpoints(self) -> Endpoints:
        cached = self._cached  # a local copy, because another thread may clear the attribute
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        document = fetch_json(self._issuer.rstrip("/") + "/.well-known/openid-configuration")
        if not isinstance(document, dict) or document.get("issuer") != self._issuer:
            raise ValueError("the discovery document is for another issuer")
        endpoints = Endpoints(
            authorization=_https(document, "authorization_endpoint"),
            token=_https(document, "token_endpoint"),
            jwks=_https(document, "jwks_uri"),
        )
        self._cached = (time.monotonic(), endpoints)
        return endpoints

    def forget(self) -> None:
        """Read the document again next time: an endpoint that just failed may have moved."""
        self._cached = None


def _https(document: dict[str, Any], name: str) -> str:
    url = document.get(name)
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError(f"the discovery document has no https:// {name}")
    return url
