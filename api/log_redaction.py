"""Hide secrets and email addresses in everything that the API logs (#239).

A second layer: the first rule is never to log a secret. Redaction works on the finished text of
each line, so tracebacks and uvicorn's own lines are covered too. What it can't see is in
docs/architecture.md, "Logs".
"""

import logging
import os
import re
from collections.abc import Callable, Mapping
from urllib.parse import quote, unquote

HIDDEN = "[redacted]"
_SECRET_NAME = re.compile(r".*(SECRET|PASSWORD|TOKEN|KEYS?)")
# A password such as "postgres" would hide that word in every harmless line.
_COMMON = re.compile(r".{0,7}|[a-z]{0,15}")
_LINE_BREAK = r"(?:\r?\n[ \t|]*)?"  # Where a formatter may have wrapped and indented a value

# Every repeat has a limit, or starts only where the one before it ended: a visitor chooses the
# address in uvicorn's access line, and a simple email pattern took 26 seconds on a long one.
_SHAPES = [
    (re.compile(pattern), shown)
    for pattern, shown in (
        # PostgreSQL quotes saved values in these, over several lines. hide_parameters keeps them.
        (
            r"(?ms)(^[ \t|]*|\\n)(DETAIL|CONTEXT):.*?(?=\n[ \t|]*"
            r"(?:\[SQL:|\(Background on|The above exception|During handling|Traceback )|\Z)",
            rf"\1\2: {HIDDEN}",
        ),
        (r"(://[^\s/:@]{0,256}:)[^\s/]{1,500}@", rf"\1{HIDDEN}@"),  # A password in a URL
        (r"(?i)\b(bearer )[\w.~+/=-]{16,}", rf"\1{HIDDEN}"),
        (r"(?<![\w-])eyJ[\w-]*(?:\.[\w-]*){1,4}", HIDDEN),  # An ID token
        (r"(?<![\w-])(?:sk-|AIza)[\w-]{16,}", HIDDEN),  # An AI key
        # Our cookies and the CSRF header, also as Python shows them in a dict or a tuple
        (
            r"(?i)((?:__Host-fwh_\w{1,40}|X-CSRF-Token)"
            r"(?:[\"']?\s?[=:]\s?[\"']?|[\"'],\s?b?[\"']))[^\s;,\"']+",
            rf"\1{HIDDEN}",
        ),
        (r"[^\s@<>()\[\]\"',;:=/?&|]{1,64}(?:@|%40)[^\s@<>()\[\]\"',;:=/?&|]{1,255}", HIDDEN),
    )
]
_QUERY = re.compile(r"([?&])([^=?&#\s\"]{1,100})=[^&#\s\"]*")
_QUERY_NAME = re.compile(r"(?i)code|state|nonce|code_verifier|.*(?:secret|password|token|key)")


class Redactor:
    """Hides the secrets in `env` by their exact value, and any other by its shape or name."""

    def __init__(self, env: Mapping[str, str]) -> None:
        forms: set[str] = set()
        for name, value in env.items():
            if name.endswith("_URL"):
                # Not urlsplit, which refuses an address that isn't valid.
                password = value.partition("://")[2].rpartition("@")[0].partition(":")[2]
                secrets = [password, unquote(password)]
            elif _SECRET_NAME.fullmatch(name):
                secrets = [value, *(value.split(",") if name.endswith("_KEYS") else [])]
            else:
                continue
            for secret in secrets:
                forms |= {secret, quote(secret, safe=""), repr(secret)[1:-1]}
        known = sorted((f for f in forms if not _COMMON.fullmatch(f)), key=len, reverse=True)
        self._known = re.compile(
            "|".join(_LINE_BREAK.join(map(re.escape, form)) for form in known) or r"(?!)"
        )

    def __call__(self, text: str) -> str:
        text = _QUERY.sub(_hide_parameter, self._known.sub(HIDDEN, text))
        for pattern, shown in _SHAPES:
            text = pattern.sub(shown, text)
        return text


def _hide_parameter(match: re.Match[str]) -> str:
    # Decoded, because st%61te works in an address too.
    if _QUERY_NAME.fullmatch(unquote(match[2])):
        return f"{match[1]}{match[2]}={HIDDEN}"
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
