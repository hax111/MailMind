"""Reply email tool - reply to an existing email, preserving thread."""

import email.utils
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from .base import Tool
from .email_connection import imap_connect, smtp_connect, parse_email_message


class ReplyEmailTool(Tool):
    name = "reply_email"
    description = (
        "回复指定邮件。会自动保持邮件线程（Message-ID / References）。"
        "需要先通过 read_inbox 获取邮件的 Message-ID，回复前会展示预览。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "message_id": {
                "type": "string",
                "description": "要回复的邮件的 Message-ID",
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
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认发送。必须为 true 才会真正发送。默认为 false，此时只返回预览。",
                "default": False,
            },
        },
        "required": ["message_id", "reply_body"],
    }

    def _find_email_by_message_id(self, config, message_id: str) -> dict | None:
        """Search all folders for an email with the given Message-ID."""
        with imap_connect(config) as conn:
            # List available folders
            status, folder_list = conn.list()
            folders = []
            if status == "OK":
                for folder_info in folder_list:
                    if folder_info:
                        parts = folder_info.decode().split(' "/" ')
                        if len(parts) >= 2:
                            folders.append(parts[-1].strip('"'))

            if not folders:
                folders = ["INBOX"]

            for folder in folders:
                try:
                    conn.select(folder, readonly=True)
                    # Search by Message-ID header
                    status, data = conn.search(None, f'HEADER Message-ID "{message_id}"')
                    if status != "OK" or not data[0]:
                        continue

                    mail_ids = data[0].split()
                    if not mail_ids:
                        continue

                    # Fetch the first match
                    status, msg_data = conn.fetch(mail_ids[0], "(RFC822)")
                    if status != "OK":
                        continue

                    import email as email_lib
                    raw_email = msg_data[0][1]
                    msg = email_lib.message_from_bytes(raw_email)
                    return parse_email_message(msg)
                except Exception:
                    continue

        return None

    def execute(self, message_id: str, reply_body: str, quote_original: bool = True, confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        # Find the original email
        try:
            original = self._find_email_by_message_id(config, message_id)
        except Exception as e:
            return f"查找原始邮件时出错：{type(e).__name__}: {e}"

        if not original:
            return f"未找到 Message-ID 为 {message_id} 的邮件。请先用 read_inbox 查看邮件列表获取正确的 Message-ID。"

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

        # Thread headers
        msg["In-Reply-To"] = message_id
        refs = original.get("references", "")
        if refs:
            msg["References"] = f"{refs} {message_id}"
        else:
            msg["References"] = message_id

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
                "━━━━━━━━━━━━━━━━━━━━\n"
                "⚠️ 以上为预览内容，邮件尚未发送。\n"
                "请确认内容无误后，回复「确认发送」即可发送此回复。"
            )
            return preview

        # Confirmed: send
        try:
            with smtp_connect(config) as conn:
                conn.sendmail(config.email_account, [original["from_addr"]], msg.as_string())
            return f"✅ 回复已发送！\n收件人：{original['from_addr']}\n主题：{subject}"
        except Exception as e:
            return f"发送回复时出错：{type(e).__name__}: {e}"
