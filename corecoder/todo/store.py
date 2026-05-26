"""Todo data model and persistent storage."""

import json
import os
import random
import string
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional


# --- Data model ---

@dataclass
class TodoItem:
    """A single todo task extracted from email or manually added."""
    id: str
    title: str
    description: str
    status: str = "pending"          # pending / completed / expired
    priority: str = "medium"         # high / medium / low
    due_date: Optional[str] = None   # ISO format, e.g. "2026-05-28T18:00:00"
    reminder_minutes: list[int] = field(default_factory=lambda: [60, 30, 10])
    reminded_at: list[str] = field(default_factory=list)
    source_email: Optional[str] = None      # e.g. "INBOX:12345"
    source_subject: Optional[str] = None
    source_from: Optional[str] = None
    email_date: Optional[str] = None        # 邮件发送日期(ISO)，LLM 推算 due_date 的基准
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now().isoformat()
        if not self.updated_at:
            self.updated_at = self.created_at

    def is_expired(self) -> bool:
        """Check if this task is past its due date."""
        if self.status != "pending" or not self.due_date:
            return False
        try:
            due = datetime.fromisoformat(self.due_date)
            return datetime.now() > due
        except (ValueError, TypeError):
            return False

    def expired_duration(self) -> str:
        """Return human-readable expired duration, e.g. '已过期 2天3小时'."""
        if not self.due_date:
            return "已过期"
        try:
            due = datetime.fromisoformat(self.due_date)
            delta = datetime.now() - due
            if delta.total_seconds() <= 0:
                return ""
            days = delta.days
            hours = delta.seconds // 3600
            parts = []
            if days > 0:
                parts.append(f"{days}天")
            if hours > 0:
                parts.append(f"{hours}小时")
            return f"已过期 {''.join(parts)}" if parts else "已过期"
        except (ValueError, TypeError):
            return "已过期"

    def remaining_duration(self) -> str:
        """Return human-readable remaining time, e.g. '2天3小时'."""
        if not self.due_date:
            return ""
        try:
            due = datetime.fromisoformat(self.due_date)
            delta = due - datetime.now()
            if delta.total_seconds() <= 0:
                return ""
            days = delta.days
            hours = delta.seconds // 3600
            minutes = (delta.seconds % 3600) // 60
            parts = []
            if days > 0:
                parts.append(f"{days}天")
            if hours > 0:
                parts.append(f"{hours}小时")
            if minutes > 0 and days == 0:
                parts.append(f"{minutes}分钟")
            return "".join(parts) if parts else "不到1分钟"
        except (ValueError, TypeError):
            return ""

    def should_remind(self) -> Optional[int]:
        """Check if a reminder should fire now.

        Returns the reminder_minutes value that should trigger, or None.
        """
        if self.status != "pending" or not self.due_date:
            return None
        try:
            due = datetime.fromisoformat(self.due_date)
            remaining_minutes = (due - datetime.now()).total_seconds() / 60
            for m in self.reminder_minutes:
                key = str(m)
                if remaining_minutes <= m and key not in self.reminded_at:
                    return m
            return None
        except (ValueError, TypeError):
            return None

    def mark_reminded(self, minutes: int):
        """Record that a reminder at the given minute threshold was triggered."""
        key = str(minutes)
        if key not in self.reminded_at:
            self.reminded_at.append(key)
            self.updated_at = datetime.now().isoformat()


def generate_todo_id() -> str:
    """Generate a unique todo ID like 'todo_1716624000_a3f2'."""
    ts = int(datetime.now().timestamp())
    rand = "".join(random.choices(string.hexdigits[:16], k=4))
    return f"todo_{ts}_{rand}"


# --- Persistent store ---

_DATA_DIR = Path.home() / ".corecoder"


def _ensure_dir():
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


class TodoStore:
    """Thread-safe JSON file store for todo items."""

    def __init__(self):
        self._lock = threading.Lock()
        self._todos: dict[str, TodoItem] = {}
        self._path = _DATA_DIR / "todos.json"
        self.load()

    def add(self, item: TodoItem) -> TodoItem:
        with self._lock:
            self._todos[item.id] = item
            self._save_unlocked()
        return item

    def get(self, todo_id: str) -> Optional[TodoItem]:
        with self._lock:
            return self._todos.get(todo_id)

    def list_todos(self, status: Optional[str] = None) -> list[TodoItem]:
        with self._lock:
            items = list(self._todos.values())
        if status:
            items = [t for t in items if t.status == status]
        # Sort: high priority first, then by due_date
        priority_order = {"high": 0, "medium": 1, "low": 2}
        items.sort(key=lambda t: (priority_order.get(t.priority, 1), t.due_date or ""))
        return items

    def update(self, todo_id: str, **kwargs) -> Optional[TodoItem]:
        with self._lock:
            item = self._todos.get(todo_id)
            if item is None:
                return None
            for k, v in kwargs.items():
                if hasattr(item, k):
                    setattr(item, k, v)
            item.updated_at = datetime.now().isoformat()
            self._save_unlocked()
        return item

    def delete(self, todo_id: str) -> bool:
        with self._lock:
            if todo_id in self._todos:
                del self._todos[todo_id]
                self._save_unlocked()
                return True
            return False

    def check_expired(self) -> list[TodoItem]:
        """Mark pending tasks as expired if past due. Returns newly expired items."""
        newly_expired = []
        with self._lock:
            for item in self._todos.values():
                if item.status == "pending" and item.is_expired():
                    item.status = "expired"
                    item.updated_at = datetime.now().isoformat()
                    newly_expired.append(item)
            if newly_expired:
                self._save_unlocked()
        return newly_expired

    def save(self):
        with self._lock:
            self._save_unlocked()

    def _save_unlocked(self):
        _ensure_dir()
        data = {tid: asdict(t) for tid, t in self._todos.items()}
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    def load(self):
        with self._lock:
            if not self._path.exists():
                self._todos = {}
                return
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._todos = {}
                for tid, d in data.items():
                    # Handle reminder_minutes may be stored as list of int or list of str
                    if "reminder_minutes" in d:
                        d["reminder_minutes"] = [int(x) for x in d["reminder_minutes"]]
                    self._todos[tid] = TodoItem(**d)
            except (json.JSONDecodeError, TypeError, ValueError):
                self._todos = {}


class ScannedUIDs:
    """Track which email UIDs have been scanned for task extraction."""

    def __init__(self):
        self._lock = threading.Lock()
        self._path = _DATA_DIR / "scanned_uids.json"
        self._uids: set[str] = set()
        self.load()

    def is_scanned(self, uid: str) -> bool:
        with self._lock:
            return uid in self._uids

    def mark_scanned(self, uid: str):
        with self._lock:
            self._uids.add(uid)
            self._save_unlocked()

    def mark_scanned_batch(self, uids: list[str]):
        with self._lock:
            self._uids.update(uids)
            self._save_unlocked()

    def _save_unlocked(self):
        _ensure_dir()
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self._uids), ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def load(self):
        with self._lock:
            if not self._path.exists():
                self._uids = set()
                return
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._uids = set(str(x) for x in data)
            except (json.JSONDecodeError, TypeError):
                self._uids = set()

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._uids)
