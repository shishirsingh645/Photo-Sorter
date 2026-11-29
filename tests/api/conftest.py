"""An app over a throwaway root that holds the repo's real categories.json."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photosorter.api.app import create_app
from photosorter.config import Paths


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    root = tmp_path / "approot"
    root.mkdir()
    shutil.copy(Paths.default().categories_file, root / "categories.json")
    return Paths(root=root)


@pytest.fixture
def client(paths: Paths) -> TestClient:
    return TestClient(create_app(paths), base_url="http://127.0.0.1:8765")


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch):
    """State asks Ollama whether it is up; tests must never make that call for real."""
    from photosorter.api.routes_state import _reset_ollama_cache

    _reset_ollama_cache()
    monkeypatch.setattr("photosorter.api.routes_state.ollama_status", lambda timeout=None: (False, False))
