"""Delete emails tool - batch delete emails with two-step confirmation and two-level deletion strategy."""

import imaplib
import email as email_lib

from .base import Tool
from .email_connection import parse_email_message
from .email_connection_pool import ConnectionManager

# Maximum number of emails that can be deleted in a single batch
MAX_BATCH_SIZE = 50

# Known Trash folder names for different email providers
TRASH_FOLDER_NAMES = {
    "Trash",
    "Deleted Messages",
    "Deleted Items",
    "Deleted",
    "[Gmail]/Trash",
    "[Gmail]/Bin",
}

# Keywords that indicate a Trash folder
TRASH_KEYWORDS = {"trash", "deleted", "垃圾", "已删除", "bin"}


def _is_trash_folder(folder_name: str) -> bool:
    """Check if a folder is a Trash/Deleted folder by name."""
    # Exact match
    if folder_name in TRASH_FOLDER_NAMES:
        return True
    # Keyword match (case-insensitive)
    folder_lower = folder_name.lower()
    return any(kw in folder_lower for kw in TRASH_KEYWORDS)


def _find_trash_folder(conn) -> str | None:
    """Find the Trash folder on the IMAP server.

    Strategy:
    1. Try known Trash folder names directly via LIST
    2. Check IMAP \Trash attribute in LIST response

    Returns the folder name if found, None otherwise.
    """
    status, folders = conn.list()
    if status != "OK" or not folders:
        return None

    for folder_entry in folders:
        if not folder_entry:
            continue
        entry_str = folder_entry.decode("utf-8", errors="replace") if isinstance(folder_entry, bytes) else folder_entry

        # Check for \Trash attribute
        if "\\Trash" in entry_str:
            # Extract folder name from LIST response
            name = _extract_folder_name(entry_str)
            if name:
                return name

    # Fallback: try known names via LSUB or just return the first matching name
    for known_name in TRASH_FOLDER_NAMES:
        for folder_entry in folders:
            if not folder_entry:
                continue
            entry_str = folder_entry.decode("utf-8", errors="replace") if isinstance(folder_entry, bytes) else folder_entry
            name = _extract_folder_name(entry_str)
            if name == known_name:
                return name

    return None


def _extract_folder_name(entry_str: str) -> str | None:
    """Extract folder name from an IMAP LIST response line."""
    import re
    # Format: (flags) "separator" "name"
    match = re.match(r'\(([^)]*)\)\s+"([^"]*)"\s+"([^"]*)"', entry_str)
    if match:
        return match.group(3)
    match = re.match(r'\(([^)]*)\)\s+(\S)\s+"([^"]*)"', entry_str)
    if match:
        return match.group(3)
    match = re.match(r'\(([^)]*)\)\s+"([^"]*)"', entry_str)
    if match:
        return match.group(2)
    return None


class DeleteEmailsTool(Tool):
    name = "delete_emails"
    description = (
        "批量删除指定文件夹中的邮件。"
        "需要先通过 read_inbox 或 search_email 获取邮件的 folder 和 uid。"
        "首次调用时 confirmed 为 false，会返回待删除邮件的预览列表供确认；"
        "用户确认后再次调用并将 confirmed 设为 true 才会真正执行删除。"
        "非垃圾箱中的邮件会被移至垃圾箱（可恢复），垃圾箱中的邮件会被永久删除（不可恢复）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "folder": {
                "type": "string",
                "description": "邮件所在的 IMAP 文件夹名，如 INBOX。来自 read_inbox 或 search_email 的输出。",
            },
            "uids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "要删除的邮件 UID 列表，如 [101, 103, 105]。来自 read_inbox 或 search_email 的输出。",
            },
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认删除。必须为 true 才会真正执行删除。默认为 false，此时只返回预览。",
                "default": False,
            },
        },
        "required": ["folder", "uids"],
    }

    def _fetch_email_summaries(self, config, folder: str, uids: list[int]) -> list[dict]:
        """Fetch summary info (from, subject, date) for given UIDs.

        Returns list of dicts with keys: uid, from_name, from_addr, subject, date.
        Invalid UIDs are skipped.
        """
        mgr = ConnectionManager.get_instance()
        imap = mgr.get_imap(config)
        conn = imap.select(folder, readonly=True)

        summaries = []
        # Fetch envelopes in batch using comma-separated UIDs
        uid_str = ",".join(str(u) for u in uids)
        try:
            status, msg_data = conn.uid("fetch", uid_str, "(BODY[HEADER.FIELDS (FROM SUBJECT DATE)])")
        except imaplib.IMAP4.error:
            # Fallback: fetch one by one if batch fails
            for uid in uids:
                try:
                    s, md = conn.uid("fetch", str(uid), "(BODY[HEADER.FIELDS (FROM SUBJECT DATE)])")
                    if s == "OK" and md and md[0] is not None:
                        header_data = md[0][1] if isinstance(md[0], tuple) else md[0]
                        msg = email_lib.message_from_bytes(header_data if isinstance(header_data, bytes) else header_data.encode())
                        summaries.append(self._parse_header(uid, msg))
                except Exception:
                    pass
            return summaries

        if status != "OK" or not msg_data:
            return summaries

        # Parse each response item
        for item in msg_data:
            if isinstance(item, tuple):
                # item = (b'1 (UID 101 BODY[...])', b'header data')
                header_bytes = item[1] if len(item) > 1 else item[0]
                if not isinstance(header_bytes, bytes):
                    continue
                # Extract UID from the response flags
                uid = self._extract_uid_from_response(item[0])
                if uid is None:
                    continue
                msg = email_lib.message_from_bytes(header_bytes)
                summaries.append(self._parse_header(uid, msg))

        return summaries

    @staticmethod
    def _extract_uid_from_response(flags_bytes) -> int | None:
        """Extract UID number from IMAP response flags like b'1 (UID 101 ...)'.  """
        import re
        flags_str = flags_bytes.decode("utf-8", errors="replace") if isinstance(flags_bytes, bytes) else str(flags_bytes)
        match = re.search(r"UID\s+(\d+)", flags_str)
        if match:
            return int(match.group(1))
        return None

    @staticmethod
    def _parse_header(uid: int, msg) -> dict:
        """Parse email header into a summary dict."""
        from_header = msg.get("From", "")
        # Parse "Name <addr>" format
        from_name = ""
        from_addr = from_header
        if "<" in from_header and ">" in from_header:
            name_part = from_header.split("<")[0].strip().strip('"')
            addr_part = from_header.split("<")[1].split(">")[0].strip()
            from_name = name_part
            from_addr = addr_part

        subject = msg.get("Subject", "(无主题)")
        # Decode encoded subject
        from .email_connection import decode_mime_header
        subject = decode_mime_header(subject) if subject else "(无主题)"
        date = msg.get("Date", "")

        return {
            "uid": uid,
            "from_name": from_name,
            "from_addr": from_addr,
            "subject": subject,
            "date": date,
        }

    def _get_trash_folder(self, config) -> str | None:
        """Get the Trash folder name for the current IMAP server."""
        mgr = ConnectionManager.get_instance()
        imap = mgr.get_imap(config)
        conn = imap.connection

        # Deselect current folder first
        if imap._selected_folder is not None:
            try:
                conn.close()
                imap._selected_folder = None
            except Exception:
                pass

        return _find_trash_folder(conn)

    def execute(self, folder: str, uids: list[int], confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        # Validate UIDs
        if not uids:
            return "错误：请提供要删除的邮件 UID 列表（uids 不能为空）。"

        if len(uids) > MAX_BATCH_SIZE:
            return f"错误：单次最多删除 {MAX_BATCH_SIZE} 封邮件，当前请求 {len(uids)} 封。请分批操作。"

        # Deduplicate and sort
        unique_uids = sorted(set(uids))

        is_trash = _is_trash_folder(folder)

        # ---- Preview mode (not confirmed) ----
        if not confirmed:
            try:
                summaries = self._fetch_email_summaries(config, folder, unique_uids)
            except imaplib.IMAP4.error as e:
                return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
            except Exception as e:
                return f"获取邮件信息时出错：{type(e).__name__}: {e}"

            if not summaries:
                return (
                    f"未找到文件夹「{folder}」中指定 UID 的邮件。\n"
                    f"可能原因：\n"
                    f"1. 邮件已被删除或移至其他文件夹\n"
                    f"2. UID 无效\n"
                    f"请重新使用 read_inbox 或 search_email 获取最新的邮件列表。"
                )

            # Check which UIDs were not found
            found_uids = {s["uid"] for s in summaries}
            missing_uids = [u for u in unique_uids if u not in found_uids]

            if is_trash:
                # Permanent deletion warning
                header = f"⛔ 即将永久删除以下 {len(summaries)} 封邮件（不可恢复！）:\n"
                footer = (
                    "\n🚫 这些邮件已在垃圾箱中，确认后将永久删除，无法恢复！\n"
                    "确认永久删除请回复「确认永久删除」。"
                )
            else:
                header = f"⚠️ 即将删除以下 {len(summaries)} 封邮件（移至垃圾箱，可恢复）:\n"
                footer = (
                    "\n📦 这些邮件将被移至垃圾箱，如需恢复请到垃圾箱中找回。\n"
                    "确认删除请回复「确认删除」。"
                )

            lines = [header]
            for s in summaries:
                from_display = f"{s['from_name']} <{s['from_addr']}>" if s['from_name'] else s['from_addr']
                lines.append(
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"  UID {s['uid']} | 发件人: {from_display}\n"
                    f"          | 主题: {s['subject']}\n"
                    f"          | 日期: {s['date']}"
                )

            if missing_uids:
                lines.append(
                    f"\n⚠️ 以下 UID 未找到对应邮件（已跳过）：{', '.join(str(u) for u in missing_uids)}"
                )

            lines.append(footer)
            return "\n".join(lines)

        # ---- Confirmed: execute deletion ----
        # Re-fetch to validate UIDs still exist
        try:
            summaries = self._fetch_email_summaries(config, folder, unique_uids)
        except imaplib.IMAP4.error as e:
            return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
        except Exception as e:
            return f"获取邮件信息时出错：{type(e).__name__}: {e}"

        if not summaries:
            return (
                f"未找到文件夹「{folder}」中指定 UID 的邮件，没有执行删除操作。\n"
                f"请重新使用 read_inbox 或 search_email 获取最新的邮件列表。"
            )

        found_uids = {s["uid"] for s in summaries}
        valid_uids = [u for u in unique_uids if u in found_uids]

        if not valid_uids:
            return "没有有效的邮件可以删除。"

        mgr = ConnectionManager.get_instance()
        imap = mgr.get_imap(config)

        success_count = 0
        failed_items = []

        if is_trash:
            # Permanent deletion: mark as \Deleted + EXPUNGE
            try:
                conn = imap.select(folder, readonly=False)
                uid_str = ",".join(str(u) for u in valid_uids)
                status, _ = conn.uid("store", uid_str, "+FLAGS", "\\Deleted")
                if status == "OK":
                    conn.expunge()
                    success_count = len(valid_uids)
                else:
                    # Fallback: try one by one
                    for uid in valid_uids:
                        try:
                            s, _ = conn.uid("store", str(uid), "+FLAGS", "\\Deleted")
                            if s == "OK":
                                success_count += 1
                            else:
                                failed_items.append(f"UID {uid}")
                        except Exception as e:
                            failed_items.append(f"UID {uid} ({e})")
                    if success_count > 0:
                        conn.expunge()
            except Exception as e:
                return f"永久删除邮件时出错：{type(e).__name__}: {e}"
        else:
            # Move to Trash: COPY to Trash + mark \Deleted + EXPUNGE
            trash_folder = self._get_trash_folder(config)

            if trash_folder is None:
                # No Trash folder found — warn and do permanent deletion
                try:
                    conn = imap.select(folder, readonly=False)
                    uid_str = ",".join(str(u) for u in valid_uids)
                    # Try to mark as deleted directly (no Trash to move to)
                    status, _ = conn.uid("store", uid_str, "+FLAGS", "\\Deleted")
                    if status == "OK":
                        conn.expunge()
                        return (
                            f"⚠️ 未找到垃圾箱文件夹，已直接永久删除 {len(valid_uids)} 封邮件（不可恢复）。\n"
                            f"如需恢复请联系邮件服务商。"
                        )
                    else:
                        return "删除邮件失败：无法标记邮件为已删除。"
                except Exception as e:
                    return f"删除邮件时出错：{type(e).__name__}: {e}"

            # Copy to Trash first, then delete from source
            try:
                conn = imap.select(folder, readonly=False)
                copy_failed = []
                for uid in valid_uids:
                    try:
                        status, _ = conn.uid("copy", str(uid), trash_folder)
                        if status != "OK":
                            copy_failed.append(uid)
                    except Exception:
                        copy_failed.append(uid)

                # Only delete emails that were successfully copied
                uids_to_delete = [u for u in valid_uids if u not in copy_failed]
                if uids_to_delete:
                    uid_str = ",".join(str(u) for u in uids_to_delete)
                    status, _ = conn.uid("store", uid_str, "+FLAGS", "\\Deleted")
                    if status == "OK":
                        conn.expunge()
                        success_count = len(uids_to_delete)
                    else:
                        # Fallback: try one by one
                        for uid in uids_to_delete:
                            try:
                                s, _ = conn.uid("store", str(uid), "+FLAGS", "\\Deleted")
                                if s == "OK":
                                    success_count += 1
                                else:
                                    failed_items.append(f"UID {uid}")
                            except Exception as e:
                                failed_items.append(f"UID {uid} ({e})")
                        if success_count > 0:
                            conn.expunge()

                if copy_failed:
                    failed_items.extend(f"UID {u}（复制到垃圾箱失败）" for u in copy_failed)

            except Exception as e:
                return f"移动邮件到垃圾箱时出错：{type(e).__name__}: {e}"

        # Build result message
        if is_trash:
            result = f"✅ 已永久删除 {success_count} 封邮件（不可恢复）。"
        else:
            result = f"✅ 已将 {success_count} 封邮件移至垃圾箱。如需恢复，请到垃圾箱中找回。"

        if failed_items:
            result += f"\n\n⚠️ 以下邮件操作失败：\n" + "\n".join(f"  - {item}" for item in failed_items)

        # Report any UIDs that were not found
        missing_uids = [u for u in unique_uids if u not in found_uids]
        if missing_uids:
            result += f"\n\nℹ️ 以下 UID 未找到对应邮件（已跳过）：{', '.join(str(u) for u in missing_uids)}"

        return result
