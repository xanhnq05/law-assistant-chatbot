"""Run the actual Document writer with fakes in its own Python import namespace."""
import json
import os
from pathlib import Path
import socket
import sys

os.environ.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1",
                  TRANSFORMERS_OFFLINE="1")
sys.path.insert(0, str(Path.cwd()))
def offline(*args, **kwargs):
    raise AssertionError("network disabled in writer fixture")
socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = offline

import pytest

class Export:
    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed:
            for name, value in report.user_properties:
                if name == "writer_inventory":
                    Path(sys.argv[1]).write_text(json.dumps(value), encoding="utf8")

if __name__ == "__main__":
    sys.exit(pytest.main(["tests/test_revision_preview_contract07g3s.py", "-p", "no:cacheprovider", "-q"], plugins=[Export()]))
