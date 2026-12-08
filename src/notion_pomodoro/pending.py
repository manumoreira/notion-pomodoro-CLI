"""Local queue of sessions whose Notion update failed, so finished work is never lost.

Each failed write is appended as one JSON line to ~/.config/notion-pomodoro/pending.jsonl
(a single machine-wide file, regardless of the directory the CLI runs in) and replayed
later by `pomodoro sync` or automatically at the start of the next `pomodoro start` / `log`.
"""

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from notion_pomodoro.config import GLOBAL_CONFIG_DIR
from notion_pomodoro.notion import NotionError, NotionLogger

PENDING_FILE = GLOBAL_CONFIG_DIR / "pending.jsonl"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PendingSession:
    """The arguments of one record_or_increment_task call that has not reached Notion yet."""

    task_name: str
    duration_minutes: int
    pomodoros_count: int = 1
    page_id: Optional[str] = None
    project_client: Optional[str] = None
    status: Optional[str] = None
    mark_completed: bool = False
    completed_at: Optional[str] = None  # ISO 8601
    last_error: str = ""
    attempts: int = 1
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    queued_at: str = field(default_factory=_now_iso)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PendingSession":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def record_kwargs(self) -> Dict[str, Any]:
        """Keyword arguments for NotionLogger.record_or_increment_task."""
        return {
            "task_name": self.task_name,
            "duration_minutes": self.duration_minutes,
            "pomodoros_count": self.pomodoros_count,
            "page_id": self.page_id,
            "project_client": self.project_client,
            "status": self.status,
            "mark_completed": self.mark_completed,
            "completed_at": datetime.fromisoformat(self.completed_at) if self.completed_at else None,
        }


class PendingStore:
    """JSON-lines file of PendingSession entries. Unreadable lines are kept untouched."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else PENDING_FILE

    def _read(self) -> Tuple[List[PendingSession], List[str]]:
        entries: List[PendingSession] = []
        unreadable: List[str] = []
        if not self.path.exists():
            return entries, unreadable
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entries.append(PendingSession.from_dict(json.loads(line)))
            except (ValueError, TypeError):
                unreadable.append(line)
        return entries, unreadable

    def _write(self, entries: Iterable[PendingSession], unreadable: Iterable[str]) -> None:
        lines = [json.dumps(asdict(e), ensure_ascii=False) for e in entries] + list(unreadable)
        if not lines:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file and rename, so a crash never leaves a half-written queue.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".pending-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def list(self) -> List[PendingSession]:
        return self._read()[0]

    def add(self, session: PendingSession) -> PendingSession:
        entries, unreadable = self._read()
        self._write(entries + [session], unreadable)
        return session

    def remove(self, ids: Iterable[str]) -> List[str]:
        """Remove entries by id; return the ids that were actually removed."""
        wanted = set(ids)
        entries, unreadable = self._read()
        removed = [e.id for e in entries if e.id in wanted]
        self._write([e for e in entries if e.id not in wanted], unreadable)
        return removed

    def sync(self, logger: NotionLogger) -> Tuple[List[Tuple[PendingSession, Dict[str, Any]]], List[PendingSession]]:
        """
        Replay queued sessions oldest-first. Successful ones are removed; failed ones stay,
        with last_error and attempts updated. Returns (synced [(entry, result)], failed).
        """
        entries, _ = self._read()
        synced: List[Tuple[PendingSession, Dict[str, Any]]] = []
        remaining: List[PendingSession] = []
        for entry in entries:
            try:
                result = logger.record_or_increment_task(**entry.record_kwargs())
            except NotionError as e:
                entry.last_error = str(e)
                entry.attempts += 1
                remaining.append(entry)
            else:
                synced.append((entry, result))

        # Re-read before writing: another CLI process may have queued sessions meanwhile.
        processed = {e.id for e in entries}
        current, unreadable = self._read()
        added_meanwhile = [e for e in current if e.id not in processed]
        self._write(remaining + added_meanwhile, unreadable)
        return synced, remaining
