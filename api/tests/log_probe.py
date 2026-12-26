"""The real app, with a route in front that leaks made-up secrets, for test_log_redaction.py."""

import io
import logging
import os
from unittest.mock import patch

from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError

from api.main import app as real_app

# An app of its own, so that importing this module doesn't add the route to the real one.
app = FastAPI(lifespan=real_app.router.lifespan_context)
logger = logging.getLogger(__name__)
EMAIL = "person@example.test"
TOKEN = "eyJhbGciOiJub25l.made-up-claims.made-up-signature"
ROW = "a saved name"


class FullDisk(io.StringIO):
    def write(self, _text: str) -> int:
        raise OSError("disk full")


@app.get("/leak")
def leak() -> None:
    logger.warning("harmless: 3 rows, reason=invalid_grant")
    logger.warning("sent %s for %s", TOKEN, EMAIL)
    logger.warning("the password is %s", os.environ["DECODED_PASSWORD"])
    logger.warning("wrong arguments: %s", EMAIL, TOKEN)
    full = logging.getLogger("full")
    full.addHandler(logging.StreamHandler(FullDisk()))
    full.propagate = False
    full.warning("lost: %s", EMAIL)
    try:
        cause = Exception(f"duplicate key\nDETAIL:  Failing row contains (1,\n{ROW}).")
        raise IntegrityError("INSERT INTO securities", None, cause)
    except IntegrityError as error:
        raise RuntimeError(f"no import for {EMAIL}") from error


app.mount("", real_app)

if "REFUSE_TO_START" in os.environ:

    def refuse(_env: object) -> None:
        raise RuntimeError(f"bad settings for {EMAIL}")

    patch("api.auth.startup.load_settings", refuse).start()
