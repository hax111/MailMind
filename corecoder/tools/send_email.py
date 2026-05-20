"""Send email tool - send emails via SMTP."""

import email.utils
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from .base import Tool
from .email_connection_pool import ConnectionManager


class SendEmailTool(Tool):
    name = "send_email"
    description = (
        "发送邮件。需要提供收件人、主题和正文。"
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
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认发送。必须为 true 才会真正发送邮件。默认为 false，此时只返回预览。",
                "default": False,
            },
        },
        "required": ["to", "subject", "body"],
    }

    def execute(self, to: str, subject: str, body: str, cc: str = "", confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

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
                "━━━━━━━━━━━━━━━━━━━━\n"
                "⚠️ 以上为预览内容，邮件尚未发送。\n"
                "请确认内容无误后，回复「确认发送」即可发送此邮件。"
            )
            return preview

        # Confirmed: actually send
        all_recipients = [addr.strip() for addr in to.split(",")]
        if cc:
            all_recipients.extend([addr.strip() for addr in cc.split(",")])

        try:
            mgr = ConnectionManager.get_instance()
            smtp = mgr.get_smtp(config)
            conn = smtp.connection
            conn.sendmail(config.email_account, all_recipients, msg.as_string())
            return f"✅ 邮件已成功发送！\n收件人：{to}\n主题：{subject}"
        except smtplib.SMTPAuthenticationError:
            return "错误：SMTP 认证失败，请检查邮箱授权码是否正确。"
        except smtplib.SMTPException as e:
            return f"SMTP 发送错误：{e}"
        except Exception as e:
            return f"发送邮件时出错：{type(e).__name__}: {e}"
