"""Read the projected 02/07A/07C replay inputs bundled with the tests."""
import gzip
import json
from pathlib import Path


def load_replays():
    path = Path(__file__).with_name("fixtures") / "document_replays.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fixture:
        return json.load(fixture)
