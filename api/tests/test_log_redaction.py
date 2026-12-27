"""Secrets and email addresses never reach the log (#239). Every secret here is made up."""

import json
import logging
import re
import threading
import time

import pytest

from api.log_redaction import LONGEST_LINE, RedactingFormatter, Redactor
from api.tests.log_probe import EMAIL, ROW, TOKEN
from api.tests.server import get, output_of, running

SECRET = "made-up.client+secret(1)[a]"
ENV = {
    "AUTH_GOOGLE_CLIENT_SECRET": SECRET,
    "DATABASE_URL": "postgresql+psycopg://fwh_app:made%40up%2Fpassword@db:5432/finworkhorse",
    "REDIS_URL": "redis://:raw/made@up@redis:6379/0",
    # As the settings are read: without the spaces and the newline around a value
    "SECRETS_KEYS": "bmV3LW1hZGUtdXA=, b2xkLW1hZGUtdXA=\n",
    "OTHER_KEY": 'Made/Up+"Key"=',
    "LINES_KEY": "made up\nof lines",
    "QUOTE_SECRET": "it's-made\\up",
    "AT_URL": "postgresql://u:first-pass@h/db?application_name=api@prod",
    "FIELD_URL": "postgresql://h/db?user=u&password=Other-pass",
    "LONG_KEY": "made-up-" * 300,
    "NOT_UTF8_KEY": "made\udcffup-key",  # How Python shows a byte that isn't UTF-8
}
hide = Redactor(ENV)


def test_a_real_server_prints_no_planted_secret() -> None:
    env = ENV | {"DECODED_PASSWORD": "made@up/password"}
    callback = "/api/v1/{}/google/callback?{}=code-1&{}=state-1"
    paths = [
        "/health?kept=yes",
        callback.format("auth", "code", "state"),
        callback.format("%61uth", "c%6Fde", "state"),
        "/other/callback?code=code-1&st%61te=state-1&page=2",
        "/leak",
    ]
    log = output_of("api.tests.log_probe:app", paths, env)

    planted = [EMAIL, TOKEN, ROW, "made@up", "code-1", "state-1", "made-up"]
    assert [secret for secret in planted if secret in log] == []
    # What is around them stays, once, and uvicorn's own lines look as they always do.
    access = r'^INFO:     127\.0\.0\.1:\d+ - "GET {} HTTP/1\.1" {}$'
    for line in (
        access.format(r"/health\?kept=yes", "200 OK"),
        access.format(
            r"/other/callback\?code=\[redacted\]&st%61te=\[redacted\]&page=2", "404 Not Found"
        ),
        "^INFO:     Application startup complete.$",
        "^harmless: 3 rows, reason=invalid_grant$",
        r"^sent \[redacted\] for \[redacted\]$",
        r"^the password is \[redacted\]$",
        r"^WARNING: api\.tests\.log_probe: line \d+ of log_probe\.py can't be shown: TypeError$",
        "^ERROR:    Exception in ASGI application$",
        r"^sqlalchemy\.exc\.IntegrityError: .*duplicate key$",
        r"^RuntimeError: no import for \[redacted\]$",
    ):
        assert len(re.findall(line, log, re.MULTILINE)) == 1, line
    assert "Logging error" not in log


def test_redaction_starts_before_the_settings_are_read() -> None:
    log = output_of("api.tests.log_probe:app", ["/health"], {"REFUSE_TO_START": "yes"})
    assert "RuntimeError: bad settings for [redacted]" in log
    assert "Application startup failed" in log
    assert EMAIL not in log


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (f"client {SECRET}!", "client [redacted]!"),
        (f"repr {SECRET + chr(10)!r}", r"repr '[redacted]\n'"),
        # Split by a formatter that wraps and indents
        (f"split {SECRET[:9]}\n    {SECRET[9:]} end", "split [redacted] end"),
        ("made%40up%2Fpassword or made@up/password", "[redacted] or [redacted]"),
        ("raw/made@up", "[redacted]"),
        ("bmV3LW1hZGUtdXA= b2xkLW1hZGUtdXA=", "[redacted] [redacted]"),
        ("Made/Up%2B%22Key%22%3D Made%2FUp%2B%22Key%22%3D", "[redacted] [redacted]"),
        (r"Made/Up+\"Key\"=", "[redacted]"),  # In JSON
        ("redis://user:pw@host:6379/0", "redis://user:[redacted]@host:6379/0"),
        ("postgresql://u:a@b@host/db", "postgresql://u:[redacted]@host/db"),
        ("Authorization: Bearer made-up-access-token", "Authorization: Bearer [redacted]"),
        ("authorization: Basic dXNlcjpwYXNz", "authorization: Basic [redacted]"),
        ("a=basic%20dXNlcjpwYXNz", "a=basic%20[redacted]"),
        (f"token={TOKEN}, next", "token=[redacted] next"),
        (f"next=%2Fcb%3Fid_token%3D{TOKEN}", "next=%2Fcb%3Fid_token%3D[redacted]"),
        (rf"'first\n{TOKEN}'", r"'first\n[redacted]'"),
        ("a=Bearer%20made-up-access-token", "a=Bearer%20[redacted]"),
        ("key " + "sk-" + "x" * 24, "key [redacted]"),
        ("key " + "AIza" + "x" * 24, "key [redacted]"),
        ("Cookie: __Host-fwh_session=abc; a=b", "Cookie: __Host-fwh_session=[redacted]; a=b"),
        ("{'__Host-fwh_sign_in': 'abc'}", "{'__Host-fwh_sign_in': '[redacted]'}"),
        ("X-CSRF-Token: abc", "X-CSRF-Token: [redacted]"),
        ("(b'x-csrf-token', b'abc')", "(b'x-csrf-token', b'[redacted]')"),
        ("/a?key=abc&Access_Token=d#e", "/a?key=[redacted]&Access_Token=[redacted]#e"),
        ("a=1&code=x", "a=1&code=[redacted]"),
        ("code=x&state=y", "code=[redacted]&state=[redacted]"),
        ("body 'code=it's&a=1'", "body 'code=[redacted]&a=1'"),
        ("a='/b?code=x'", "a='/b?code=[redacted]"),
        (f"a='{EMAIL}' b=({TOKEN})", "a='[redacted]' b=([redacted])"),
        ("body='code=x&state=y'", "body='code=[redacted]&state=[redacted]"),
        ("code='a=x&b=1", "code='[redacted]"),
        ("password='p&ss' a=1&b=2", "password='[redacted]' a=1&b=2"),
        ("/cb#access_token=x&a=1", "/cb#access_token=[redacted]&a=1"),
        ("client_secret=abc&page=2", "client_secret=[redacted]&page=2"),
        ("{'csrf_token': 'it\\'s', 'a': 'b'}", "{'csrf_token': '[redacted]', 'a': 'b'}"),
        ('{"access_token": "abc"}', '{"access_token": "[redacted]"}'),
        ("Pending(verifier='abc', page=2)", "Pending(verifier='[redacted]', page=2)"),
        ('{"code": "abc", "state": "x"}', '{"code": "[redacted]", "state": "[redacted]"}'),
        (
            "Callback(code='abc', private_key='x')",
            "Callback(code='[redacted]', private_key='[redacted]')",
        ),
        ("""{"password": "it's-x", "a": "b"}""", """{"password": "[redacted]", "a": "b"}"""),
        ("/a?next=/cb?code=x&state=y", "/a?next=/cb?code=[redacted]&state=[redacted]"),
        ("body=code=x&state=y", "body=code=[redacted]&state=[redacted]"),
        ("/a?b=/c?c%6Fde=x&a=1", "/a?b=/c?c%6Fde=[redacted]&a=1"),
        ("/a?b%20=/c?c%6Fde=x&z=1", "/a?b%20=/c?c%6Fde=[redacted]&z=1"),
        (
            "oauth_state='abc' {'login_nonce': 'abc'}",
            "oauth_state='[redacted]' {'login_nonce': '[redacted]'}",
        ),
        ("key='abc\nValueError: reason", "key='[redacted]\nValueError: reason"),
        ("key='abc\ndef' and more", "key='[redacted]' and more"),
        ("password=hunter2)}'", "password=[redacted]"),
        ("c%6Fde=x&a=1", "c%6Fde=[redacted]&a=1"),
        ("a=1&password='p&ss'&b=2", "a=1&password='[redacted]'&b=2"),
        ("client_secret=abc", "client_secret=[redacted]"),
        ("/cb#access_token=x", "/cb#access_token=[redacted]"),
        (
            "/a?b=%3Fcode%3Dx%26state%3dy%26c%3D1",
            "/a?b=%3Fcode%3D[redacted]%26state%3d[redacted]%26c%3D1",
        ),
        ("made-up.client%2bsecret%281%29%5ba%5d", "[redacted]"),
        ("key:\nmade up\nof lines\nend", "key:\n[redacted]\nend"),
        ("made\n  | up of\n    lines", "[redacted]"),
        (r"Error('a\nDETAIL:  x HTTP/1.1 y')", r"Error('a\nDETAIL: [redacted]"),
        ("to patrick.o'brien@example.test", "to [redacted]"),
        ("tried first-pass and Other-pass", "tried [redacted] and [redacted]"),
        (r"""'"x" it\'s-made\\up'""", r"""'"x" [redacted]'"""),
        (repr(json.dumps("it's-made\\up")), """'"[redacted]"'"""),
        (f"to <{EMAIL}>", "to <[redacted]>"),
        ("/a?hint=person%40example.test&b=1", "/a?hint=[redacted]&b=1"),
        ("bad\nDETAIL:  x\ny\n[SQL: SELECT 1]", "bad\nDETAIL: [redacted]\n[SQL: SELECT 1]"),
        ("bad\nCONTEXT:  JSON data: x", "bad\nCONTEXT: [redacted]"),
        (
            "bad\nDETAIL:  x\n  +--- 2 ---\n  | next",
            "bad\nDETAIL: [redacted]\n  +--- 2 ---\n  | next",
        ),
        (r"Error('bad\nDETAIL:  x')" + "\nnext", r"Error('bad\nDETAIL: [redacted]" + "\nnext"),
        # A visitor can't hide how their request ended
        (
            r'"GET /a?b=\nDETAIL: HTTP/1.1" 200 OK',
            r'"GET /a?b=\nDETAIL: [redacted] HTTP/1.1" 200 OK',
        ),
    ],
)
def test_secrets_are_hidden(text: str, shown: str) -> None:
    assert hide(text) == shown


@pytest.mark.parametrize(
    "text",
    [
        "Code refused: provider=google reason=invalid_grant",
        'password authentication failed for user "fwh_app"',
        "The CSRF token is missing or wrong",
        "Bearer authentication is off",
        "Basic Authentication is off, basic settings only",
        "status code=404, state=closed",
        "https://example.test:8443/a?page=2&codes=3",
        "token = answer.get('id_token')",
        "    @router.get('/session')",
        "asked for more DETAIL: none",
    ],
)
def test_harmless_lines_stay_as_they_are(text: str) -> None:
    assert hide(text) == text


@pytest.mark.parametrize("password", ["postgres", "finworkhorse", "short-1", "x/Y1", ""])
def test_a_common_or_short_password_does_not_hide_ordinary_words(password: str) -> None:
    url = f"postgresql://finworkhorse:{password}@db/finworkhorse"
    hide = Redactor({"POSTGRES_PASSWORD": password, "DATABASE_URL": url})
    line = "short-1: finworkhorse connects to postgres"
    assert hide(line) == line
    if password:  # Still hidden where a password is expected
        assert hide(url) == "postgresql://finworkhorse:[redacted]@db/finworkhorse"


@pytest.mark.parametrize("start", ["", "/health?="])
@pytest.mark.parametrize(
    "part",
    [
        *("a", "a@", "eyJ", "eyJ.", "sk-", "://a:", "?a", "&code=", "Bearer ", "%", "\n", " |"),
        *("DETAIL:", "\nDETAIL:", "\\nDETAIL:", "__Host-fwh_", SECRET[:9], SECRET[:9] + "\n"),
        *(
            "'a=",
            "(a=",
            "'a='",
            "(a='",
            "token='",
            "code=",
            "state%3D",
            "o'",
            "?%",
            "basic a",
            "s\n    ",
            "s",
        ),
    ],
)
def test_a_long_line_is_quick(start: str, part: str) -> None:
    # A visitor chooses the address in uvicorn's access line, which is written on the event loop.
    # Not through __call__, whose limit would hide a slow pattern.
    line = (start + part * 65_000)[:65_000]
    slow = Redactor(ENV | {"REPEATED_KEY": "s" * 64 + "!"})
    before = time.perf_counter()
    slow.redact(line)
    assert time.perf_counter() - before < 2  # A quadratic pattern takes over 20


def test_a_crafted_address_holds_nobody_up() -> None:
    with running("api.main:app") as (server, address):
        get(server, f"{address}/health")
        crafted = address + ("/health?=" + "'a=" * 20_000)
        visitor = threading.Thread(target=get, args=(server, crafted))
        visitor.start()
        waits = []
        while visitor.is_alive():
            before = time.perf_counter()
            get(server, f"{address}/health")
            waits.append(time.perf_counter() - before)
    assert max(waits) < 0.5


LONG = LONGEST_LINE + 5000


@pytest.mark.parametrize(
    ("text", "end"),
    [
        ("x" * LONG, " [6000 characters cut]"),
        # How the request ended stays
        (f'"GET /{"x" * (LONG - 20)} HTTP/1.1" 200 OK', ' HTTP/1.1" 200 OK'),
        ("x" * LONG + "\nValueError: the reason", "\nValueError: the reason"),
        (
            "y" * (LONGEST_LINE - 1010) + ' {"token": "abc"} ' + "z " * 4000 + '\nError: "why"',
            '\nError: "why"',
        ),
    ],
)
def test_a_long_line_is_cut(text: str, end: str) -> None:
    shown = hide(text)
    assert len(shown) < LONGEST_LINE
    assert shown.endswith(end)
    assert re.search(r" \[\d+ characters cut\]", shown)


@pytest.mark.parametrize("field", ["?code=", "?token='", "?a=\\nDETAIL:"])
def test_a_visitor_cannot_hide_who_they_are(field: str) -> None:
    line = f'INFO: 1.2.3.4:55 - "GET /admin{field}{"x" * 20_000} HTTP/1.1" 200 OK'
    shown = hide(line)
    assert shown.startswith(f'INFO: 1.2.3.4:55 - "GET /admin{field}')
    assert re.search(r'\[redacted\] \[\d+ characters cut\] HTTP/1.1" 200 OK$', shown)


@pytest.mark.parametrize("secret", [SECRET, TOKEN, EMAIL, "code-1"])
@pytest.mark.parametrize("before_limit", [1, 5, 15, 40, 500, 990])
def test_a_cut_never_shows_half_a_secret(secret: str, before_limit: int) -> None:
    named = f"?code={secret}" if secret == "code-1" else f" {secret}"
    line = "x " * LONGEST_LINE
    line = line[: LONGEST_LINE - before_limit] + named + line
    shown = hide(line)
    assert "characters cut]" in shown
    assert secret[:5] not in shown


@pytest.mark.parametrize("long", [ENV["LONG_KEY"], "a=1 code=" + "made-up-" * 300 + "&b=2"])
def test_a_cut_never_shows_the_start_of_a_long_secret(long: str) -> None:
    assert "made-up-" not in hide("x" * (LONGEST_LINE - 2000) + " " + long + " x" * 2000)


def test_a_failure_hides_the_line_and_nothing_crashes() -> None:
    def broken(_text: str) -> str:
        raise RuntimeError(EMAIL)

    record = logging.LogRecord("api.x", logging.ERROR, "/a/x.py", 7, "to %s", (EMAIL,), None)
    shown = RedactingFormatter(logging.Formatter(), broken).format(record)
    assert shown == "ERROR: api.x: line 7 of x.py can't be shown: RuntimeError"
