"""Command line interface for Notion Pomodoro CLI using Typer and Rich."""

import sys
from datetime import datetime, timezone
from typing import Optional
import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from notion_pomodoro import __version__
from notion_pomodoro.config import load_config, save_config, clean_database_id
from notion_pomodoro.notifier import notify_session_end
from notion_pomodoro.notion import NotionError, NotionLogger
from notion_pomodoro.pending import PendingSession, PendingStore
from notion_pomodoro.timer import PomodoroTimer

app = typer.Typer(
    name="pomodoro",
    help="🍅 Lightweight CLI Pomodoro timer with automatic Notion database logging.",
    add_completion=False,
    no_args_is_help=False,
)
console = Console()


def version_callback(value: bool):
    if value:
        console.print(f"[bold green]notion-pomodoro-cli[/bold green] version [cyan]{__version__}[/cyan]")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main_callback(
    ctx: typer.Context,
    version: Optional[bool] = typer.Option(
        None, "--version", "-v", callback=version_callback, is_eager=True, help="Show version and exit."
    ),
):
    """Notion Pomodoro CLI - Focus timer with automatic Notion logging."""
    if ctx.invoked_subcommand is None:
        # Default action when invoked without subcommands: show help or start
        console.print(
            Panel(
                "[bold green]🍅 Notion Pomodoro CLI[/bold green]\n"
                "[dim]Run [bold]pomodoro start[/bold] to begin a focus session, "
                "or [bold]pomodoro init[/bold] to configure your Notion database.[/dim]",
                border_style="green",
            )
        )
        # Print help guidance
        console.print(ctx.get_help())


@app.command(name="init")
@app.command(name="config")
def configure_cmd(
    api_key: Optional[str] = typer.Option(None, "--api-key", "-k", help="Notion Integration Token (secret_...)"),
    database_id: Optional[str] = typer.Option(None, "--database-id", "-d", help="Notion Database ID or URL"),
    work_min: Optional[int] = typer.Option(None, "--work", "-w", help="Default work duration in minutes"),
    short_break_min: Optional[int] = typer.Option(None, "--short-break", "-s", help="Default short break minutes"),
    long_break_min: Optional[int] = typer.Option(None, "--long-break", "-l", help="Default long break minutes"),
    cycles: Optional[int] = typer.Option(None, "--cycles", "-c", min=1, help="Default number of cycles per session"),
    long_break_every: Optional[int] = typer.Option(None, "--long-break-every", "-e", min=1, help="Take a long break after every N cycles"),
    use_global: bool = typer.Option(False, "--global", "-g", help="Save to global config ~/.config/notion-pomodoro/.env"),
):
    """Setup and validate Notion credentials and default timer durations."""
    run_setup(
        api_key=api_key,
        database_id=database_id,
        work_min=work_min,
        short_break_min=short_break_min,
        long_break_min=long_break_min,
        cycles=cycles,
        long_break_every=long_break_every,
        use_global=use_global,
    )


def run_setup(
    api_key: Optional[str] = None,
    database_id: Optional[str] = None,
    work_min: Optional[int] = None,
    short_break_min: Optional[int] = None,
    long_break_min: Optional[int] = None,
    cycles: Optional[int] = None,
    long_break_every: Optional[int] = None,
    use_global: bool = False,
) -> None:
    """
    Interactive setup flow shared by `pomodoro init` and the first-run prompt in `start`.

    Kept separate from the Typer command because calling a Typer command function
    directly passes its `typer.Option(...)` defaults (OptionInfo objects) instead of None.
    """
    console.print(
        Panel(
            "[bold cyan]⚙️ Notion Pomodoro Configuration Setup[/bold cyan]\n"
            "[dim]Connect your Notion workspace and database to enable automatic session logging.[/dim]",
            border_style="cyan",
        )
    )

    curr_cfg = load_config()

    if not api_key:
        default_prompt = f" [{curr_cfg.api_key[:8]}...]" if curr_cfg.api_key else ""
        api_key = Prompt.ask(
            f"Enter your [bold]Notion API Key[/bold] (starts with secret_ or ntn_){default_prompt}",
            default=curr_cfg.api_key or "",
            password=True,
        )

    if not database_id:
        default_db = f" [{curr_cfg.database_id}]" if curr_cfg.database_id else ""
        database_id = Prompt.ask(
            f"Enter your [bold]Notion Database ID[/bold] (or full Database URL){default_db}",
            default=curr_cfg.database_id or "",
        )

    clean_db = clean_database_id(database_id)
    work = work_min or curr_cfg.work_minutes
    s_break = short_break_min or curr_cfg.short_break_minutes
    l_break = long_break_min or curr_cfg.long_break_minutes
    n_cycles = cycles or curr_cfg.cycles
    n_long_every = long_break_every or curr_cfg.long_break_every

    console.print("\n[yellow]⏳ Validating credentials with Notion API...[/yellow]")
    logger = NotionLogger(api_key=api_key, database_id=clean_db)
    is_valid, msg, meta = logger.validate_connection()

    if not is_valid:
        console.print(f"\n[bold red]✗ Validation Failed:[/bold red] {escape(msg)}\n")
        raise typer.Exit(code=1)

    console.print(f"[bold green]✓ {escape(msg)}[/bold green]")
    if "properties" in meta:
        props_list = ", ".join([f"[cyan]{escape(k)}[/cyan] ({v})" for k, v in meta["properties"].items()])
        console.print(f"[dim]Detected Database Columns:[/dim] {props_list}")

    # Save to file
    saved_path = save_config(
        api_key=api_key,
        database_id=clean_db,
        work_minutes=work,
        short_break_minutes=s_break,
        long_break_minutes=l_break,
        cycles=n_cycles,
        long_break_every=n_long_every,
        use_global=use_global,
    )

    console.print(
        Panel(
            f"[bold green]✓ Configuration successfully saved to:[/bold green]\n"
            f"[cyan]{escape(str(saved_path.resolve()))}[/cyan]\n\n"
            f"• Work Duration: [bold]{work} min[/bold]\n"
            f"• Short Break: [bold]{s_break} min[/bold]\n"
            f"• Long Break: [bold]{l_break} min[/bold]\n"
            f"• Cycles per Session: [bold]{n_cycles}[/bold]\n"
            f"• Long Break Every: [bold]{n_long_every} cycles[/bold]\n\n"
            f"[bold]You are all set![/bold] Run [bold green]pomodoro start[/bold green] to begin.",
            title="Setup Complete",
            border_style="green",
        )
    )


def _handle_unmatched_task(
    task_input: str,
    recent_tasks: list,
    notion_logger: NotionLogger,
    console: Console,
) -> tuple[Optional[str], Optional[str], bool, bool, bool]:
    """
    Handle task input when it doesn't match a direct number choice in recent_tasks.
    Checks Notion for an existing task with that title.
    If not found, prompts user with options:
      1: Pick an existing task from Notion
      2: Create as a new task in Notion
      3: Continue untracked (local only, do not log to Notion)
      q: Cancel session

    Returns:
        (task_name, page_id, is_untracked, is_cancelled, retry_selection)
    """
    clean_input = task_input.strip()
    if not clean_input:
        return None, None, False, False, True

    # 1. Check if name matches any recent task case-insensitively
    for t in recent_tasks:
        if t["title"].strip().lower() == clean_input.lower():
            console.print(f"[bold green]✓ Found task in Notion:[/bold green] [bold]{escape(t['title'])}[/bold]")
            return t["title"], t["id"], False, False, False

    # 2. Query Notion by exact title
    try:
        with console.status(f"[cyan]Searching Notion for '{escape(clean_input)}'...[/cyan]"):
            found = notion_logger.find_task_by_title(clean_input)
    except NotionError as e:
        # Can't verify right now: defer matching to logging time, which re-checks
        # by exact title and fails loudly (never duplicates) if Notion is still down.
        console.print(
            f"[yellow]⚠️  {escape(str(e))}[/yellow]\n"
            f"[dim]Continuing with '{escape(clean_input)}'; it will be matched by exact title "
            f"(or created) when the session is logged.[/dim]\n"
        )
        return clean_input, None, False, False, False

    if found:
        console.print(f"[bold green]✓ Found task in Notion:[/bold green] [bold]{escape(found['title'])}[/bold]")
        return found["title"], found["id"], False, False, False

    # 3. Not found in Notion -> Offer Medium options
    console.print(
        Panel(
            f"[bold yellow]⚠️  Task '[bold white]{escape(clean_input)}[/bold white]' was not found in your Notion database.[/bold yellow]\n\n"
            f"Please choose how you would like to proceed:\n"
            f"  [bold cyan]1[/bold cyan] - Pick an existing task from Notion\n"
            f"  [bold cyan]2[/bold cyan] - Create '[bold]{escape(clean_input)}[/bold]' as a new task in Notion\n"
            f"  [bold cyan]3[/bold cyan] - Continue timer untracked (local only, do not log to Notion)\n"
            f"  [bold red]q[/bold red] - Cancel session",
            title="Task Not Found in Notion",
            border_style="yellow",
        )
    )

    action = Prompt.ask(
        "Choose an option",
        choices=["1", "2", "3", "q"],
        default="1"
    )

    if action == "1":
        return None, None, False, False, True
    elif action == "2":
        console.print(f"[cyan]ℹ Will create '[bold]{escape(clean_input)}[/bold]' in Notion when session completes.[/cyan]\n")
        return clean_input, None, False, False, False
    elif action == "3":
        console.print(f"[yellow]ℹ Running timer locally. This session will NOT be tracked in Notion.[/yellow]\n")
        return clean_input, None, True, False, False
    else:  # "q"
        return None, None, False, True, False


def _fetch_tasks_or_warn(notion_logger: NotionLogger, limit: int = 10) -> list:
    """Fetch recent tasks; on failure print a warning and return an empty list."""
    try:
        with console.status("[cyan]Fetching active tasks from Notion...[/cyan]"):
            return notion_logger.fetch_recent_tasks(limit=limit)
    except NotionError as e:
        console.print(
            f"[yellow]⚠️  {escape(str(e))}[/yellow]\n"
            "[dim]You can still type a task name; it will be matched by exact title "
            "(or created) when the session is logged.[/dim]"
        )
        return []


def _queue_failed_session(session: PendingSession, error: Exception) -> None:
    """Keep a session whose Notion update failed, so it can be retried later."""
    session.last_error = str(error)
    store = PendingStore()
    try:
        store.add(session)
    except OSError as write_err:
        console.print(
            f"[bold red]✗ Failed to update Notion:[/bold red] {escape(str(error))}\n"
            f"[bold red]✗ Could not save the session locally either:[/bold red] {escape(str(write_err))}"
        )
        return
    console.print(
        Panel(
            f"[bold yellow]⚠️  Could not update Notion:[/bold yellow] {escape(str(error))}\n\n"
            f"Your session ([bold]{escape(session.task_name)}[/bold], +{session.duration_minutes}m) was saved locally "
            f"and will be retried the next time you run [bold]pomodoro start[/bold] or [bold]pomodoro log[/bold].\n"
            f"To retry now, run [bold cyan]pomodoro sync[/bold cyan].\n"
            f"[dim]{escape(str(store.path))}[/dim]",
            border_style="yellow",
        )
    )


def _sync_pending(logger: NotionLogger, quiet_if_empty: bool = True) -> None:
    """Retry sessions queued after earlier Notion failures and report the outcome."""
    store = PendingStore()
    pending = store.list()
    if not pending:
        if not quiet_if_empty:
            console.print("[green]✓ No pending sessions: everything is in Notion.[/green]")
        return

    with console.status(f"[cyan]Syncing {len(pending)} pending session(s) to Notion...[/cyan]"):
        synced, failed = store.sync(logger)

    for entry, res in synced:
        console.print(
            f"[green]✓ Synced pending session:[/green] [bold]{escape(res.get('title', entry.task_name))}[/bold] "
            f"(+{entry.duration_minutes}m, 🍅 {res['pomodoros']})"
        )
    if failed:
        console.print(
            f"[yellow]⚠️  {len(failed)} session(s) still pending; latest error: "
            f"{escape(failed[-1].last_error)}[/yellow]\n"
            "[dim]Run [bold]pomodoro sync --list[/bold] to inspect them.[/dim]"
        )


@app.command(name="start")
@app.command(name="work")
def start_cmd(
    task: Optional[str] = typer.Option(None, "--task", "-t", help="Task name or focus description"),
    tag: Optional[str] = typer.Option(None, "--tag", "-g", help="Project / Client category"),
    work_min: Optional[int] = typer.Option(None, "--work", "-w", help="Work session duration in minutes"),
    short_break_min: Optional[int] = typer.Option(None, "--short-break", "-s", help="Short break duration in minutes"),
    long_break_min: Optional[int] = typer.Option(None, "--long-break", "-l", help="Long break duration in minutes"),
    cycles: Optional[int] = typer.Option(None, "--cycles", "-c", min=1, help="Number of Pomodoro cycles to run"),
    long_break_every: Optional[int] = typer.Option(None, "--long-break-every", "-e", min=1, help="Take a long break after every N cycles"),
    auto_break: bool = typer.Option(True, "--auto-break/--prompt-break", help="Automatically transition into break timers"),
    no_log: bool = typer.Option(False, "--no-log", help="Do not log completed sessions to Notion"),
    silent: bool = typer.Option(False, "--silent", help="Disable audio and terminal notifications"),
    os_notify: bool = typer.Option(False, "--os-notify", help="Also push desktop/OS notifications (disabled by default)"),
):
    """Start a Pomodoro focus session with visual timer and automatic Notion task incrementing."""
    cfg = load_config()
    work_duration = work_min or cfg.work_minutes
    s_break_duration = short_break_min or cfg.short_break_minutes
    l_break_duration = long_break_min or cfg.long_break_minutes
    total_cycles = cycles or cfg.cycles
    long_every = long_break_every or cfg.long_break_every

    if not no_log and not cfg.is_configured:
        console.print(
            "[yellow]⚠️  Notion credentials are not configured yet.[/yellow]\n"
            "Run [bold cyan]pomodoro init[/bold cyan] to connect your Notion database, "
            "or use [bold]--no-log[/bold] to run offline.\n"
        )
        if Confirm.ask("Would you like to configure Notion now?", default=True):
            run_setup()
            cfg = load_config()
        else:
            console.print("[dim]Continuing session without Notion logging...[/dim]\n")
            no_log = True

    timer = PomodoroTimer(console=console)
    current_task = task
    current_tag = tag
    current_page_id: Optional[str] = None
    notion_logger: Optional[NotionLogger] = None
    task_untracked = False

    if not no_log and cfg.is_configured:
        notion_logger = NotionLogger(api_key=cfg.api_key, database_id=cfg.database_id)
        _sync_pending(notion_logger)

    # Validate command line --task if provided and Notion is connected
    if current_task and notion_logger and not no_log:
        recent_tasks = _fetch_tasks_or_warn(notion_logger)
        t_name, p_id, untracked, cancelled, retry = _handle_unmatched_task(
            task_input=current_task,
            recent_tasks=recent_tasks,
            notion_logger=notion_logger,
            console=console,
        )
        if cancelled:
            console.print("[red]Focus session aborted.[/red]")
            raise typer.Exit(code=0)
        if retry:
            current_task = None
        else:
            current_task = t_name
            current_page_id = p_id
            task_untracked = untracked

    for cycle in range(1, total_cycles + 1):
        cycle_untracked = task_untracked
        if not current_task:
            # Interactive task selection from Notion
            if notion_logger and not no_log:
                while True:
                    recent_tasks = _fetch_tasks_or_warn(notion_logger)

                    if recent_tasks:
                        table = Table(title="Select an active task from Notion or enter a task name", border_style="cyan")
                        table.add_column("#", justify="center", style="bold cyan", width=4)
                        table.add_column("Task", style="bold white")
                        table.add_column("Project / Client", style="magenta")
                        table.add_column("🍅", justify="center", style="green")
                        table.add_column("Time", justify="right", style="yellow")
                        table.add_column("Status", style="blue")

                        for idx, t in enumerate(recent_tasks, 1):
                            poms_str = str(t['pomodoros']) if t['pomodoros'] else "-"
                            time_str = f"{t['time_spent']}m" if t['time_spent'] else "-"
                            table.add_row(
                                str(idx),
                                escape(t["title"]),
                                escape(t["project"]) or "[dim]-[/dim]",
                                poms_str,
                                time_str,
                                escape(t["status"]) or "[dim]-[/dim]"
                            )

                        console.print(table)
                        user_input = Prompt.ask(
                            f"[bold green]🍅 Cycle {cycle}/{total_cycles}[/bold green] - Select number [1-{len(recent_tasks)}] or enter task name",
                            default="1"
                        ).strip()

                        if user_input.isdigit() and 1 <= int(user_input) <= len(recent_tasks):
                            selected = recent_tasks[int(user_input) - 1]
                            current_task = selected["title"]
                            current_page_id = selected["id"]
                            cycle_untracked = False
                            break
                        else:
                            t_name, p_id, untracked, cancelled, retry = _handle_unmatched_task(
                                task_input=user_input,
                                recent_tasks=recent_tasks,
                                notion_logger=notion_logger,
                                console=console,
                            )
                            if cancelled:
                                console.print("[red]Focus session aborted.[/red]")
                                raise typer.Exit(code=0)
                            if retry:
                                continue
                            current_task = t_name
                            current_page_id = p_id
                            cycle_untracked = untracked
                            break
                    else:
                        current_task = Prompt.ask(
                            f"[bold green]🍅 Cycle {cycle}/{total_cycles}[/bold green] - What are you focusing on?",
                            default="Deep Work",
                        )
                        current_page_id = None
                        break
            else:
                current_task = Prompt.ask(
                    f"[bold green]🍅 Cycle {cycle}/{total_cycles}[/bold green] - What are you focusing on?",
                    default="Deep Work",
                )

        console.print(f"\n[bold green]▶ Starting Pomodoro Cycle {cycle}/{total_cycles} on '[bold]{escape(current_task)}[/bold]'[/bold green]")
        started_at = datetime.now(timezone.utc)

        # Run Work Timer
        result = timer.run(
            duration_minutes=work_duration,
            session_type="Work",
            task_name=current_task,
            cycle_num=cycle,
            total_cycles=total_cycles,
        )

        completed_at = datetime.now(timezone.utc)

        if not silent and result.completed:
            notify_session_end("work", task_name=current_task, console=console, os_notify=os_notify)

        if result.action == "cancelled":
            console.print("[red]Focus session aborted.[/red]")
            break

        # Log / Increment in Notion
        if result.completed and not no_log and not cycle_untracked and notion_logger:
            actual_duration = result.elapsed_minutes if result.interrupted else work_duration
            if actual_duration <= 0:
                actual_duration = 1

            # Check if task was completed
            is_done = Confirm.ask(f"Did you finish '{escape(current_task)}'? (Mark status as Done in Notion)", default=False)

            with console.status("[cyan]Updating task in Notion database...[/cyan]"):
                try:
                    res = notion_logger.record_or_increment_task(
                        task_name=current_task,
                        page_id=current_page_id,
                        duration_minutes=actual_duration,
                        pomodoros_count=1,
                        project_client=current_tag,
                        mark_completed=is_done,
                        completed_at=completed_at
                    )
                    action_str = "Created new task" if res["action"] == "created" else "Updated task"
                    console.print(
                        Panel(
                            f"[bold green]✓ {action_str} in Notion![/bold green]\n\n"
                            f"• Task: [bold]{escape(res.get('title', current_task))}[/bold]\n"
                            f"• Total Pomodoros: [bold green]🍅 {res['pomodoros']}[/bold green] (+1)\n"
                            f"• Total Time Spent: [bold yellow]{res['time_spent']} min[/bold yellow] (+{actual_duration}m)\n"
                            f"• Status: [bold]{escape(res.get('status') or 'unchanged')}[/bold]\n"
                            f"• Link: [link={res['url']}]{res['url']}[/link]",
                            border_style="green",
                        )
                    )
                except NotionError as e:
                    _queue_failed_session(
                        PendingSession(
                            task_name=current_task,
                            page_id=current_page_id,
                            duration_minutes=actual_duration,
                            pomodoros_count=1,
                            project_client=current_tag,
                            mark_completed=is_done,
                            completed_at=completed_at.isoformat(),
                        ),
                        e,
                    )
        elif result.completed and cycle_untracked:
            console.print("[dim]ℹ Session untracked: skipped Notion logging.[/dim]")

        # Break handling: a long break closes every `long_every` cycles (including the
        # final cycle, so default sessions end with one); the final cycle gets no short break.
        is_last_cycle = cycle == total_cycles
        is_long_break = cycle % long_every == 0
        if not is_last_cycle or is_long_break:
            break_duration = l_break_duration if is_long_break else s_break_duration
            break_type = "Long Break" if is_long_break else "Short Break"

            if not auto_break:
                should_break = Confirm.ask(
                    f"\nReady for {break_type} ({break_duration} min)?",
                    default=True,
                )
                if not should_break:
                    console.print("[dim]Skipping break...[/dim]")
                    continue

            console.print(f"\n[bold cyan]☕ Starting {break_type} ({break_duration} min)...[/bold cyan]")
            break_res = timer.run(
                duration_minutes=break_duration,
                session_type="Long Break" if is_long_break else "Short Break",
                cycle_num=cycle,
                total_cycles=total_cycles,
            )

            if not silent and break_res.completed:
                notify_session_end("long_break" if is_long_break else "short_break", console=console, os_notify=os_notify)

            if break_res.action == "cancelled":
                console.print("[red]Session loop cancelled.[/red]")
                break

            # Prompt for next cycle if not continuous
            if not auto_break and not is_last_cycle:
                ready = Confirm.ask(
                    f"\nReady to begin Cycle {cycle + 1}/{total_cycles}?",
                    default=True,
                )
                if not ready:
                    console.print("[yellow]Pomodoro session ended early.[/yellow]")
                    break

            # Clear task selection for next cycle
            current_task = None
            current_page_id = None
            task_untracked = False

    console.print(
        Panel(
            f"[bold green]🎉 Great job! Completed {total_cycles} Pomodoro cycle(s).[/bold green]\n"
            f"[dim]Time to rest and celebrate your progress![/dim]",
            border_style="green",
        )
    )


@app.command(name="tasks")
@app.command(name="list")
def tasks_cmd(
    limit: int = typer.Option(15, "--limit", "-n", help="Number of tasks to list"),
):
    """List recent tasks from your Notion database with Pomodoros and Time Spent."""
    cfg = load_config()
    if not cfg.is_configured:
        console.print("[bold red]✗ Notion is not configured.[/bold red] Run [cyan]pomodoro init[/cyan] first.")
        raise typer.Exit(code=1)

    logger = NotionLogger(api_key=cfg.api_key, database_id=cfg.database_id)
    try:
        with console.status("[cyan]Fetching tasks from Notion...[/cyan]"):
            tasks = logger.fetch_recent_tasks(limit=limit)
    except NotionError as e:
        console.print(f"[bold red]✗ {escape(str(e))}[/bold red]")
        raise typer.Exit(code=1)

    if not tasks:
        console.print("[yellow]No tasks found in the database.[/yellow]")
        return

    table = Table(title=f"Recent Notion Tasks ({len(tasks)})", border_style="cyan")
    table.add_column("Task", style="bold white")
    table.add_column("Project / Client", style="magenta")
    table.add_column("🍅 Poms", justify="center", style="green")
    table.add_column("Time Spent", justify="right", style="yellow")
    table.add_column("Status", style="blue")

    for t in tasks:
        poms_str = f"🍅 {t['pomodoros']}" if t['pomodoros'] else "-"
        time_str = f"{t['time_spent']}m" if t['time_spent'] else "-"
        table.add_row(
            f"[link={t['url']}]{escape(t['title'])}[/link]",
            escape(t["project"]) or "[dim]-[/dim]",
            poms_str,
            time_str,
            escape(t["status"]) or "[dim]-[/dim]"
        )

    console.print(table)


@app.command(name="break")
def break_cmd(
    minutes: Optional[int] = typer.Option(None, "--minutes", "-m", help="Break duration in minutes"),
    long_break: bool = typer.Option(False, "--long", "-l", help="Run long break duration"),
    silent: bool = typer.Option(False, "--silent", help="Disable audio and terminal notifications"),
    os_notify: bool = typer.Option(False, "--os-notify", help="Also push desktop/OS notifications (disabled by default)"),
):
    """Run an independent break countdown timer."""
    cfg = load_config()
    if minutes is not None:
        duration = minutes
        b_type = "Break"
    elif long_break:
        duration = cfg.long_break_minutes
        b_type = "Long Break"
    else:
        duration = cfg.short_break_minutes
        b_type = "Short Break"

    console.print(f"\n[bold cyan]☕ Starting {b_type} ({duration} min)...[/bold cyan]")
    timer = PomodoroTimer(console=console)
    result = timer.run(duration_minutes=duration, session_type=b_type)

    if not silent and result.completed:
        notify_session_end("long_break" if long_break else "short_break", console=console, os_notify=os_notify)

    if result.completed:
        console.print(f"[bold green]✓ {b_type} finished! Feeling refreshed?[/bold green]")


@app.command(name="log")
def log_cmd(
    task: str = typer.Option(..., "--task", "-t", prompt="Task Name", help="Name of task to log/increment"),
    duration: int = typer.Option(25, "--duration", "-d", help="Duration in minutes to add"),
    pomodoros: int = typer.Option(1, "--pomodoros", "-p", help="Number of Pomodoros to add"),
    tag: Optional[str] = typer.Option(None, "--tag", "-g", help="Project / Client category"),
    status: Optional[str] = typer.Option(None, "--status", help="Set task status; must be an existing option of the status column (e.g. In Progress)"),
    done: bool = typer.Option(False, "--done", help="Mark task status as Done / Completed"),
):
    """Directly log or increment Pomodoros on a task in your Notion database."""
    cfg = load_config()
    if not cfg.is_configured:
        console.print("[bold red]✗ Notion is not configured.[/bold red] Run [cyan]pomodoro init[/cyan] first.")
        raise typer.Exit(code=1)

    logger = NotionLogger(api_key=cfg.api_key, database_id=cfg.database_id)
    _sync_pending(logger)
    completed_at = datetime.now(timezone.utc)
    with console.status("[cyan]Saving progress to Notion...[/cyan]"):
        try:
            res = logger.record_or_increment_task(
                task_name=task,
                duration_minutes=duration,
                pomodoros_count=pomodoros,
                project_client=tag,
                status=status,
                mark_completed=done,
                completed_at=completed_at,
            )
            action_str = "Created new task" if res["action"] == "created" else "Updated task"
            console.print(
                Panel(
                    f"[bold green]✓ {action_str} in Notion![/bold green]\n\n"
                    f"• Task: [bold]{escape(res.get('title', task))}[/bold]\n"
                    f"• Total Pomodoros: [bold green]🍅 {res['pomodoros']}[/bold green] (+{pomodoros})\n"
                    f"• Total Time Spent: [bold yellow]{res['time_spent']} min[/bold yellow] (+{duration}m)\n"
                    f"• Status: [bold]{escape(res.get('status') or 'unchanged')}[/bold]\n"
                    + (f"• Project/Client: [bold]{escape(tag)}[/bold]\n" if tag and res.get("project_updated") else "")
                    + (f"• Project/Client: [dim]unchanged (existing value kept)[/dim]\n"
                       if tag and not res.get("project_updated") and res["action"] == "updated" else "")
                    + f"• Link: [link={res['url']}]{res['url']}[/link]",
                    border_style="green",
                )
            )
        except NotionError as e:
            failure = e
        else:
            failure = None

    if failure is not None:
        _queue_failed_session(
            PendingSession(
                task_name=task,
                duration_minutes=duration,
                pomodoros_count=pomodoros,
                project_client=tag,
                status=status,
                mark_completed=done,
                completed_at=completed_at.isoformat(),
            ),
            failure,
        )
        raise typer.Exit(code=1)


@app.command(name="sync")
def sync_cmd(
    list_only: bool = typer.Option(False, "--list", help="Show pending sessions without retrying them"),
    discard: Optional[list[str]] = typer.Option(None, "--discard", help="Drop a pending session by ID (repeatable)"),
):
    """Retry sessions that could not be saved to Notion earlier."""
    store = PendingStore()

    if discard:
        removed = store.remove(discard)
        for session_id in removed:
            console.print(f"[yellow]Discarded pending session {escape(session_id)}.[/yellow]")
        for session_id in sorted(set(discard) - set(removed)):
            console.print(f"[red]No pending session with ID {escape(session_id)}.[/red]")
        if not list_only:
            return

    if list_only:
        pending = store.list()
        if not pending:
            console.print("[green]✓ No pending sessions.[/green]")
            return
        table = Table(title=f"Pending Sessions ({len(pending)})", border_style="yellow")
        table.add_column("ID", style="bold cyan")
        table.add_column("Task", style="bold white")
        table.add_column("Minutes", justify="right")
        table.add_column("Done?", justify="center")
        table.add_column("Completed At", style="dim")
        table.add_column("Tries", justify="right")
        table.add_column("Last Error", style="red")
        for e in pending:
            table.add_row(
                e.id, escape(e.task_name), str(e.duration_minutes), "✓" if e.mark_completed else "",
                escape((e.completed_at or e.queued_at)[:16].replace("T", " ")), str(e.attempts),
                escape(e.last_error),
            )
        console.print(table)
        return

    cfg = load_config()
    if not cfg.is_configured:
        console.print("[bold red]✗ Notion is not configured.[/bold red] Run [cyan]pomodoro init[/cyan] first.")
        raise typer.Exit(code=1)
    _sync_pending(NotionLogger(api_key=cfg.api_key, database_id=cfg.database_id), quiet_if_empty=False)
    if store.list():
        raise typer.Exit(code=1)


@app.command(name="schema")
@app.command(name="status")
def status_cmd():
    """Inspect current configuration and Notion database property mapping."""
    cfg = load_config()

    table = Table(title="Notion Pomodoro CLI Configuration", border_style="cyan")
    table.add_column("Setting", style="bold white")
    table.add_column("Value", style="cyan")

    table.add_row("Config File", escape(str(cfg.config_source)))
    table.add_row("Notion API Key", f"{cfg.api_key[:8]}... (configured)" if cfg.api_key else "[red]Not configured[/red]")
    table.add_row("Database ID", cfg.database_id or "[red]Not configured[/red]")
    table.add_row("Work Duration", f"{cfg.work_minutes} min")
    table.add_row("Short Break", f"{cfg.short_break_minutes} min")
    table.add_row("Long Break", f"{cfg.long_break_minutes} min")
    table.add_row("Cycles per Session", f"{cfg.cycles}")
    table.add_row("Long Break Every", f"{cfg.long_break_every} cycles")
    pending_count = len(PendingStore().list())
    table.add_row(
        "Pending Sessions",
        f"[yellow]{pending_count} (run pomodoro sync)[/yellow]" if pending_count else "0",
    )

    console.print(table)

    if not cfg.is_configured:
        console.print("\n[yellow]Run [bold]pomodoro init[/bold] to configure your Notion credentials.[/yellow]")
        return

    console.print("\n[yellow]⏳ Testing connection and querying database schema...[/yellow]")
    logger = NotionLogger(api_key=cfg.api_key, database_id=cfg.database_id)
    is_valid, msg, meta = logger.validate_connection()

    if not is_valid:
        console.print(f"[bold red]✗ Connection Error:[/bold red] {escape(msg)}")
        return

    console.print(f"[bold green]✓ {escape(msg)}[/bold green]\n")

    schema_table = Table(title=f"Database Columns for '{escape(str(meta.get('title')))}'", border_style="green")
    schema_table.add_column("Property Name", style="bold white")
    schema_table.add_column("Type", style="magenta")
    schema_table.add_column("CLI Role", style="green")

    mapping = logger._resolve_property_mapping(meta.get("raw_properties", {}))
    role_by_prop = {}
    for role, prop_info in mapping.items():
        if prop_info:
            role_by_prop[prop_info[0]] = role.replace("_", " ").title()

    for prop_name, prop_type in meta.get("properties", {}).items():
        role = role_by_prop.get(prop_name, "[dim]Ignored / Preserved[/dim]")
        schema_table.add_row(escape(prop_name), escape(str(prop_type)), role)

    console.print(schema_table)


def main():
    """Main entrypoint function."""
    app()


if __name__ == "__main__":
    main()
