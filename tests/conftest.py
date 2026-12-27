"""Shared test setup: a throw-away database/uploads folder, AI switched off, one app client."""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["CIVICLENS_DB"] = os.path.join(_tmp, "test.db")
os.environ["CIVICLENS_UPLOADS"] = os.path.join(_tmp, "uploads")
os.environ["CIVICLENS_AI"] = "off"          # tests inject a fake AI instead of downloading CLIP
os.environ["CIVICLENS_DEMO"] = "1"
os.environ["CIVICLENS_CITY"] = "kolkata"      # the test fixtures use Kolkata coordinates
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c
