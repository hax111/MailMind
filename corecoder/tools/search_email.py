"""Search email tool - search emails by various criteria."""

from .base import Tool
from .email_connection import parse_email_message
from .email_connection_pool import ConnectionManager


class SearchEmailTool(Tool):
    name = "search_email"
    description = (
        "从 IMAP 服务器实时搜索邮件。"
        "每次调用都会连接服务器执行搜索。"
        "适用于：用户需要搜索特定条件的邮件。"
        "不适用于：对已知 UID 的邮件执行后续操作。"
        "支持按发件人、主题关键词、日期范围等条件搜索。"
        "返回匹配的邮件列表，包含主题、发件人、日期、UID 和正文摘要。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "搜索关键词，将匹配邮件主题和正文",
            },
            "from_addr": {
                "type": "string",
                "description": "按发件人邮箱地址过滤（可选）",
                "default": "",
            },
            "subject": {
                "type": "string",
                "description": "按主题关键词过滤（可选）",
                "default": "",
            },
            "since_date": {
                "type": "string",
                "description": "搜索此日期之后的邮件，格式 YYYY-MM-DD（可选）",
                "default": "",
            },
            "before_date": {
                "type": "string",
                "description": "搜索此日期之前的邮件，格式 YYYY-MM-DD（可选）",
                "default": "",
            },
            "folder": {
                "type": "string",
                "description": "搜索的邮箱文件夹，默认为 INBOX",
                "default": "INBOX",
            },
            "limit": {
                "type": "integer",
                "description": "返回结果数量上限，默认为 10",
                "default": 10,
            },
        },
        "required": ["query"],
    }

    def execute(self, query: str, from_addr: str = "", subject: str = "",
                since_date: str = "", before_date: str = "",
                folder: str = "INBOX", limit: int = 10, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        try:
            mgr = ConnectionManager.get_instance()
            imap = mgr.get_imap(config)
            conn = imap.select(folder, readonly=True)

            # Build IMAP search criteria
            criteria_parts = []
            if from_addr:
                criteria_parts.append(f'FROM "{from_addr}"')
            if subject:
                criteria_parts.append(f'SUBJECT "{subject}"')
            if since_date:
                criteria_parts.append(f'SINCE {since_date.replace("-", "-")}')
            if before_date:
                criteria_parts.append(f'BEFORE {before_date.replace("-", "-")}')

            # If specific criteria exist, use them; otherwise search by keyword
            if criteria_parts:
                search_criteria = " ".join(criteria_parts)
            else:
                # Use TEXT for full-text search
                search_criteria = f'TEXT "{query}"'

            # CHARSET UTF-8 确保中文等非ASCII关键词能被正确解析
            status, data = conn.uid("search", None, "CHARSET", "UTF-8", search_criteria)
            if status != "OK":
                return f"搜索失败：{status}"

            uids = data[0].split()
            if not uids:
                return f"未找到匹配「{query}」的邮件。"

            # Get latest results
            latest_uids = uids[-limit:]
            latest_uids.reverse()

            results = []
            for uid in latest_uids:
                status, msg_data = conn.uid("fetch", uid, "(RFC822)")
                if status != "OK":
                    continue
                raw_email = msg_data[0][1]
                import email as email_lib
                msg = email_lib.message_from_bytes(raw_email)
                parsed = parse_email_message(msg)

                # If we used specific criteria but not TEXT, also filter by query keyword
                if criteria_parts and query:
                    searchable = f"{parsed['subject']} {parsed['body']}".lower()
                    if query.lower() not in searchable:
                        continue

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

            if not results:
                return f"未找到匹配「{query}」的邮件。"

            header = f"搜索「{query}」共找到 {len(uids)} 封邮件，显示 {len(results)} 封：\n\n"
            return header + "\n\n".join(results)

        except Exception as e:
            return f"搜索邮件时出错：{type(e).__name__}: {e}"
