"""Notification module — email + winotify desktop toast."""

import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

from ..config import Config

logger = logging.getLogger(__name__)


class Notifier:
    """Send todo reminders via email and optional winotify desktop toast."""

    def __init__(self, config: Config):
        self._config = config
        self._winotify_available = self._check_winotify()

    def _check_winotify(self) -> bool:
        try:
            import winotify  # noqa: F401
            return True
        except ImportError:
            return False

    def notify(self, title: str, message: str, priority: str = "medium"):
        """Send notification via all available channels."""
        # Always try email
        try:
            self._notify_email(title, message, priority)
        except Exception as e:
            logger.warning(f"邮件通知发送失败: {e}")

        # Try winotify if available
        if self._winotify_available:
            try:
                self._notify_winotify(title, message, priority)
            except Exception as e:
                logger.warning(f"桌面通知发送失败: {e}")

    def _notify_email(self, title: str, message: str, priority: str):
        """Send reminder email directly via SMTP (bypasses send_email tool)."""
        cfg = self._config
        if not cfg.email_account or not cfg.email_auth_code:
            logger.warning("邮箱配置缺失，无法发送提醒邮件")
            return

        subject = f"[MailMind 待办提醒] {title}"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # Priority indicator
        priority_label = {"high": "🔴 紧急", "medium": "🟡 普通", "low": "🔵 低"}.get(priority, "普通")

        body = f"""MailMind 待办任务提醒
{'=' * 40}

{message}

优先级：{priority_label}
提醒时间：{now_str}

---
此邮件由 MailMind 自动发送，请勿直接回复。
"""

        msg = MIMEMultipart()
        msg["From"] = cfg.email_account
        msg["To"] = cfg.email_account  # send to self
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain", "utf-8"))

        # Send via SMTP SSL
        if cfg.smtp_port == 465:
            server = smtplib.SMTP_SSL(cfg.smtp_server, cfg.smtp_port, timeout=10)
        else:
            server = smtplib.SMTP(cfg.smtp_server, cfg.smtp_port, timeout=10)
            server.starttls()

        try:
            server.login(cfg.email_account, cfg.email_auth_code)
            server.sendmail(cfg.email_account, cfg.email_account, msg.as_string())
        finally:
            try:
                server.quit()
            except Exception:
                pass

        logger.info(f"提醒邮件已发送: {subject}")

    def _notify_winotify(self, title: str, message: str, priority: str):
        """Show Windows desktop toast notification via winotify."""
        from winotify import Notification, audio

        # Truncate message for toast
        toast_msg = message[:200] + "..." if len(message) > 200 else message
        toast = Notification(app_id="MailMind", title=title, body=toast_msg)

        if priority == "high":
            try:
                toast.set_audio(audio.Looping.Alarm, loop=False)
            except Exception:
                pass

        toast.show()
        logger.info(f"桌面通知已显示: {title}")
