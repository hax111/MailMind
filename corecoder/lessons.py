"""Lessons log - error-driven rule evolution.

Based on Mitchell Hashimoto's practice: every rule in AGENTS.md corresponds
to a past agent failure case. This module provides persistent storage and
management for such learned rules.
"""

import json
import os
from datetime import datetime

LESSONS_PATH = os.path.expanduser("~/.corecoder/lessons.json")


def load_lessons() -> list[str]:
    """Load all lesson rules as a list of strings."""
    if not os.path.exists(LESSONS_PATH):
        return []
    try:
        with open(LESSONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [item["rule"] for item in data]
    except (json.JSONDecodeError, KeyError):
        return []


def add_lesson(rule: str, source: str = "manual") -> None:
    """Add a new lesson rule.

    Args:
        rule: The rule text to add.
        source: One of "manual", "auto_detect", "user_report".
    """
    if not os.path.exists(LESSONS_PATH):
        data = []
    else:
        try:
            with open(LESSONS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError:
            data = []

    # Deduplicate
    if any(item["rule"] == rule for item in data):
        return

    data.append({
        "rule": rule,
        "source": source,
        "created_at": datetime.now().isoformat(),
    })

    os.makedirs(os.path.dirname(LESSONS_PATH), exist_ok=True)
    with open(LESSONS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def remove_lesson(rule: str) -> bool:
    """Remove a lesson rule by exact match. Returns True if removed."""
    if not os.path.exists(LESSONS_PATH):
        return False
    try:
        with open(LESSONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        return False

    original_len = len(data)
    data = [item for item in data if item["rule"] != rule]
    if len(data) == original_len:
        return False

    with open(LESSONS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return True


def list_lessons() -> list[dict]:
    """List all lessons with full metadata (rule, source, created_at)."""
    if not os.path.exists(LESSONS_PATH):
        return []
    try:
        with open(LESSONS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return []
