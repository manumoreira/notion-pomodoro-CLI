"""Unit tests for CLI commands using CliRunner."""

import io
from unittest.mock import MagicMock, patch
from typer.testing import CliRunner
from notion_pomodoro.cli import app
from notion_pomodoro.config import Config
from notion_pomodoro.timer import TimerResult

runner = CliRunner()


def test_cli_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "notion-pomodoro-cli" in result.stdout


def test_cli_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Pomodoro timer" in result.stdout
    assert "Commands" in result.stdout


def test_cli_status_unconfigured(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with patch("notion_pomodoro.cli.load_config", return_value=Config()):
        result = runner.invoke(app, ["status"])
        assert result.exit_code == 0
        assert "Not configured" in result.stdout
        assert "pomodoro init" in result.stdout


def test_cli_tasks_unconfigured():
    with patch("notion_pomodoro.cli.load_config", return_value=Config()):
        result = runner.invoke(app, ["tasks"])
        assert result.exit_code == 1
        assert "Notion is not configured" in result.stdout


def test_cli_log_unconfigured():
    with patch("notion_pomodoro.cli.load_config", return_value=Config()):
        result = runner.invoke(app, ["log", "--task", "Test Task"])
        assert result.exit_code == 1
        assert "Notion is not configured" in result.stdout


def test_cli_break():
    with patch("notion_pomodoro.timer.PomodoroTimer.run") as mock_run:
        mock_run.return_value = TimerResult(completed=True, elapsed_seconds=300, total_seconds=300)
        result = runner.invoke(app, ["break", "-m", "5", "--silent"])
        assert result.exit_code == 0
        assert "finished" in result.stdout
        mock_run.assert_called_once_with(duration_minutes=5, session_type="Break")


def test_cli_status_configured():
    mock_cfg = Config(
        api_key="secret_test_12345678",
        database_id="db123",
        work_minutes=25,
        short_break_minutes=5,
        long_break_minutes=15,
    )
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg):
        with patch("notion_pomodoro.cli.NotionLogger.validate_connection") as mock_val:
            mock_val.return_value = (
                True,
                "Connected to Notion database 'My Tasks'",
                {
                    "title": "My Tasks",
                    "properties": {"Task": "title", "Status": "status", "Pomodoros": "number"},
                    "raw_properties": {
                        "Task": {"type": "title"},
                        "Status": {"type": "status"},
                        "Pomodoros": {"type": "number"},
                    },
                },
            )
            result = runner.invoke(app, ["status"])
            assert result.exit_code == 0
            assert "Connected to Notion" in result.stdout
            assert "Database Columns" in result.stdout


def test_cli_tasks_configured():
    mock_cfg = Config(
        api_key="secret_test_12345678",
        database_id="db123",
    )
    tasks_sample = [
        {
            "id": "p1",
            "title": "Build Auth",
            "project": "Backend",
            "pomodoros": 2,
            "time_spent": 50,
            "status": "In Progress",
            "url": "https://notion.so/p1",
        }
    ]
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg):
        with patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks", return_value=tasks_sample):
            result = runner.invoke(app, ["tasks"])
            assert result.exit_code == 0
            assert "Build Auth" in result.stdout
            assert "Backend" in result.stdout


def test_cli_log_configured():
    mock_cfg = Config(
        api_key="secret_test_12345678",
        database_id="db123",
    )
    return_val = {
        "action": "created",
        "id": "p1",
        "url": "https://notion.so/p1",
        "pomodoros": 1,
        "time_spent": 25,
    }
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg):
        with patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", return_value=return_val):
            result = runner.invoke(app, ["log", "--task", "Write Documentation", "--pomodoros", "1", "--duration", "25"])
            assert result.exit_code == 0
            assert "Created new task in Notion!" in result.stdout
            assert "Write Documentation" in result.stdout


def test_handle_unmatched_task_found_in_recent():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    recent = [{"id": "p1", "title": "Existing Task", "project": "Acme"}]
    c = Console(file=io.StringIO(), color_system=None)

    name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
        task_input="existing task",
        recent_tasks=recent,
        notion_logger=mock_logger,
        console=c,
    )
    assert name == "Existing Task"
    assert page_id == "p1"
    assert not untracked
    assert not cancelled
    assert not retry


def test_handle_unmatched_task_found_in_notion():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = {
        "id": "p2",
        "title": "Database Optimization",
        "project": "DevOps"
    }
    c = Console(file=io.StringIO(), color_system=None)

    name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
        task_input="Database Optimization",
        recent_tasks=[],
        notion_logger=mock_logger,
        console=c,
    )
    assert name == "Database Optimization"
    assert page_id == "p2"
    assert not untracked


def test_handle_unmatched_task_not_found_choose_retry():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = None
    c = Console(file=io.StringIO(), color_system=None)

    with patch("notion_pomodoro.cli.Prompt.ask", return_value="1"):
        name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
            task_input="Nonexistent Task",
            recent_tasks=[],
            notion_logger=mock_logger,
            console=c,
        )
        assert retry is True
        assert not cancelled


def test_handle_unmatched_task_not_found_choose_create():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = None
    c = Console(file=io.StringIO(), color_system=None)

    with patch("notion_pomodoro.cli.Prompt.ask", return_value="2"):
        name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
            task_input="Brand New Task",
            recent_tasks=[],
            notion_logger=mock_logger,
            console=c,
        )
        assert name == "Brand New Task"
        assert page_id is None
        assert not untracked
        assert not retry
        assert not cancelled


def test_handle_unmatched_task_not_found_choose_untracked():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = None
    c = Console(file=io.StringIO(), color_system=None)

    with patch("notion_pomodoro.cli.Prompt.ask", return_value="3"):
        name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
            task_input="Local Scratch",
            recent_tasks=[],
            notion_logger=mock_logger,
            console=c,
        )
        assert name == "Local Scratch"
        assert untracked is True
        assert not cancelled


def test_handle_unmatched_task_not_found_choose_cancel():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = None
    c = Console(file=io.StringIO(), color_system=None)

    with patch("notion_pomodoro.cli.Prompt.ask", return_value="q"):
        name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
            task_input="Never Mind",
            recent_tasks=[],
            notion_logger=mock_logger,
            console=c,
        )
        assert cancelled is True



def test_cli_tasks_reports_notion_error():
    from notion_pomodoro.notion import NotionError
    mock_cfg = Config(api_key="secret_test_12345678", database_id="db123")
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg):
        with patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks",
                   side_effect=NotionError("Could not fetch tasks from Notion: boom")):
            result = runner.invoke(app, ["tasks"])
            assert result.exit_code == 1
            assert "boom" in result.stdout


def test_handle_unmatched_task_search_error_defers_matching():
    """A Notion outage must not silently mark the task as new or crash the session."""
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task
    from notion_pomodoro.notion import NotionError

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.side_effect = NotionError("offline")
    c = Console(file=io.StringIO(), color_system=None)

    name, page_id, untracked, cancelled, retry = _handle_unmatched_task(
        task_input="Write Report", recent_tasks=[], notion_logger=mock_logger, console=c,
    )
    assert (name, page_id, untracked, cancelled, retry) == ("Write Report", None, False, False, False)
    assert "offline" in c.file.getvalue()


def test_log_does_not_claim_tag_applied_when_existing_value_kept():
    mock_cfg = Config(api_key="secret_test_12345678", database_id="db123")
    return_val = {"action": "updated", "id": "p1", "title": "Write Report", "url": "u",
                  "pomodoros": 3, "time_spent": 75, "project_updated": False}
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg):
        with patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", return_value=return_val):
            result = runner.invoke(app, ["log", "-t", "write report", "-g", "Other"])
            assert result.exit_code == 0
            assert "Write Report" in result.stdout
            assert "existing value kept" in result.stdout


def test_start_first_run_setup_passes_real_values_not_typer_defaults():
    """`start` on an unconfigured install must run setup with plain values (issue #6)."""
    with patch("notion_pomodoro.cli.load_config", return_value=Config()), \
         patch("notion_pomodoro.cli.Confirm.ask", return_value=True), \
         patch("notion_pomodoro.cli.Prompt.ask", side_effect=["secret_abc", "db123"]), \
         patch("notion_pomodoro.cli.NotionLogger") as mock_logger_cls:
        mock_logger_cls.return_value.validate_connection.return_value = (False, "bad key", {})
        result = runner.invoke(app, ["start"])

    assert result.exit_code == 1, result.exception
    mock_logger_cls.assert_called_once_with(api_key="secret_abc", database_id="db123")
    assert "bad key" in result.stdout


MARKUP_TITLES = ["Fix [/x] parser", "[wip] cleanup", "[bold]not bold"]


def test_cli_tasks_renders_titles_with_square_brackets_literally():
    """Notion titles must not be parsed as Rich markup (issue #7)."""
    mock_cfg = Config(api_key="secret_test_12345678", database_id="db123")
    tasks = [
        {"id": f"p{i}", "title": t, "project": "[client]", "pomodoros": 0, "time_spent": 0,
         "status": "[/s]", "url": "https://notion.so/p"}
        for i, t in enumerate(MARKUP_TITLES)
    ]
    with patch("notion_pomodoro.cli.load_config", return_value=mock_cfg), \
         patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks", return_value=tasks):
        result = runner.invoke(app, ["tasks"])
    assert result.exit_code == 0, result.exception
    for title in MARKUP_TITLES + ["[client]", "[/s]"]:
        assert title in result.stdout


def test_handle_unmatched_task_with_markup_in_name():
    from rich.console import Console
    from notion_pomodoro.cli import _handle_unmatched_task

    mock_logger = MagicMock()
    mock_logger.find_task_by_title.return_value = None
    c = Console(file=io.StringIO(), color_system=None, width=200)
    with patch("notion_pomodoro.cli.Prompt.ask", return_value="2"):
        name, *_ = _handle_unmatched_task("Fix [/x] parser", [], mock_logger, c)
    assert name == "Fix [/x] parser"
    assert "Fix [/x] parser" in c.file.getvalue()


# --- Pomodoro / break sequencing ---------------------------------------------

import pytest


def _run_start_sequence(args, cfg=None, answers=None):
    """
    Run `start --no-log -t Focus` with an instant timer.
    `answers` are the task-picker inputs (default: keep the task forever).
    Returns (session types in order, result).
    """
    sessions = []

    def fake_run(self, duration_minutes, session_type="Work", task_name=None, **kwargs):
        sessions.append((session_type, task_name))
        return TimerResult(completed=True, elapsed_seconds=0, total_seconds=0)

    stdin = "".join(f"{a}\n" for a in answers) if answers is not None else "\n" * 40
    with patch("notion_pomodoro.cli.load_config", return_value=cfg or Config()), \
         patch("notion_pomodoro.cli.PomodoroTimer.run", fake_run), \
         patch("notion_pomodoro.cli.notify_session_end"):
        result = runner.invoke(app, ["start", "--no-log", "-t", "Focus", *args], input=stdin)
    assert result.exit_code == 0, result.output
    return sessions, result


W, S, L = "Work", "Short Break", "Long Break"


def _types(sessions):
    return [s for s, _ in sessions]


def test_session_continues_after_long_break_until_user_quits():
    """The Pomodoro technique repeats sets: the session must not end after the long break."""
    # 9 pomodoros (keep task with Enter 8 times after the first), then q at the picker.
    sessions, result = _run_start_sequence([], answers=[""] * 8 + ["q"])
    assert _types(sessions) == [W, S, W, S, W, S, W, L] * 2 + [W, S]
    assert "Session Summary" in result.output
    assert "9 pomodoros" in result.output


@pytest.mark.parametrize("args, expected", [
    (["-c", "8"], [W, S, W, S, W, S, W, L, W, S, W, S, W, S, W, L]),
    (["-c", "3", "-e", "2"], [W, S, W, L, W]),
    (["-c", "2"], [W, S, W]),
    (["-c", "1", "-e", "1"], [W, L]),
])
def test_cycles_cap_and_long_break_interval(args, expected):
    sessions, _ = _run_start_sequence(args)
    assert _types(sessions) == expected


def test_long_break_interval_comes_from_config():
    cfg = Config(long_break_every=2, long_break_minutes=20)
    sessions, _ = _run_start_sequence(["-c", "4"], cfg=cfg)
    assert _types(sessions) == [W, S, W, L, W, S, W, L]


def test_picker_after_each_break_switches_or_keeps_task():
    # After pomodoro 1: switch to "Email"; after 2: Enter keeps "Email"; after 3: quit.
    sessions, result = _run_start_sequence([], answers=["Email", "", "q"])
    work = [task for kind, task in sessions if kind == W]
    assert work == ["Focus", "Email", "Email"]
    assert "Focus" in result.output and "Email" in result.output
    assert "3 pomodoros" in result.output


def test_progress_label_numbers_pomodoros_and_sets():
    from notion_pomodoro.cli import _progress_label
    assert _progress_label(1, 4, None) == "🍅 #1 · Set 1 (1/4)"
    assert _progress_label(5, 4, None) == "🍅 #5 · Set 2 (1/4)"
    assert _progress_label(8, 4, 8) == "🍅 #8/8 · Set 2 (4/4)"


def test_summary_reports_real_counts_when_cancelled_midway():
    """Old code always claimed 'Completed N cycles', even after cancelling (issue #9)."""
    calls = {"n": 0}

    def fake_run(self, duration_minutes, session_type="Work", **kwargs):
        if session_type == "Work":
            calls["n"] += 1
            if calls["n"] == 2:
                return TimerResult(completed=False, elapsed_seconds=60, total_seconds=1500,
                                   interrupted=True, action="cancelled")
        return TimerResult(completed=True, elapsed_seconds=0, total_seconds=0)

    with patch("notion_pomodoro.cli.load_config", return_value=Config()), \
         patch("notion_pomodoro.cli.PomodoroTimer.run", fake_run), \
         patch("notion_pomodoro.cli.notify_session_end"):
        result = runner.invoke(app, ["start", "--no-log", "-t", "Focus"], input="\n" * 5)
    assert result.exit_code == 0, result.output
    assert "1 pomodoro · 25m of focus" in result.output
    assert "Completed" not in result.output


def test_ctrl_c_at_picker_ends_session_with_summary():
    def fake_run(self, duration_minutes, session_type="Work", **kwargs):
        return TimerResult(completed=True, elapsed_seconds=0, total_seconds=0)

    with patch("notion_pomodoro.cli.load_config", return_value=Config()), \
         patch("notion_pomodoro.cli.PomodoroTimer.run", fake_run), \
         patch("notion_pomodoro.cli.notify_session_end"), \
         patch("notion_pomodoro.cli.Prompt.ask", side_effect=KeyboardInterrupt):
        result = runner.invoke(app, ["start", "--no-log", "-t", "Focus"])
    assert result.exit_code == 0, result.output
    assert "Session ended" in result.output
    assert "1 pomodoro" in result.output


def test_notion_picker_enter_keeps_task_and_reuses_created_page():
    """A task created in Notion by pomodoro 1 is updated by id afterwards, not searched again."""
    cfg = Config(api_key="secret_test_12345678", database_id="db123")
    recent = [{"id": "p9", "title": "Other", "project": "", "pomodoros": 0, "time_spent": 0,
               "status": "", "url": "u"}]
    results = [
        {"action": "created", "id": "new-page", "title": "Brand New", "url": "u",
         "pomodoros": 1, "time_spent": 25, "status": "In progress"},
        {"action": "updated", "id": "new-page", "title": "Brand New", "url": "u",
         "pomodoros": 2, "time_spent": 50, "status": None},
    ]
    with patch("notion_pomodoro.cli.load_config", return_value=cfg), \
         patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks", return_value=recent), \
         patch("notion_pomodoro.cli.NotionLogger.find_task_by_title", return_value=None), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", side_effect=results) as record, \
         patch("notion_pomodoro.cli.PomodoroTimer.run",
               return_value=TimerResult(completed=True, elapsed_seconds=1500, total_seconds=1500)), \
         patch("notion_pomodoro.cli.notify_session_end"):
        # picker: type new name -> "2" create; done? n; [break]; Enter keep; done? n; [break]; q
        result = runner.invoke(app, ["start"], input="Brand New\n2\nn\n\nn\nq\n")

    assert result.exit_code == 0, result.output
    first, second = record.call_args_list
    assert first.kwargs["page_id"] is None and first.kwargs["task_name"] == "Brand New"
    assert second.kwargs["page_id"] == "new-page"
    assert "2 pomodoros" in result.output


def test_done_task_is_not_offered_as_keep_option():
    cfg = Config(api_key="secret_test_12345678", database_id="db123")
    recent = [{"id": "p1", "title": "Ship it", "project": "", "pomodoros": 0, "time_spent": 0,
               "status": "", "url": "u"}]
    res = {"action": "updated", "id": "p1", "title": "Ship it", "url": "u",
           "pomodoros": 1, "time_spent": 25, "status": "Done"}
    with patch("notion_pomodoro.cli.load_config", return_value=cfg), \
         patch("notion_pomodoro.cli.NotionLogger.fetch_recent_tasks", return_value=recent), \
         patch("notion_pomodoro.cli.NotionLogger.record_or_increment_task", return_value=res), \
         patch("notion_pomodoro.cli.PomodoroTimer.run",
               return_value=TimerResult(completed=True, elapsed_seconds=1500, total_seconds=1500)), \
         patch("notion_pomodoro.cli.notify_session_end"):
        # pick 1; done? y; [break]; picker: q
        result = runner.invoke(app, ["start"], input="1\ny\nq\n")
    assert result.exit_code == 0, result.output
    assert "keep 'Ship it'" not in result.output


def test_zero_long_break_interval_rejected():
    result = runner.invoke(app, ["start", "--no-log", "-e", "0"])
    assert result.exit_code != 0
