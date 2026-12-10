import os
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDWATCH_DATA_DIR", str(tmp_path / "data"))
    # Fresh module state per test: the api module builds singletons at import.
    for m in [k for k in sys.modules if k.startswith("cloudwatch")]:
        del sys.modules[m]
    yield tmp_path


class FakeArm:
    """Records ARM calls and serves canned GET bodies."""

    def __init__(self, gets=None):
        self.calls = []
        self.gets = gets or {}
        self.fail_once = {}  # path -> exception raised on first PUT

    def get(self, path, api_version, **kw):
        self.calls.append(("GET", path, api_version, None))
        return self.gets.get(path.lower(), {})

    def list_all(self, path, api_version, **kw):
        self.calls.append(("LIST", path, api_version, None))
        return self.gets.get(path.lower(), [])

    def request(self, method, path, api_version=None, json=None, **kw):
        self.calls.append((method, path, api_version, json))
        return None

    def post(self, path, api_version, json=None, **kw):
        self.calls.append(("POST", path, api_version, json))
        return {}

    def patch(self, path, api_version, json, **kw):
        self.calls.append(("PATCH", path, api_version, json))
        return {}

    def put(self, path, api_version, json, **kw):
        self.calls.append(("PUT", path, api_version, json))
        exc = self.fail_once.pop(path.lower(), None)
        if exc:
            raise exc
        return {}


@pytest.fixture
def fake_arm():
    return FakeArm()
