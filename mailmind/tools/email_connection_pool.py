"""Email connection pool - persistent IMAP/SMTP connections with caching."""

import imaplib
import smtplib
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional


# ─── IMAP Connection Manager ───


class IMAPConnection:
    """IMAP 连接管理器 — 懒初始化单例，心跳保活，自动重连。"""

    def __init__(self, config):
        self._config = config
        self._conn: imaplib.IMAP4_SSL | None = None
        self._selected_folder: str | None = None

    @property
    def connection(self) -> imaplib.IMAP4_SSL:
        """获取可用连接，必要时建立或重连。"""
        if self._conn is None:
            self._connect()
        elif not self._is_alive():
            self._reconnect()
        return self._conn

    def select(self, folder: str, readonly: bool = True) -> imaplib.IMAP4_SSL:
        """选择文件夹 — 先确保连接存活，再判断是否跳过。返回连接对象。

        关键：先调用 self.connection 触发存活检查/重连，避免在连接已断时
        因 _selected_folder 命中而跳过选择文件夹。
        """
        conn = self.connection  # 1. 确保连接存活（可能触发重连，重连后 _selected_folder=None）
        if self._selected_folder == folder:
            return conn         # 2. 连接存活且文件夹已选中，直接返回
        if self._selected_folder is not None:
            try:
                conn.close()    # 3. 用 conn（经存活验证）而非 self._conn
            except Exception:
                pass
        conn.select(folder, readonly=readonly)
        self._selected_folder = folder
        return conn

    def force_close(self):
        """强制关闭连接（重试前调用，确保下次获取全新连接）。"""
        if self._conn is not None:
            try:
                if self._selected_folder:
                    self._conn.close()
            except Exception:
                pass
            try:
                self._conn.logout()
            except Exception:
                pass
        self._conn = None
        self._selected_folder = None

    def _connect(self):
        """建立新连接。"""
        self._conn = imaplib.IMAP4_SSL(
            self._config.imap_server, self._config.imap_port
        )
        self._conn.login(self._config.email_account, self._config.email_auth_code)
        self._selected_folder = None

    def _reconnect(self):
        """重新连接（连接断开后）。"""
        try:
            self._conn.logout()
        except Exception:
            pass
        self._connect()

    def _is_alive(self) -> bool:
        """检测连接是否存活（同时起到心跳作用）。"""
        try:
            status, _ = self._conn.noop()
            return status == "OK"
        except Exception:
            return False

    def close(self):
        """关闭连接（程序退出时调用）。"""
        if self._conn is not None:
            try:
                if self._selected_folder:
                    self._conn.close()
            except Exception:
                pass
            try:
                self._conn.logout()
            except Exception:
                pass
            self._conn = None
            self._selected_folder = None


# ─── SMTP Connection Manager ───


class SMTPConnection:
    """SMTP 连接管理器 — 懒初始化单例，心跳保活，自动重连。"""

    def __init__(self, config):
        self._config = config
        self._conn: smtplib.SMTP_SSL | None = None

    @property
    def connection(self) -> smtplib.SMTP_SSL:
        """获取可用连接，必要时建立或重连。"""
        if self._conn is None:
            self._connect()
        elif not self._is_alive():
            self._reconnect()
        return self._conn

    def _connect(self):
        """建立新连接。"""
        self._conn = smtplib.SMTP_SSL(
            self._config.smtp_server, self._config.smtp_port
        )
        self._conn.login(self._config.email_account, self._config.email_auth_code)

    def _reconnect(self):
        """重新连接（连接断开后）。"""
        try:
            self._conn.quit()
        except Exception:
            pass
        self._connect()

    def _is_alive(self) -> bool:
        """检测连接是否存活（同时起到心跳作用）。"""
        try:
            status, _ = self._conn.noop()
            return status == 250
        except Exception:
            return False

    def close(self):
        """关闭连接（程序退出时调用）。"""
        if self._conn is not None:
            try:
                self._conn.quit()
            except Exception:
                pass
            self._conn = None


# ─── Email Cache ───


@dataclass
class CachedEmail:
    """缓存的单封邮件数据。"""
    folder: str
    uid: int
    message_id: str
    references: str
    in_reply_to: str
    subject: str
    from_name: str
    from_addr: str
    to: str
    date: str
    body: str
    attachments: list[dict]
    cached_at: float = field(default_factory=time.time)


@dataclass
class CachedAttachment:
    """缓存的单个附件 payload。"""
    folder: str
    uid: int
    filename: str
    content_type: str
    size: int
    payload: bytes
    cached_at: float = field(default_factory=time.time)


class EmailCache:
    """LRU + TTL 邮件缓存。"""

    MAX_EMAILS = 20
    MAX_ATTACHMENTS = 10
    MAX_ATTACHMENT_SIZE = 20 * 1024 * 1024       # 20 MB
    MAX_TOTAL_ATTACHMENT_SIZE = 100 * 1024 * 1024  # 100 MB
    TTL = 300  # 5 分钟

    def __init__(self):
        self._emails: OrderedDict[str, CachedEmail] = OrderedDict()
        self._attachments: OrderedDict[str, CachedAttachment] = OrderedDict()
        self._total_attachment_size = 0

    # ─── 邮件操作 ───

    def put_email(self, email: CachedEmail):
        """缓存邮件数据。"""
        self.cleanup_expired()

        key = f"{email.folder}:{email.uid}"
        if key in self._emails:
            del self._emails[key]
        self._emails[key] = email

        while len(self._emails) > self.MAX_EMAILS:
            self._emails.popitem(last=False)

    def get_email(self, folder: str, uid: int) -> Optional[CachedEmail]:
        """获取缓存的邮件数据，过期返回 None。"""
        key = f"{folder}:{uid}"
        email = self._emails.get(key)
        if email is None:
            return None
        if time.time() - email.cached_at > self.TTL:
            del self._emails[key]
            return None
        self._emails.move_to_end(key)
        return email

    # ─── 附件操作 ───

    def put_attachment(self, attachment: CachedAttachment):
        """缓存附件 payload。"""
        if attachment.size > self.MAX_ATTACHMENT_SIZE:
            return

        self.cleanup_expired()

        key = f"{attachment.folder}:{attachment.uid}:{attachment.filename}"

        if key in self._attachments:
            self._total_attachment_size -= self._attachments[key].size
            del self._attachments[key]

        while (
            self._total_attachment_size + attachment.size > self.MAX_TOTAL_ATTACHMENT_SIZE
            and self._attachments
        ):
            _, oldest = self._attachments.popitem(last=False)
            self._total_attachment_size -= oldest.size

        self._attachments[key] = attachment
        self._total_attachment_size += attachment.size

        while len(self._attachments) > self.MAX_ATTACHMENTS:
            _, oldest = self._attachments.popitem(last=False)
            self._total_attachment_size -= oldest.size

    def get_attachment(self, folder: str, uid: int, filename: str) -> Optional[CachedAttachment]:
        """获取缓存的附件数据。"""
        key = f"{folder}:{uid}:{filename}"
        attachment = self._attachments.get(key)
        if attachment is None:
            return None
        if time.time() - attachment.cached_at > self.TTL:
            self._total_attachment_size -= attachment.size
            del self._attachments[key]
            return None
        self._attachments.move_to_end(key)
        return attachment

    # ─── 清理 ───

    def clear(self):
        """清空所有缓存（程序退出时调用）。"""
        self._emails.clear()
        self._attachments.clear()
        self._total_attachment_size = 0

    def cleanup_expired(self):
        """清理所有过期缓存（每次写入时自动调用）。"""
        now = time.time()
        expired_emails = [
            k for k, v in self._emails.items()
            if now - v.cached_at > self.TTL
        ]
        for k in expired_emails:
            del self._emails[k]

        expired_attachments = [
            k for k, v in self._attachments.items()
            if now - v.cached_at > self.TTL
        ]
        for k in expired_attachments:
            self._total_attachment_size -= self._attachments[k].size
            del self._attachments[k]


# ─── Connection Manager (全局单例) ───


class ConnectionManager:
    """全局连接管理器 — 懒初始化。"""

    _instance = None

    def __init__(self):
        self._imap: IMAPConnection | None = None
        self._smtp: SMTPConnection | None = None
        self._cache: EmailCache = EmailCache()

    @classmethod
    def get_instance(cls) -> "ConnectionManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_imap(self, config) -> IMAPConnection:
        if self._imap is None:
            self._imap = IMAPConnection(config)
        return self._imap

    def get_smtp(self, config) -> SMTPConnection:
        if self._smtp is None:
            self._smtp = SMTPConnection(config)
        return self._smtp

    @property
    def cache(self) -> EmailCache:
        return self._cache

    def close_all(self):
        """关闭所有连接，清空缓存（程序退出时调用）。"""
        if self._imap:
            self._imap.close()
            self._imap = None
        if self._smtp:
            self._smtp.close()
            self._smtp = None
        self._cache.clear()
