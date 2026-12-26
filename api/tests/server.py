"""A real uvicorn process, for tests of what it prints."""

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Mapping, Sequence
from urllib.error import HTTPError, URLError


def output_of(app: str, paths: Sequence[str], env: Mapping[str, str] | None = None) -> str:
    """Everything the server prints from its start to its stop, while it answers `paths`.

    A server that refuses to start gets no requests.
    """
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    command = [sys.executable, "-m", "uvicorn", app, "--port", str(port)]
    with subprocess.Popen(
        command,
        env={**os.environ, "AUTH_PROVIDERS": "", **(env or {})},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as server:
        try:
            for path in paths:
                _get(server, f"http://127.0.0.1:{port}{path}")
        finally:
            server.terminate()
        assert server.stdout is not None
        return server.stdout.read()


def _get(server: "subprocess.Popen[str]", url: str) -> None:
    for _ in range(100):
        try:
            urllib.request.urlopen(url, timeout=10).close()
        except HTTPError as error:
            error.close()
        except URLError:  # Not listening yet
            if server.poll() is not None:
                return
            time.sleep(0.1)
            continue
        return
    raise AssertionError("the server didn't start")
