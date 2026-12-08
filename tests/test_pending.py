"""Tests for the offline queue of sessions that failed to reach Notion (issue #12)."""

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from notion_pomodoro.cli import app
from notion_pomodoro.config import Config
from notion_pomodoro.notion import NotionError
from notion_pomodoro.pending import PendingSession, PendingStore
from notion_pomodoro.timer import TimerResult

runner = CliRunner()
CFG = Config(api_key="secret_test_12345678", database_id="db123")
OK = {"action": "updated", "id": "p1", "title": "Write Report", "url": "u", "pomodoros": 3,
      "time_spent": 75, "status": None, "project_updated": False}


# --- Store -------------------------------------------------------------------

def test_store_roundtrip_and_remove(isolated_pending_file):
    store = PendingStore()
    a = store.add(PendingSession(task_name="A", duration_minutes=25))
    b = store.add(PendingSession(task_name="B [/x]", duration_minutes=10, mark_completed=True))
    assert [e.task_name for e in store.list()] == ["A", "B [/x]"]
    assert oct(isolated_pending_file.stat().st_mode & 0o777) == "0o600"

    assert store.remove([a.id, "nope"]) == [a.id]
    assert [e.id for e in store.list()] == [b.id]
    store.remove([b.id])
    assert not isolated_pending_file.exists()


def test_store_keeps_unreadable_lines(isolated_pending_file):
    isolated_pending_file.write_text("not json\n")
    store = PendingStore()
    store.add(PendingSession(task_name="A", duration_minutes=25))
    assert [e.task_name for e in store.list()] == ["A"]
    assert "not json" in isolated_pending_file.read_text()


def test_sync_replays_with_original_arguments_and_keeps_failures():
    store = PendingStore()
    done_at = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
    ok = store.add(PendingSession(task_name="A", page_id="p1", duration_minutes=25, project_client="Acme",
                                  mark_completed=True, completed_at=done_at.isoformat()))
    bad = store.add(PendingSession(task_name="B", duration_minutes=10))

    logger = MagicMock()
    logger.record_or_increment_task.side_effect = [OK, NotionError("still down")]
    synced, failed = store.sync(logger)

    assert [e.id for e, _ in synced] == [ok.id]
    assert logger.record_or_increment_task.call_args_list[0].kwargs == {
        "task_name": "A", "duration_minutes": 25, "pomodoros_count": 1, "page_id": "p1",
        "project_client": "Acme", "status": None, "mark_completed": True, "completed_at": done_at,
    }
    [remaining] = store.list()
    assert remaining.id == bad.id
    assert remaining.last_error == "still down"
    assert remaining.attempts == 2


def test_sync_does_not_drop_sessions_queued_meanwhile():
    store = PendingStore()
    store.add(PendingSession(task_name="A", duration_minutes=25))

    def record(**kwargs):
        # Another terminal queues a session while this sync is talking to Notion.
        PendingStore().add(PendingSession(task_name="Late", duration_minutes=5))
        return OK

    logger = MagicMock()
    logger.record_or_increment_task.side_effect = record
    store.sync(logger)
    assert [e.task_name for e in store.list()] == ["Late"]


# --- CLI ---------------------------------------------------------------------

def _run_start(record_side_effect):
    done = TimerResult(completed=True, elapsed_seconds=1500, total_seconds=1500)
    with patch("notion_pomodoro.cli.load_config", return_value=CFG), \
         patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks", return_value=[]), \
         patch("notion_pomodoro.cli.NotionLogger.find_task_by_title", return_value=None), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task",
               side_effect=record_side_effect) as record, \
         patch("notion_pomodoro.cli.PomodoroTimer.run", return_value=done), \
         patch("notion_pomodoro.cli.notify_session_end"):
        result = runner.invoke(app, ["start", "-c", "1", "-e", "2", "-t", "Write Report"], input="2\ny\n")
    return result, record


def test_start_queues_session_when_notion_save_fails():
    result, _ = _run_start(NotionError("Could not save the task to Notion: timeout"))
    assert result.exit_code == 0, result.output
    assert "saved locally" in result.output
    [entry] = PendingStore().list()
    assert entry.task_name == "Write Report"
    assert entry.duration_minutes == 25
    assert entry.mark_completed is True
    assert entry.completed_at
    assert "timeout" in entry.last_error


def test_start_syncs_pending_sessions_before_starting():
    PendingStore().add(PendingSession(task_name="Old", duration_minutes=25))
    result, record = _run_start([OK, OK])
    assert result.exit_code == 0, result.output
    assert record.call_args_list[0].kwargs["task_name"] == "Old"
    assert "Synced pending session" in result.output
    assert PendingStore().list() == []


def test_log_queues_on_failure_and_exits_nonzero():
    with patch("notion_pomodoro.cli.load_config", return_value=CFG), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", side_effect=NotionError("offline")):
        result = runner.invoke(app, ["log", "-t", "Docs", "-d", "30", "--status", "Blocked"])
    assert result.exit_code == 1
    [entry] = PendingStore().list()
    assert (entry.task_name, entry.duration_minutes, entry.status) == ("Docs", 30, "Blocked")


def test_sync_command_list_retry_and_discard(isolated_pending_file):
    store = PendingStore()
    keep = store.add(PendingSession(task_name="Keep", duration_minutes=25, last_error="boom"))
    drop = store.add(PendingSession(task_name="Drop", duration_minutes=5))

    result = runner.invoke(app, ["sync", "--list"])
    assert result.exit_code == 0
    assert keep.id in result.output and "Keep" in result.output and "boom" in result.output

    result = runner.invoke(app, ["sync", "--discard", drop.id])
    assert result.exit_code == 0
    assert [e.id for e in store.list()] == [keep.id]

    with patch("notion_pomodoro.cli.load_config", return_value=CFG), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", return_value=OK):
        result = runner.invoke(app, ["sync"])
    assert result.exit_code == 0, result.output
    assert store.list() == []

    with patch("notion_pomodoro.cli.load_config", return_value=CFG):
        result = runner.invoke(app, ["sync"])
    assert "No pending sessions" in result.output


def test_sync_command_exits_nonzero_when_sessions_remain():
    PendingStore().add(PendingSession(task_name="X", duration_minutes=25))
    with patch("notion_pomodoro.cli.load_config", return_value=CFG), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", side_effect=NotionError("down")):
        result = runner.invoke(app, ["sync"])
    assert result.exit_code == 1
    assert "still pending" in result.output
