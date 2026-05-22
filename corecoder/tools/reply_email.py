"""Reply email tool - reply to an existing email, preserving thread."""

import email.utils
import mimetypes
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from pathlib import Path

from .base import Tool
from .email_connection import parse_email_message
from .email_connection_pool import ConnectionManager, CachedEmail

MAX_ATTACHMENT_SIZE = 25 * 1024 * 1024  # 25 MB


def _format_size(size: int) -> str:
    """将字节数转为友好显示。"""
    if size < 1024:
        return f"{size} B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    else:
        return f"{size / (1024 * 1024):.1f} MB"


def _add_local_attachment(msg: MIMEMultipart, file_path: str) -> tuple[str, str | None]:
    """添加本地文件作为附件。

    Returns:
        (文件名, 错误信息)，错误信息为 None 表示成功。
    """
    path = Path(file_path)
    if not path.exists():
        return path.name, f"文件不存在：{file_path}"
    if not path.is_file():
        return path.name, f"不是有效文件：{file_path}"

    size = path.stat().st_size
    if size > MAX_ATTACHMENT_SIZE:
        return path.name, f"文件过大（{_format_size(size)}），超过 25MB 限制"

    # 猜测 MIME 类型
    mime_type, _ = mimetypes.guess_type(file_path)
    if mime_type is None:
        mime_type = "application/octet-stream"

    main_type, sub_type = mime_type.split("/", 1)

    with open(file_path, "rb") as f:
        attachment = MIMEBase(main_type, sub_type)
        attachment.set_payload(f.read())

    encoders.encode_base64(attachment)

    # 中文文件名编码（RFC 2047 兼容）
    filename = path.name
    attachment.add_header(
        "Content-Disposition", "attachment",
        filename=("utf-8", "", filename),
    )

    msg.attach(attachment)
    return filename, None


class ReplyEmailTool(Tool):
    name = "reply_email"
    description = (
        "回复指定邮件。会自动保持邮件线程（In-Reply-To / References），可选择附带本地文件作为附件。"
        "需要先通过 read_inbox 或 search_email 获取邮件的 folder 和 uid，回复前会展示预览。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "folder": {
                "type": "string",
                "description": "邮件所在的 IMAP 文件夹，如 INBOX。来自 read_inbox 或 search_email 的输出。",
            },
            "uid": {
                "type": "integer",
                "description": "邮件的 IMAP UID，来自 read_inbox 或 search_email 的输出。",
            },
            "reply_body": {
                "type": "string",
                "description": "回复内容",
            },
            "quote_original": {
                "type": "boolean",
                "description": "是否在回复中引用原文，默认为 true",
                "default": True,
            },
            "attachments": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要附带的本地文件绝对路径列表（可选）",
            },
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认发送。必须为 true 才会真正发送。默认为 false，此时只返回预览。",
                "default": False,
            },
        },
        "required": ["folder", "uid", "reply_body"],
    }

    def _fetch_email_by_uid(self, config, folder: str, uid: int) -> dict | None:
        """Fetch an email by its IMAP UID in the specified folder."""
        import email as email_lib
        import imaplib

        try:
            mgr = ConnectionManager.get_instance()
            imap = mgr.get_imap(config)
            conn = imap.select(folder, readonly=True)
            status, msg_data = conn.uid("fetch", str(uid), "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                return None
            raw_email = msg_data[0][1]
            msg = email_lib.message_from_bytes(raw_email)
            return parse_email_message(msg)
        except imaplib.IMAP4.error:
            return None

    def execute(self, folder: str, uid: int, reply_body: str, quote_original: bool = True,
                attachments: list[str] | None = None, confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        if attachments is None:
            attachments = []

        mgr = ConnectionManager.get_instance()
        cache = mgr.cache

        # Try cache first, then fetch if needed
        cached = cache.get_email(folder, uid)
        if cached:
            original = {
                "subject": cached.subject,
                "from_name": cached.from_name,
                "from_addr": cached.from_addr,
                "to": cached.to,
                "date": cached.date,
                "body": cached.body,
                "message_id": cached.message_id,
                "references": cached.references,
                "in_reply_to": cached.in_reply_to,
                "attachments": cached.attachments,
                "has_attachments": len(cached.attachments) > 0,
            }
        else:
            try:
                original = self._fetch_email_by_uid(config, folder, uid)
            except Exception as e:
                return f"查找原始邮件时出错：{type(e).__name__}: {e}"

            if not original:
                return (
                    f"未找到文件夹「{folder}」中 UID 为 {uid} 的邮件。\n"
                    f"可能原因：\n"
                    f"1. 该邮件已被删除或移至其他文件夹\n"
                    f"2. UID 已过期（邮箱发生了迁移或重建）\n"
                    f"请重新使用 read_inbox 或 search_email 获取最新的邮件列表。"
                )

            # Cache the email data for the confirmation phase
            cache.put_email(CachedEmail(
                folder=folder,
                uid=uid,
                message_id=original.get("message_id", ""),
                references=original.get("references", ""),
                in_reply_to=original.get("in_reply_to", ""),
                subject=original.get("subject", ""),
                from_name=original.get("from_name", ""),
                from_addr=original.get("from_addr", ""),
                to=original.get("to", ""),
                date=original.get("date", ""),
                body=original.get("body", ""),
                attachments=original.get("attachments", []),
            ))

        # 校验附件
        attachment_info: list[dict] = []
        total_size = 0
        for fp in attachments:
            path = Path(fp)
            if not path.exists():
                attachment_info.append({"name": path.name, "size": 0, "error": f"文件不存在：{fp}"})
                continue
            if not path.is_file():
                attachment_info.append({"name": path.name, "size": 0, "error": f"不是有效文件：{fp}"})
                continue
            size = path.stat().st_size
            if size > MAX_ATTACHMENT_SIZE:
                attachment_info.append({"name": path.name, "size": size, "error": f"文件过大（{_format_size(size)}），超过 25MB 限制"})
                continue
            total_size += size
            attachment_info.append({"name": path.name, "size": size, "error": None})

        if total_size > MAX_ATTACHMENT_SIZE:
            return f"❌ 附件总大小（{_format_size(total_size)}）超过 25MB 限制，请减少附件数量或大小。"

        has_errors = any(info["error"] for info in attachment_info)

        # Build reply subject
        subject = original["subject"]
        if not subject.startswith("Re:"):
            subject = f"Re: {subject}"

        # Build reply body with optional quote
        full_body = reply_body
        if quote_original and original["body"]:
            quoted = "\n".join(f"> {line}" for line in original["body"][:1000].split("\n"))
            full_body = f"{reply_body}\n\n--- 原始邮件 ---\n{quoted}"

        # Build reply email
        msg = MIMEMultipart()
        msg["From"] = config.email_account
        msg["To"] = original["from_addr"]
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=config.email_account.split("@")[-1])

        # Thread headers — use Message-ID from the original email, not from LLM
        original_message_id = original["message_id"]
        msg["In-Reply-To"] = original_message_id
        refs = original.get("references", "")
        if refs:
            msg["References"] = f"{refs} {original_message_id}"
        else:
            msg["References"] = original_message_id

        msg.attach(MIMEText(full_body, "plain", "utf-8"))

        # Preview mode
        if not confirmed:
            preview = (
                "📧 回复邮件预览（尚未发送）\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"回复给：{original['from_name']} <{original['from_addr']}>\n"
                f"原始主题：{original['subject']}\n"
                f"回复主题：{subject}\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"{reply_body}\n"
            )
            if attachment_info:
                total_att_size = sum(info["size"] for info in attachment_info if info["error"] is None)
                preview += (
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"📎 附件（{len(attachment_info)}个，共 {_format_size(total_att_size)}）：\n"
                )
                for info in attachment_info:
                    if info["error"]:
                        preview += f"  ❌ {info['name']} - {info['error']}\n"
                    else:
                        preview += f"  - {info['name']} ({_format_size(info['size'])})\n"
            preview += (
                "━━━━━━━━━━━━━━━━━━━━\n"
                "⚠️ 以上为预览内容，邮件尚未发送。\n"
                "请确认内容无误后，回复「确认发送」即可发送此回复。"
            )
            return preview

        # 有校验错误的附件时，不允许发送
        if has_errors:
            error_lines = []
            for info in attachment_info:
                if info["error"]:
                    error_lines.append(f"  - {info['name']}：{info['error']}")
            return (
                "❌ 附件校验失败，邮件未发送：\n"
                + "\n".join(error_lines)
                + "\n请检查文件路径是否正确后重试。"
            )

        # Confirmed: add attachments and send
        for fp in attachments:
            filename, error = _add_local_attachment(msg, fp)
            if error:
                return f"❌ 添加附件失败：{filename} - {error}"

        try:
            smtp = mgr.get_smtp(config)
            conn = smtp.connection
            conn.sendmail(config.email_account, [original["from_addr"]], msg.as_string())
            result = f"✅ 回复已发送！\n收件人：{original['from_addr']}\n主题：{subject}"
            if attachments:
                result += f"\n📎 附件：{len(attachments)}个"
            return result
        except Exception as e:
            return f"发送回复时出错：{type(e).__name__}: {e}"
