"""Scheduler — background daemon threads for email scanning and reminder checking."""

import time
import logging
import threading
from datetime import datetime

from .store import TodoStore
from .notifier import Notifier
from ..config import Config

logger = logging.getLogger(__name__)


class Scheduler:
    """Manage two daemon threads: email scan (30min) and reminder check (60s)."""

    def __init__(self, store: TodoStore, notifier: Notifier, config: Config):
        self._store = store
        self._notifier = notifier
        self._config = config
        self._running = False
        self._scan_thread: threading.Thread | None = None
        self._reminder_thread: threading.Thread | None = None
        self._scan_callback = None  # Set by cli.py to trigger TodoTool.scan

    def set_scan_callback(self, callback):
        """Set the callback function that performs an email scan via TodoTool.

        The callback is called with no arguments and should return a result string.
        """
        self._scan_callback = callback

    def start(self):
        """Start both daemon threads."""
        if self._running:
            return
        self._running = True

        self._scan_thread = threading.Thread(
            target=self._scan_loop, daemon=True, name="todo-scan"
        )
        self._reminder_thread = threading.Thread(
            target=self._reminder_loop, daemon=True, name="todo-reminder"
        )
        self._scan_thread.start()
        self._reminder_thread.start()
        logger.info("Todo Scheduler 已启动（扫描间隔30分钟，提醒检查间隔60秒）")

    def stop(self):
        """Signal both threads to stop."""
        self._running = False

    def _scan_loop(self):
        """Periodically scan emails for new tasks."""
        # First scan: wait 60s after startup to let the main agent initialize
        time.sleep(60)
        while self._running:
            try:
                if self._scan_callback:
                    logger.info("开始定时扫描邮件提取待办任务...")
                    result = self._scan_callback()
                    logger.info(f"邮件扫描完成: {result}")
                else:
                    logger.debug("扫描回调未设置，跳过本次扫描")
            except Exception as e:
                logger.warning(f"邮件扫描出错: {e}")

            # Sleep in small intervals so we can respond to stop() quickly
            for _ in range(180):  # 180 * 10s = 30min
                if not self._running:
                    return
                time.sleep(10)

    def _reminder_loop(self):
        """Periodically check for tasks that need reminders."""
        # Wait 30s before first check
        time.sleep(30)
        while self._running:
            try:
                self._check_reminders()
            except Exception as e:
                logger.warning(f"提醒检查出错: {e}")

            # Sleep in small intervals
            for _ in range(60):  # 60 * 1s = 60s
                if not self._running:
                    return
                time.sleep(1)

    def _check_reminders(self):
        """Check all pending tasks for due reminders and expired status."""
        # First, mark expired tasks
        newly_expired = self._store.check_expired()
        for item in newly_expired:
            self._notifier.notify(
                title=f"任务已过期: {item.title}",
                message=f"任务「{item.title}」已超过截止时间。\n\n"
                        f"截止时间：{item.due_date}\n"
                        f"来源：{item.source_subject or '未知'}",
                priority=item.priority,
            )

        # Check for due reminders
        pending = self._store.list_todos(status="pending")
        for item in pending:
            minutes = item.should_remind()
            if minutes is not None:
                remaining = item.remaining_duration()
                self._notifier.notify(
                    title=f"待办提醒: {item.title}",
                    message=f"任务「{item.title}」即将到期！\n\n"
                            f"截止时间：{item.due_date}\n"
                            f"剩余时间：{remaining}\n"
                            f"来源：{item.source_subject or '手动添加'}",
                    priority=item.priority,
                )
                # Mark as reminded after successful notification
                item.mark_reminded(minutes)
                self._store.save()
