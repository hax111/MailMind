"""Read inbox tool - read emails from IMAP inbox."""

import imaplib

from .base import Tool
from .email_connection import parse_email_message
from .email_connection_pool import ConnectionManager


class ReadInboxTool(Tool):
    name = "read_inbox"
    description = (
        "从 IMAP 服务器实时读取邮箱中的最新邮件。"
        "每次调用都会连接服务器获取当前最新数据。"
        "适用于：用户首次查看邮件、查看最新邮件、检查新邮件。"
        "不适用于：对已知 UID 的邮件执行后续操作（此时应直接用 UID 调用对应工具）。"
        "可指定读取数量和文件夹。"
        "返回邮件列表，包含主题、发件人、日期、UID 和正文摘要。"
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
            mgr = ConnectionManager.get_instance()
            imap = mgr.get_imap(config)
            conn = imap.select(folder, readonly=True)

            # Build search criteria
            search_criteria = "UNSEEN" if unseen_only else "ALL"
            status, data = conn.uid("search", None, search_criteria)
            if status != "OK":
                return f"搜索邮件失败：{status}"

            uids = data[0].split()
            if not uids:
                return f"{'未读邮件箱' if unseen_only else '收件箱'}中没有邮件。"

            # Get the latest `limit` emails (UIDs are in ascending order)
            latest_uids = uids[-limit:]
            latest_uids.reverse()  # Newest first

            results = []
            for uid in latest_uids:
                status, msg_data = conn.uid("fetch", uid, "(RFC822)")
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
                    f"UID：{uid.decode()}\n"
                    f"正文：{parsed['body']}"
                    f"{attachment_info}"
                )

            header = f"共找到 {len(uids)} 封邮件，显示最新 {len(results)} 封：\n\n"
            return header + "\n\n".join(results)

        except imaplib.IMAP4.error as e:
            return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
        except Exception as e:
            return f"读取收件箱时出错：{type(e).__name__}: {e}"
