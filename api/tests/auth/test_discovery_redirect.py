"""Discovery names the signing keys, so a redirect must not move it to another address."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError

import pytest

from api.auth.discovery import fetch_json


class Redirect(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(302 if self.path == "/start" else 200)
        self.send_header("Location", "/elsewhere")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_: object) -> None:
        pass


def test_redirect_is_refused() -> None:
    with HTTPServer(("127.0.0.1", 0), Redirect) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        assert fetch_json(f"{base}/elsewhere") == {}
        with pytest.raises(HTTPError) as caught:
            fetch_json(f"{base}/start")
        caught.value.close()
        server.shutdown()
