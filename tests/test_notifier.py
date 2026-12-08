"""Unit tests for notifier module."""

from unittest.mock import patch
import io
from rich.console import Console
from notion_pomodoro.notifier import ring_bell, notify_session_end


def test_ring_bell():
    with patch("sys.stdout.write") as mock_write, patch("sys.stdout.flush") as mock_flush:
        ring_bell()
        mock_write.assert_called_once_with("\a")
        mock_flush.assert_called_once()


def test_notify_session_end_terminal_only():
    out = io.StringIO()
    c = Console(file=out, color_system=None)

    with patch("notion_pomodoro.notifier.send_system_notification") as mock_os_notify:
        notify_session_end("work", task_name="Refactor API", console=c, os_notify=False)
        mock_os_notify.assert_not_called()

    rendered = out.getvalue()
    assert "Pomodoro Completed!" in rendered
    assert "Refactor API" in rendered


def test_notify_session_end_with_os_notify():
    out = io.StringIO()
    c = Console(file=out, color_system=None)

    with patch("notion_pomodoro.notifier.send_system_notification") as mock_os_notify:
        notify_session_end("short_break", console=c, os_notify=True)
        mock_os_notify.assert_called_once()
        args = mock_os_notify.call_args[0]
        assert "Short Break Ended!" in args[0]

    rendered = out.getvalue()
    assert "Short Break Ended!" in rendered


def test_notify_session_end_long_break():
    out = io.StringIO()
    c = Console(file=out, color_system=None)

    with patch("notion_pomodoro.notifier.send_system_notification") as mock_os_notify:
        notify_session_end("long_break", console=c, os_notify=False)
        mock_os_notify.assert_not_called()

    rendered = out.getvalue()
    assert "Long Break Ended!" in rendered


def test_notify_session_end_escapes_task_name_and_sends_plain_os_text():
    import io
    from unittest.mock import patch
    from rich.console import Console
    from notion_pomodoro.notifier import notify_session_end

    out = io.StringIO()
    with patch("notion_pomodoro.notifier.send_system_notification") as mock_send, \
         patch("notion_pomodoro.notifier.ring_bell"):
        notify_session_end("work", task_name="[/x] bug", console=Console(file=out, width=120), os_notify=True)
    assert "[/x] bug" in out.getvalue()
    msg = mock_send.call_args[0][1]
    assert "[bold]" not in msg and "[/x] bug" in msg


INJECTION_TITLE = '\\" & (do shell script "touch /tmp/x") -- $(whoami) `id` "; Remove-Item x; "'


def test_macos_notification_passes_text_as_arguments():
    """Task names must never be spliced into AppleScript source (issue #11)."""
    from notion_pomodoro.notifier import _build_notification_command, _MACOS_NOTIFY_SCRIPT

    argv, env = _build_notification_command("darwin", "Title", INJECTION_TITLE, "Glass")
    assert argv == ["osascript", "-e", _MACOS_NOTIFY_SCRIPT, "Title", INJECTION_TITLE, "Glass"]
    assert INJECTION_TITLE not in _MACOS_NOTIFY_SCRIPT


def test_windows_notification_passes_text_via_environment():
    from notion_pomodoro.notifier import _build_notification_command

    argv, env = _build_notification_command("windows", "Title", INJECTION_TITLE, "Glass")
    assert all(INJECTION_TITLE not in a for a in argv)
    assert env["NOTION_POMODORO_MESSAGE"] == INJECTION_TITLE
    assert env["NOTION_POMODORO_TITLE"] == "Title"


def test_linux_notification_stops_option_parsing():
    from notion_pomodoro.notifier import _build_notification_command

    argv, _ = _build_notification_command("linux", "--help", "msg", "Glass")
    assert argv == ["notify-send", "--", "--help", "msg"]


def test_macos_applescript_treats_injection_as_plain_text(tmp_path):
    """Run the real AppleScript (without displaying) to prove the payload is inert."""
    import platform, shutil, subprocess
    import pytest
    from notion_pomodoro.notifier import _MACOS_NOTIFY_SCRIPT

    if platform.system() != "Darwin" or not shutil.which("osascript"):
        pytest.skip("macOS only")
    marker = tmp_path / "pwned"
    ids = ",".join(str(ord(c)) for c in f"touch {marker}")
    payload = '\\" & (do shell script (character id {' + ids + '})) --'
    script = _MACOS_NOTIFY_SCRIPT.replace("display notification", "return").replace(
        " with title (item 1 of argv) sound name (item 3 of argv)", "")
    out = subprocess.run(["osascript", "-e", script, "T", payload, "Glass"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == payload
    assert not marker.exists()
