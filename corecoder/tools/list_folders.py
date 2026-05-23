"""List folders tool - list all available IMAP folders."""

import imaplib
import re

from .base import Tool
from .email_connection_pool import ConnectionManager


class ListFoldersTool(Tool):
    name = "list_folders"
    description = (
        "列出邮箱中所有可用的 IMAP 文件夹。"
        "适用于：用户需要查看已发送邮件、草稿、垃圾邮件等非收件箱内容时，"
        "先调用此工具确认文件夹的确切名称，再使用 read_inbox 或 search_email 查询。"
        "不同邮件服务商的文件夹命名不同，不要猜测文件夹名，应先调用此工具获取准确名称。"
    )
    parameters = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    # 常见文件夹的中文别名，用于辅助理解
    FOLDER_ALIASES = {
        "INBOX": "收件箱",
        "Sent Messages": "已发送",
        "Sent Items": "已发送",
        "[Gmail]/Sent Mail": "已发送",
        "Drafts": "草稿箱",
        "[Gmail]/Drafts": "草稿箱",
        "Trash": "已删除",
        "[Gmail]/Trash": "已删除",
        "Deleted Messages": "已删除",
        "Junk": "垃圾邮件",
        "Spam": "垃圾邮件",
        "[Gmail]/Spam": "垃圾邮件",
        "Archive": "归档",
        "[Gmail]/All Mail": "所有邮件",
        "[Gmail]/Important": "重要邮件",
        "[Gmail]/Starred": "星标邮件",
    }

    def execute(self, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        try:
            mgr = ConnectionManager.get_instance()
            imap_conn = mgr.get_imap(config)
            conn = imap_conn.connection

            # 确保没有选中任何文件夹，避免 LIST 受影响
            if imap_conn._selected_folder is not None:
                try:
                    conn.close()
                    imap_conn._selected_folder = None
                except Exception:
                    pass

            status, folders = conn.list()
            if status != "OK":
                return f"获取文件夹列表失败：{status}"

            if not folders:
                return "邮箱中没有找到任何文件夹。"

            parsed_folders = []
            for folder_entry in folders:
                if not folder_entry:
                    continue
                # 解析 LIST 返回格式: (\\HasNoChildren) "/" "INBOX"
                # 或: (\\HasChildren \\Noselect) "/" "folder"
                entry_str = folder_entry.decode("utf-8", errors="replace") if isinstance(folder_entry, str) is False else folder_entry
                parsed = self._parse_list_entry(entry_str)
                if parsed:
                    parsed_folders.append(parsed)

            if not parsed_folders:
                return "邮箱中没有找到任何文件夹。"

            # 构建输出
            lines = [f"邮箱中共有 {len(parsed_folders)} 个文件夹：\n"]
            for i, (flags, separator, name) in enumerate(parsed_folders, 1):
                alias = self.FOLDER_ALIASES.get(name, "")
                alias_str = f"（{alias}）" if alias else ""
                has_children = "\\HasChildren" in flags
                no_select = "\\Noselect" in flags
                attr_parts = []
                if has_children:
                    attr_parts.append("含子文件夹")
                if no_select:
                    attr_parts.append("不可选")
                attr_str = f" [{', '.join(attr_parts)}]" if attr_parts else ""
                lines.append(f"  {i}. {name}{alias_str}{attr_str}")

            lines.append(
                "\n提示：使用 read_inbox 或 search_email 工具时，"
                "将上述文件夹名称填入 folder 参数即可查询对应文件夹中的邮件。"
            )
            return "\n".join(lines)

        except imaplib.IMAP4.error as e:
            return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
        except Exception as e:
            return f"获取文件夹列表时出错：{type(e).__name__}: {e}"

    @staticmethod
    def _parse_list_entry(entry: str):
        """解析 IMAP LIST 返回的一行数据。

        格式示例：
            (\\HasNoChildren) "/" "INBOX"
            (\\HasChildren \\Noselect) "/" "[Gmail]"
        """
        # 匹配 flags、separator、name
        match = re.match(r'\(([^)]*)\)\s+"([^"]*)"\s+"([^"]*)"', entry)
        if match:
            flags = match.group(1)
            separator = match.group(2)
            name = match.group(3)
            return flags, separator, name

        # 尝试另一种格式（分隔符不加引号）
        match = re.match(r'\(([^)]*)\)\s+(\S)\s+"([^"]*)"', entry)
        if match:
            flags = match.group(1)
            separator = match.group(2)
            name = match.group(3)
            return flags, separator, name

        # 尝试无分隔符的格式
        match = re.match(r'\(([^)]*)\)\s+"([^"]*)"', entry)
        if match:
            flags = match.group(1)
            name = match.group(2)
            return flags, "/", name

        return None
