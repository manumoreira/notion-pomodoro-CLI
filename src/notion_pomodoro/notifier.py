"""Audio and system notification utilities for session completion."""

import os
import platform
import subprocess
import sys
from typing import Dict, List, Optional, Tuple


from rich.console import Console
from rich.markup import escape
from rich.panel import Panel


def ring_bell() -> None:
    """Emit an audio alert via terminal bell."""
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except Exception:
        pass


# AppleScript that reads its text from argv, so titles/messages are never parsed as code.
_MACOS_NOTIFY_SCRIPT = (
    "on run argv\n"
    "  display notification (item 2 of argv) with title (item 1 of argv) sound name (item 3 of argv)\n"
    "end run"
)

# PowerShell script that reads its text from environment variables, never from interpolation.
_WINDOWS_NOTIFY_SCRIPT = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
    "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$textNodes = $template.GetElementsByTagName('text'); "
    "$textNodes.Item(0).AppendChild($template.CreateTextNode($env:NOTION_POMODORO_TITLE)) > $null; "
    "$textNodes.Item(1).AppendChild($template.CreateTextNode($env:NOTION_POMODORO_MESSAGE)) > $null; "
    "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Notion Pomodoro').Show($toast);"
)


def _build_notification_command(
    current_os: str, title: str, message: str, sound_name: str
) -> Optional[Tuple[List[str], Optional[Dict[str, str]]]]:
    """
    Return (argv, env) for the platform's notifier, or None if unsupported.

    Title and message can contain text from Notion (shared workspaces), so they are
    passed as separate arguments / environment variables and never spliced into a script.
    """
    if current_os == "darwin":
        return ["osascript", "-e", _MACOS_NOTIFY_SCRIPT, title, message, sound_name], None
    if current_os == "linux":
        # "--" stops option parsing, so a title starting with "-" isn't read as a flag.
        return ["notify-send", "--", title, message], None
    if current_os == "windows":
        env = {**os.environ, "NOTION_POMODORO_TITLE": title, "NOTION_POMODORO_MESSAGE": message}
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_NOTIFY_SCRIPT], env
    return None


def send_system_notification(title: str, message: str, sound_name: str = "Glass") -> bool:
    """
    Send a native desktop notification.

    Supports:
      - macOS (via AppleScript osascript)
      - Linux (via notify-send if installed)
      - Windows (via PowerShell toast)
    """
    command = _build_notification_command(platform.system().lower(), title, message, sound_name)
    if command is None:
        return False
    argv, env = command
    try:
        subprocess.run(argv, env=env, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def notify_session_end(
    session_type: str,
    task_name: Optional[str] = None,
    console: Optional[Console] = None,
    os_notify: bool = False,
) -> None:
    """Notify user of session completion via terminal bell and visual banner."""
    ring_bell()

    c = console or Console()

    if session_type.lower() == "work":
        title = "🍅 Pomodoro Completed!"
        if task_name:
            msg = f"Finished focus block on: [bold]{escape(task_name)}[/bold]. Time for a break!"
            plain_msg = f"Finished focus block on: {task_name}. Time for a break!"
        else:
            msg = plain_msg = "Focus session completed. Time for a break!"
        border_style = "green"
        sound = "Hero"
    elif session_type.lower() == "short_break":
        title = "☕ Short Break Ended!"
        msg = plain_msg = "Break is over. Ready to start your next focus session?"
        border_style = "cyan"
        sound = "Glass"
    else:  # Long break
        title = "🌴 Long Break Ended!"
        msg = plain_msg = "Fully recharged? Let's dive back into focus!"
        border_style = "magenta"
        sound = "Ping"

    c.print(
        Panel(
            f"[bold {border_style}]🔔 {title}[/bold {border_style}]\n{msg}",
            border_style=border_style,
            padding=(0, 2),
        )
    )

    if os_notify:
        send_system_notification(title, plain_msg, sound_name=sound)
