from __future__ import annotations

import pytest

from vast_mcp.config import Config, ConfigError


def test_load_from_env(fake_env):
    cfg = Config.load()
    assert cfg.vast_api_key == "test-api-key"
    assert cfg.ssh_key_path == fake_env["ssh_key"]
    assert cfg.default_instance_id is None


def test_missing_api_key_raises(monkeypatch, tmp_path):
    key = tmp_path / "k"
    key.write_text("k")
    key.chmod(0o600)
    monkeypatch.delenv("VAST_API_KEY", raising=False)
    monkeypatch.setenv("VAST_SSH_KEY_PATH", str(key))
    with pytest.raises(ConfigError, match="VAST_API_KEY"):
        Config.load()


def test_missing_ssh_key_raises(monkeypatch):
    monkeypatch.setenv("VAST_API_KEY", "x")
    monkeypatch.delenv("VAST_SSH_KEY_PATH", raising=False)
    with pytest.raises(ConfigError, match="VAST_SSH_KEY_PATH"):
        Config.load()


def test_ssh_key_must_exist(monkeypatch, tmp_path):
    monkeypatch.setenv("VAST_API_KEY", "x")
    monkeypatch.setenv("VAST_SSH_KEY_PATH", str(tmp_path / "nope"))
    with pytest.raises(ConfigError, match="not found"):
        Config.load()


def test_ssh_key_permissions_must_be_strict(monkeypatch, tmp_path):
    key = tmp_path / "loose"
    key.write_text("x")
    key.chmod(0o644)
    monkeypatch.setenv("VAST_API_KEY", "x")
    monkeypatch.setenv("VAST_SSH_KEY_PATH", str(key))
    with pytest.raises(ConfigError, match="chmod 600"):
        Config.load()


def test_default_instance_id_parsed(fake_env, monkeypatch):
    monkeypatch.setenv("VAST_DEFAULT_INSTANCE_ID", "42")
    cfg = Config.load()
    assert cfg.default_instance_id == 42


def test_invalid_default_instance_id_raises(monkeypatch, tmp_path):
    key = tmp_path / "k"
    key.write_text("k")
    key.chmod(0o600)
    monkeypatch.setenv("VAST_API_KEY", "x")
    monkeypatch.setenv("VAST_SSH_KEY_PATH", str(key))
    monkeypatch.setenv("VAST_DEFAULT_INSTANCE_ID", "not-a-number")
    with pytest.raises(ConfigError, match="integer"):
        Config.load()
