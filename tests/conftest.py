from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def tmp_db(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


@pytest.fixture
def fake_env(monkeypatch, tmp_path: Path):
    key_file = tmp_path / "id_rsa"
    key_file.write_text("FAKE KEY")
    key_file.chmod(0o600)
    monkeypatch.setenv("VAST_API_KEY", "test-api-key")
    monkeypatch.setenv("VAST_SSH_KEY_PATH", str(key_file))
    return {"api_key": "test-api-key", "ssh_key": key_file}
