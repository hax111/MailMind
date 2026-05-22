"""Send email tool - send emails via SMTP."""

import email.utils
import mimetypes
import smtplib
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from pathlib import Path

from .base import Tool
from .email_connection_pool import ConnectionManager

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


class SendEmailTool(Tool):
    name = "send_email"
    description = (
        "发送邮件。需要提供收件人、主题和正文，可选择附带本地文件作为附件。"
        "发送前会返回邮件预览，需用户确认后才能真正发送。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "to": {
                "type": "string",
                "description": "收件人邮箱地址，多个收件人用逗号分隔",
            },
            "subject": {
                "type": "string",
                "description": "邮件主题",
            },
            "body": {
                "type": "string",
                "description": "邮件正文内容",
            },
            "cc": {
                "type": "string",
                "description": "抄送地址，多个用逗号分隔（可选）",
                "default": "",
            },
            "attachments": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要附带的本地文件绝对路径列表（可选）",
            },
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认发送。必须为 true 才会真正发送邮件。默认为 false，此时只返回预览。",
                "default": False,
            },
        },
        "required": ["to", "subject", "body"],
    }

    def execute(self, to: str, subject: str, body: str, cc: str = "",
                attachments: list[str] | None = None, confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        if attachments is None:
            attachments = []

        # 校验附件（预览和发送模式都需要）
        attachment_info: list[dict] = []  # {"name": str, "size": int, "error": str | None}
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

        # Build email message
        msg = MIMEMultipart()
        msg["From"] = config.email_account
        msg["To"] = to
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=config.email_account.split("@")[-1])

        if cc:
            msg["Cc"] = cc

        msg.attach(MIMEText(body, "plain", "utf-8"))

        # Preview mode: return preview without sending
        if not confirmed:
            preview = (
                "📧 邮件预览（尚未发送）\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"发件人：{config.email_account}\n"
                f"收件人：{to}\n"
            )
            if cc:
                preview += f"抄送：{cc}\n"
            preview += (
                f"主题：{subject}\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"{body}\n"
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
                "请确认内容无误后，回复「确认发送」即可发送此邮件。"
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

        all_recipients = [addr.strip() for addr in to.split(",")]
        if cc:
            all_recipients.extend([addr.strip() for addr in cc.split(",")])

        try:
            mgr = ConnectionManager.get_instance()
            smtp = mgr.get_smtp(config)
            conn = smtp.connection
            conn.sendmail(config.email_account, all_recipients, msg.as_string())
            result = f"✅ 邮件已成功发送！\n收件人：{to}\n主题：{subject}"
            if attachments:
                result += f"\n📎 附件：{len(attachments)}个"
            return result
        except smtplib.SMTPAuthenticationError:
            return "错误：SMTP 认证失败，请检查邮箱授权码是否正确。"
        except smtplib.SMTPException as e:
            return f"SMTP 发送错误：{e}"
        except Exception as e:
            return f"发送邮件时出错：{type(e).__name__}: {e}"
