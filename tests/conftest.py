"""Shared fixtures: keep tests away from the user's real ~/.config files."""

import pytest


@pytest.fixture(autouse=True)
def isolated_pending_file(tmp_path, monkeypatch):
    """Point the offline session queue at a per-test temp file."""
    path = tmp_path / "pending.jsonl"
    monkeypatch.setattr("notion_pomodoro.pending.PENDING_FILE", path)
    return path
