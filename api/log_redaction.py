"""Hide secrets and email addresses in everything that the API logs (#239).

A second layer: the first rule is never to log a secret. Redaction works on the finished text of
each line, so tracebacks and uvicorn's own lines are covered too. What it can't see is in
docs/architecture.md, "Logs".
"""

import json
import logging
import os
import re
from collections.abc import Callable, Iterator, Mapping
from urllib.parse import quote, quote_plus, unquote

HIDDEN = "[redacted]"
LONGEST_LINE = 10_000
# Cut off as well: the last part may be the start of a secret, too short to recognize.
_UNSURE = 1_000
# How uvicorn's access line ends, with or without colours
_REQUEST_END = r"(?m: HTTP/\d\.\d\S{0,9} \S{0,9}\d{3} [\w' \x1b\[-]{0,40}$)"
# What a hidden value never takes with it: how the request ended, and the note about a cut
_STOP = rf"(?:{_REQUEST_END}| \[\d{{1,9}} characters cut\])"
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
        (rf"(?m)(\\n(?:DETAIL|CONTEXT):)[^\n]*?(?={_STOP}|$)", rf"\1 {HIDDEN}"),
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
        # An email address, also one with an apostrophe in the name
        (
            r"[^\s@<>()\[\]\"',;:=/?&|]{1,64}(?:(?<=[\w\\])'(?=\w)[^\s@<>()\[\]\"',;:=/?&|]{1,64}){0,2}"
            r"(?:@|%40)[^\s@<>()\[\]\"',;:=/?&|]{1,255}",
            HIDDEN,
        ),
    )
]


def _spelled(*names: str) -> str:
    """The names, also as st%61te: a browser may write them so in an address."""
    either = ("".join(f"(?:{c}|%{ord(c):x}|%{ord(c.upper()):x})" for c in name) for name in names)
    return f"(?:{'|'.join(either)})"


# Fields are found by the secret's name, not by reading each field from the start, so that one
# inside another field's value is found too. "code", "state" and "nonce" are also ordinary words.
_NAMED = _spelled("secret", "password", "token", "key", "verifier")
_WORDS = _START + _spelled("code", "state", "nonce")
_VALUE = r"[^&#\s\"]*"
_IN_QUOTES = rf"(?!(?P=quote)|{_STOP})"
_FIELDS = [
    re.compile(f"(?i)(?P<field>{field})(?P<value>{value})(?P<end>{end})")
    for field, value, end in (
        # In JSON, or in Python's dict or dataclass: up to the same quote, or to the line's end
        (
            rf"(?:secret|password|token|key|verifier|state|nonce|{_START}code)"
            r"(?:\\{0,4}[\"']\s?:\s?|=)b?(?P<quote>\\{0,4}[\"'])",
            rf"(?s:{_IN_QUOTES}(?:\\.|.))*+(?=(?P=quote))|(?:{_IN_QUOTES}(?:\\.|[^\n]))*",
            "",
        ),
        # In an address or a form
        (f"{_NAMED}=", _VALUE, ""),
        (rf"(?<=[?&]){_WORDS}=", _VALUE, ""),
        (f"{_WORDS}=", _VALUE, "&?"),  # Hidden only with the "&"
        # In an address inside an address
        (rf"(?:{_NAMED}|{_WORDS})%3D", r"(?:(?!%26|%23)[^&#\s\"])*", ""),
    )
]
_ALREADY_HIDDEN = re.compile(rf"b?[\\\"']*{re.escape(HIDDEN)}[\\\"',;)}}]*")
_FIELD_NAME = re.compile(r"(?i)code|state|nonce|.*(?:secret|password|token|key|verifier)")


class Redactor:
    """Hides the secrets in `env` by their exact value, and any other by its shape or name."""

    def __init__(self, env: Mapping[str, str]) -> None:
        forms: set[str] = set()
        in_urls: set[str] = set()
        for name, value in env.items():
            if name.endswith("_URL"):
                passwords = _passwords(value)
                in_urls |= passwords
                secrets = [each for password in passwords for each in (password, unquote(password))]
            elif _SECRET_NAME.fullmatch(name):
                parts = value.split(",") if name.endswith("_KEYS") else []
                secrets = [value, *parts]
            else:
                continue
            for secret in secrets:
                secret = secret.strip()  # As the settings are
                forms |= {secret, repr(secret)[1:-1], json.dumps(secret)[1:-1]}
                # surrogateescape: a variable may hold bytes that aren't UTF-8
                forms |= {quote(secret, safe, errors="surrogateescape") for safe in ("", "/")}
                forms.add(quote_plus(secret, errors="surrogateescape"))
        known = sorted((f for f in forms if not _COMMON.fullmatch(f)), key=len, reverse=True)
        patterns = ["".join(_characters(form)).removeprefix(_LINE_BREAK) for form in known]
        # In its own address, even a common password is hidden.
        patterns += [f"(?<=:){re.escape(password)}(?=@)" for password in in_urls if password]
        self._known = re.compile("|".join(patterns) or r"(?!)")

    def __call__(self, text: str) -> str:
        """Redacted, with every very long line cut."""
        if any(len(line) > LONGEST_LINE for line in text.split("\n")):
            # Exact values first, because a cut could leave the start of a long one
            text = "\n".join(map(self._cut, self._known.sub(HIDDEN, text).split("\n")))
        return self.redact(text)

    def redact(self, text: str) -> str:
        text = self._known.sub(HIDDEN, text)
        for field in _FIELDS:
            text = field.sub(_hide_field, text)
        for pattern, shown in _SHAPES:
            text = pattern.sub(shown, text)
        return text

    def _cut(self, line: str) -> str:
        if len(line) <= LONGEST_LINE:
            return line
        # Redacted before the unsure part goes, so no secret is left without what identifies it. The
        # "&" ends a form field that goes on after the cut.
        start = self.redact(line[:LONGEST_LINE] + "&").removesuffix("&")
        # What was hidden is sure, so a long secret doesn't take the start of the line with it.
        hidden = start.rfind(HIDDEN)
        sure = max(len(start) - _UNSURE, hidden + len(HIDDEN) if hidden >= 0 else 0)
        end = re.compile(_REQUEST_END).search(line, len(line) - 100)
        cut = len(line) - LONGEST_LINE + len(start) - sure
        return f"{start[:sure]} [{cut} characters cut]{end[0] if end else ''}"


def _passwords(url: str) -> set[str]:
    """The passwords in an address. Not urlsplit, which refuses an address that isn't valid."""
    rest = url.partition("://")[2]
    # An "@" may also be in the path or the query, and a password may have a "/", "?" or "#".
    before = (rest, re.split(r"[?#]", rest)[0], rest.partition("/")[0])
    found = {each.rpartition("@")[0].partition(":")[2] for each in before}
    for field in rest.partition("?")[2].split("&"):
        name, _, value = field.partition("=")
        if _FIELD_NAME.fullmatch(name):
            found.add(value)
    return found - {""}


def _characters(secret: str) -> Iterator[str]:
    """A pattern for each character, also when it is wrapped, escaped again or in lower case."""
    for part in re.findall(r"[\s|]+|\\+|%[0-9A-F]{2}|.", secret):
        if re.match(r"[\s|]", part):
            yield r"[\s|]{1,200}+"
        elif part[0] == "\\":
            yield rf"{_LINE_BREAK}\\{{{len(part)},{8 * len(part)}}}+"
        elif part in "'\"":
            yield rf"{_LINE_BREAK}\\{{0,8}}+{part}"
        else:
            for character in part:
                shown = re.escape(character)
                yield _LINE_BREAK + (f"(?i:{shown})" if len(part) == 3 else shown)


def _hide_field(match: re.Match[str]) -> str:
    unsure = match.re is _FIELDS[3] and not match["end"]
    if unsure or _ALREADY_HIDDEN.fullmatch(match["value"]):
        return match[0]
    return f"{match['field']}{HIDDEN}{match['end']}"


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
