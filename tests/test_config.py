"""Unit tests for configuration loading, saving, and ID cleaning."""

import os
from pathlib import Path
from notion_pomodoro.config import Config, clean_database_id, load_config, save_config


def test_clean_database_id_raw():
    raw = "a1b2c3d4e5f67890123456789abcdef0"
    assert clean_database_id(raw) == "a1b2c3d4e5f67890123456789abcdef0"


def test_clean_database_id_uuid():
    uuid_str = "a1b2c3d4-e5f6-7890-1234-56789abcdef0"
    assert clean_database_id(uuid_str) == "a1b2c3d4e5f67890123456789abcdef0"


def test_clean_database_id_url():
    url = "https://www.notion.so/myworkspace/a1b2c3d4e5f67890123456789abcdef0?v=999888"
    assert clean_database_id(url) == "a1b2c3d4e5f67890123456789abcdef0"


def test_save_and_load_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    env_file = tmp_path / ".env"

    save_config(
        api_key="secret_test_key_123",
        database_id="a1b2c3d4e5f67890123456789abcdef0",
        work_minutes=30,
        short_break_minutes=6,
        long_break_minutes=20,
        long_break_every=3,
        use_global=False,
    )

    assert env_file.exists()
    
    cfg = load_config()
    assert cfg.api_key == "secret_test_key_123"
    assert cfg.database_id == "a1b2c3d4e5f67890123456789abcdef0"
    assert cfg.work_minutes == 30
    assert cfg.short_break_minutes == 6
    assert cfg.long_break_minutes == 20
    assert cfg.long_break_every == 3
    assert cfg.is_configured is True


def test_long_break_every_loaded_and_clamped(tmp_path, monkeypatch):
    from notion_pomodoro import config as config_mod
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "LOCAL_ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(config_mod, "GLOBAL_ENV_FILE", tmp_path / "missing.env")
    for key in ["POMODORO_LONG_BREAK_EVERY", "POMODORO_CYCLES"]:
        monkeypatch.delenv(key, raising=False)

    (tmp_path / ".env").write_text("POMODORO_LONG_BREAK_EVERY=3\n")
    assert config_mod.load_config().long_break_every == 3

    # Old configs may still contain POMODORO_CYCLES; it is ignored now.
    (tmp_path / ".env").write_text("POMODORO_LONG_BREAK_EVERY=0\nPOMODORO_CYCLES=4\n")
    cfg = config_mod.load_config()
    assert cfg.long_break_every == 1
    assert not hasattr(cfg, "cycles")
