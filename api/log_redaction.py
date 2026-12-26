"""Hide secrets and email addresses in everything that the API logs (#239).

A second layer: the first rule is never to log a secret. Redaction works on the finished text of
each line, so tracebacks and uvicorn's own lines are covered too. What it can't see is in
docs/architecture.md, "Logs".
"""

import json
import logging
import os
import re
from collections.abc import Callable, Mapping
from urllib.parse import quote, quote_plus, unquote

HIDDEN = "[redacted]"
LONGEST_LINE = 10_000
# Cut off as well: the last part may be the start of a secret, too short to recognize.
_UNSURE = 1_000
# How uvicorn's access line ends, with or without colours
_REQUEST_END = re.compile(r" HTTP/\d\.\d\S{0,9} \S{0,9}\d{3} [\w' \x1b\[-]{0,40}\Z")
_SECRET_NAME = re.compile(r".*(SECRET|PASSWORD|TOKEN|KEYS?)")
# A password such as "postgres" would hide that word in every harmless line.
_COMMON = re.compile(r".{0,7}|[a-z]{0,15}")
# Where a formatter may have wrapped and indented a value. The ++ never gives a space back, so a
# secret with spaces in it can't make it try every split.
_LINE_BREAK = r"(?:\r?\n[ \t|]*+)?+"

# Where a token can start: not inside a word, but also after %3D or an escaped line break.
_START = r"(?:(?<![\w-])|(?<=%[0-9A-Fa-f]{2})|(?<=\\[nrt]))"

# A visitor chooses the address in uvicorn's access line, and it is written on the event loop, so a
# slow pattern holds everyone up. Each one must take linear time: every repeat has a limit, or
# starts only where the one before it ended, or always matches once it has started.
_SHAPES = [
    (re.compile(pattern), shown)
    for pattern, shown in (
        # PostgreSQL quotes saved values in these, over several lines. hide_parameters keeps them.
        (
            r"(?ms)^([ \t|]*)(DETAIL|CONTEXT):.*?(?=\n[ \t|]*"
            r"(?:\[SQL:|\(Background on|The above exception|During handling|Traceback |\+-)|\Z)",
            rf"\1\2: {HIDDEN}",
        ),
        # The same inside a repr. A visitor may write it in an address: keep how the request ended.
        (r"(?m)(\\n(?:DETAIL|CONTEXT):)[^\n]*?(?= HTTP/\d|$)", rf"\1 {HIDDEN}"),
        (r"(://[^\s/:@]{0,256}:)[^\s/]{1,500}@", rf"\1{HIDDEN}@"),  # A password in a URL
        (r"(?i)(bearer(?: |%20|\+))[\w.~+/=%-]{16,}", rf"\1{HIDDEN}"),
        # An "Authorization: Basic" value has a capital or digit after its first character, so that
        # "Basic Authentication" stays.
        (
            r"(?i)(basic(?: |%20|\+))(?-i:(?=[\w+/][a-z]{0,20}[A-Z\d=]))[\w+/=%-]{8,}",
            rf"\1{HIDDEN}",
        ),
        (_START + r"eyJ[\w-]*(?:\.[\w-]*){1,4}", HIDDEN),  # An ID token
        (_START + r"(?:sk-|AIza)[\w-]{16,}", HIDDEN),  # An AI key
        # Our cookies and the CSRF header, also as Python shows them in a dict or a tuple
        (
            r"(?i)((?:__Host-fwh_\w{1,40}|X-CSRF-Token)"
            r"(?:[\"']?\s?[=:]\s?[\"']?|[\"'],\s?b?[\"']))[^\s;,\"']+",
            rf"\1{HIDDEN}",
        ),
        (r"[^\s@<>()\[\]\"',;:=/?&|]{1,64}(?:@|%40)[^\s@<>()\[\]\"',;:=/?&|]{1,255}", HIDDEN),
    )
]
# A field in JSON, or in Python's dict or dataclass. Before the next ones, because a quoted value
# may hold a "&".
_QUOTED_FIELD = re.compile(
    r"(?i)((?:token|secret|password|api_?key|verifier|nonce|state)"
    r"(?:[\"']\s?:\s?|=)b?[\"'])(?:\\.|[^\"'\\])+"
)
_QUERY = re.compile(r"[?&]([^=?&#\s\"]{1,100})=[^&#\s\"]*")
# The first field of a form has nothing before its name, so it must have a "&" after it. It is
# looked for only in text that ends with one: otherwise each quote would start a search to the end.
_FORM = re.compile(r"(?<![^#\s\"])[^#\s\"]*&")
_FORM_FIELDS = [
    re.compile(start + r"([^=?&#\s\"'(]{1,100})=[^&]*")
    # The second for the "code" of body='code=x&state=y', which the first takes as part of "body"
    for start in (r"(?<![^\s\"'(])", r"(?<=[\"'(])")
]
_QUERY_NAME = re.compile(r"(?i)code|state|nonce|code_verifier|.*(?:secret|password|token|key)")


class Redactor:
    """Hides the secrets in `env` by their exact value, and any other by its shape or name."""

    def __init__(self, env: Mapping[str, str]) -> None:
        forms: set[str] = set()
        in_urls: set[str] = set()
        for name, value in env.items():
            if name.endswith("_URL"):
                # Not urlsplit, which refuses an address that isn't valid.
                password = value.partition("://")[2].rpartition("@")[0].partition(":")[2]
                in_urls.add(password)
                secrets = [password, unquote(password)]
            elif _SECRET_NAME.fullmatch(name):
                # Stripped, as the settings are
                parts = value.split(",") if name.endswith("_KEYS") else []
                secrets = [each.strip() for each in (value, *parts)]
            else:
                continue
            for secret in secrets:
                forms |= {secret, repr(secret)[1:-1], json.dumps(secret)[1:-1]}
                # surrogateescape: a variable may hold bytes that aren't UTF-8
                forms |= {quote(secret, safe, errors="surrogateescape") for safe in ("", "/")}
                forms.add(quote_plus(secret, errors="surrogateescape"))
        known = sorted((f for f in forms if not _COMMON.fullmatch(f)), key=len, reverse=True)
        patterns = [_LINE_BREAK.join(map(re.escape, form)) for form in known]
        # In its own address, even a common password is hidden.
        patterns += [f"(?<=:){re.escape(password)}(?=@)" for password in in_urls if password]
        self._known = re.compile("|".join(patterns) or r"(?!)")

    def __call__(self, text: str) -> str:
        """Redacted, with every very long line cut."""
        lines = text.split("\n")
        if any(len(line) > LONGEST_LINE for line in lines):
            text = "\n".join(map(self._cut, lines))
        return self.redact(text)

    def redact(self, text: str) -> str:
        text = self._known.sub(HIDDEN, text)
        text = _QUOTED_FIELD.sub(rf"\1{HIDDEN}", text)
        text = _FORM.sub(_hide_form, text)
        text = _QUERY.sub(_hide_field, text)
        for pattern, shown in _SHAPES:
            text = pattern.sub(shown, text)
        return text

    def _cut(self, line: str) -> str:
        if len(line) <= LONGEST_LINE:
            return line
        # Redacted before the unsure part goes, so no secret is left without what identifies it.
        start = self.redact(line[:LONGEST_LINE])[:-_UNSURE]
        end = _REQUEST_END.search(line, len(line) - 100)
        cut = len(line) - LONGEST_LINE + _UNSURE
        return f"{start} [{cut} characters cut]{end[0] if end else ''}"


def _hide_form(match: re.Match[str]) -> str:
    form = match[0]
    for field in _FORM_FIELDS:
        form = field.sub(_hide_field, form)
    return form


def _hide_field(match: re.Match[str]) -> str:
    # Decoded, because st%61te works in an address too.
    if _QUERY_NAME.fullmatch(unquote(match[1])):
        return f"{match[0].partition('=')[0]}={HIDDEN}"
    return match[0]


class RedactingFormatter(logging.Formatter):
    """Another formatter's text, redacted. If anything fails, the text isn't shown at all."""

    def __init__(self, inner: logging.Formatter, hide: Callable[[str], str]) -> None:
        super().__init__()
        self._inner = inner
        self._hide = hide

    def format(self, record: logging.LogRecord) -> str:
        try:
            return self._hide(self._inner.format(record))
        except Exception as error:
            # Often a log call with wrong arguments. Python would print them all to stderr.
            place = f"line {record.lineno} of {record.filename}"
            problem = type(error).__name__
            return f"{record.levelname}: {record.name}: {place} can't be shown: {problem}"


def install_redaction() -> None:
    """Redact every log handler that exists. One added later isn't covered."""
    hide = Redactor(os.environ)
    named = logging.root.manager.loggerDict.values()
    loggers = [logging.root, *(each for each in named if isinstance(each, logging.Logger))]
    handlers = {handler for logger in loggers for handler in logger.handlers}
    if logging.lastResort:  # Prints our own warnings, because the root logger has no handler
        handlers.add(logging.lastResort)
    for handler in handlers:
        handler.setFormatter(RedactingFormatter(handler.formatter or logging.Formatter(), hide))
    # When a line can't be written, such as to a full disk, Python prints its arguments to stderr.
    logging.raiseExceptions = False
