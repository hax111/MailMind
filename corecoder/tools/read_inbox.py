"""Read inbox tool - read emails from IMAP inbox."""

from .base import Tool
from .email_connection import imap_connect, parse_email_message


class ReadInboxTool(Tool):
    name = "read_inbox"
    description = (
        "读取邮箱收件箱中的邮件。可指定读取数量和文件夹。"
        "返回邮件列表，包含主题、发件人、日期和正文摘要。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "folder": {
                "type": "string",
                "description": "邮箱文件夹名称，默认为 INBOX（收件箱）。常见值：INBOX, Sent Messages, Drafts, Trash",
                "default": "INBOX",
            },
            "limit": {
                "type": "integer",
                "description": "读取邮件数量，默认为 10 封",
                "default": 10,
            },
            "unseen_only": {
                "type": "boolean",
                "description": "是否只读取未读邮件，默认为 false",
                "default": False,
            },
        },
        "required": [],
    }

    def execute(self, folder: str = "INBOX", limit: int = 10, unseen_only: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        try:
            with imap_connect(config) as conn:
                conn.select(folder, readonly=True)

                # Build search criteria
                search_criteria = "UNSEEN" if unseen_only else "ALL"
                status, data = conn.search(None, search_criteria)
                if status != "OK":
                    return f"搜索邮件失败：{status}"

                mail_ids = data[0].split()
                if not mail_ids:
                    return f"{'未读邮件箱' if unseen_only else '收件箱'}中没有邮件。"

                # Get the latest `limit` emails (IDs are in ascending order)
                latest_ids = mail_ids[-limit:]
                latest_ids.reverse()  # Newest first

                results = []
                for mid in latest_ids:
                    status, msg_data = conn.fetch(mid, "(RFC822)")
                    if status != "OK":
                        continue
                    raw_email = msg_data[0][1]
                    import email as email_lib
                    msg = email_lib.message_from_bytes(raw_email)
                    parsed = parse_email_message(msg)

                    attachment_info = ""
                    if parsed.get("has_attachments"):
                        att_list = parsed["attachments"]
                        attachment_info = "\n附件：" + "、".join(
                            f"{a['filename']} ({a['size']} 字节)" for a in att_list
                        )

                    results.append(
                        f"--- 邮件 ---\n"
                        f"主题：{parsed['subject']}\n"
                        f"发件人：{parsed['from_name']} <{parsed['from_addr']}>\n"
                        f"日期：{parsed['date']}\n"
                        f"Message-ID：{parsed['message_id']}\n"
                        f"正文：{parsed['body']}"
                        f"{attachment_info}"
                    )

                header = f"共找到 {len(mail_ids)} 封邮件，显示最新 {len(results)} 封：\n\n"
                return header + "\n\n".join(results)

        except imaplib.IMAP4.error as e:
            return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
        except Exception as e:
            return f"读取收件箱时出错：{type(e).__name__}: {e}"
