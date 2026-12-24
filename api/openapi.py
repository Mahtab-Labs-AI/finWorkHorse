"""Write the API contract that the web client's types are generated from: `make openapi`."""

import json
from pathlib import Path

from api.main import app

PATH = Path(__file__).parents[1] / "web/src/api/openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), indent=2) + "\n"


def main() -> None:
    PATH.write_text(render())


if __name__ == "__main__":
    main()
