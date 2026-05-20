"""Download attachment tool - download email attachment with risk analysis and user confirmation."""

import os
import imaplib
import email as email_lib
from pathlib import Path
from .base import Tool
from .email_connection import decode_mime_header, parse_email_message
from .email_connection_pool import ConnectionManager, CachedEmail, CachedAttachment


# Dangerous file extensions (high risk)
DANGEROUS_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".wsf", ".wsh", ".scr", ".pif", ".dll", ".msi", ".msp", ".mst",
    ".cpl", ".hta", ".inf", ".reg", ".rgs", ".sct", ".shb", ".shs",
    ".lnk", ".scf", ".url", ".ade", ".adp", ".app", ".bas", ".chm",
    ".cnt", ".crt", ".der", ".diagcab", ".fxp", ".gadget", ".grp",
    ".hlp", ".hpj", ".inf", ".ins", ".isp", ".its", ".jse", ".ksh",
    ".mad", ".maf", ".mag", ".mam", ".maq", ".mar", ".mas", ".mat",
    ".mau", ".mav", ".maw", ".mcf", ".mda", ".mdb", ".mde", ".mdt",
    ".mdw", ".mdz", ".msc", ".msh", ".msh1", ".msh2", ".mshxml",
    ".msh1xml", ".msh2xml", ".ops", ".pcd", ".pl", ".plg", ".prf",
    ".prg", ".pst", ".scf", ".shs", ".sct", ".sys", ".tlb", ".tsp",
    ".vb", ".vbe", ".vbs", ".vsmacros", ".vss", ".vst", ".vsw", ".ws",
    ".wsc", ".wsf", ".wsh", ".xbap",
}

# Macro-enabled file extensions (medium risk)
MACRO_EXTENSIONS = {
    ".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".potm", ".ppam",
    ".sldm", ".xlam",
}

# Archive extensions (medium risk)
ARCHIVE_EXTENSIONS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".ace",
    ".arj", ".cab", ".iso", ".img", ".dmg",
}

# Known safe MIME type → extension mappings
SAFE_MIME_MAP = {
    "application/pdf": {".pdf"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {".xlsx"},
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": {".pptx"},
    "text/plain": {".txt", ".csv", ".log"},
    "text/csv": {".csv"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
    "image/svg+xml": {".svg"},
    "image/bmp": {".bmp"},
    "audio/mpeg": {".mp3"},
    "audio/wav": {".wav"},
    "video/mp4": {".mp4"},
    "application/json": {".json"},
    "application/xml": {".xml"},
    "text/html": {".html", ".htm"},
}

# Dangerous MIME types
DANGEROUS_MIME_TYPES = {
    "application/x-msdownload",
    "application/x-msdos-program",
    "application/x-msi",
    "application/x-executable",
    "application/x-dosexec",
    "application/x-bat",
    "application/x-csh",
    "application/x-sh",
    "application/x-shar",
    "application/x-shellscript",
    "application/vnd.ms-cab-compressed",
}


def _analyze_risk(filename: str, content_type: str, size: int) -> list[dict]:
    """Analyze attachment risk. Returns list of risk findings."""
    findings = []
    ext = Path(filename).suffix.lower()
    base_name = Path(filename).stem

    # 1. Dangerous extension
    if ext in DANGEROUS_EXTENSIONS:
        findings.append({
            "level": "high",
            "icon": "🔴",
            "message": f"危险扩展名：{ext} 为可执行文件，可能包含恶意代码",
        })

    # 2. Double extension check
    base_ext = Path(base_name).suffix.lower()
    if base_ext and ext in DANGEROUS_EXTENSIONS:
        findings.append({
            "level": "high",
            "icon": "🔴",
            "message": f"双重扩展名：文件名包含 {base_ext}{ext}，极可能为伪装的恶意文件",
        })

    # 3. Macro-enabled files
    if ext in MACRO_EXTENSIONS:
        findings.append({
            "level": "medium",
            "icon": "🟡",
            "message": f"宏文件：{ext} 可包含自动执行的 VBA 宏，可能携带恶意代码",
        })

    # 4. Archive files
    if ext in ARCHIVE_EXTENSIONS:
        findings.append({
            "level": "medium",
            "icon": "🟡",
            "message": f"压缩包：{ext} 文件可能包含恶意内容，建议解压后检查",
        })

    # 5. MIME type vs extension mismatch
    if ext not in DANGEROUS_EXTENSIONS and ext not in MACRO_EXTENSIONS:
        expected_exts = SAFE_MIME_MAP.get(content_type)
        if expected_exts and ext not in expected_exts:
            findings.append({
                "level": "high",
                "icon": "🔴",
                "message": f"MIME 与扩展名不匹配：文件类型为 {content_type}，但扩展名为 {ext}，可能为伪装文件",
            })

    # 6. Dangerous MIME type
    if content_type in DANGEROUS_MIME_TYPES:
        findings.append({
            "level": "high",
            "icon": "🔴",
            "message": f"危险文件类型：{content_type} 为可执行程序类型",
        })

    # 7. Large file warning
    if size > 10 * 1024 * 1024:  # 10 MB
        size_mb = size / (1024 * 1024)
        findings.append({
            "level": "info",
            "icon": "🔵",
            "message": f"大文件：文件大小 {size_mb:.1f} MB，下载可能需要较长时间",
        })

    # If no findings, mark as safe
    if not findings:
        findings.append({
            "level": "safe",
            "icon": "✅",
            "message": "文件扩展名安全",
        })
        findings.append({
            "level": "safe",
            "icon": "✅",
            "message": "无双重扩展名",
        })
        expected_exts = SAFE_MIME_MAP.get(content_type)
        if expected_exts and ext in expected_exts:
            findings.append({
                "level": "safe",
                "icon": "✅",
                "message": "MIME 类型与扩展名匹配",
            })

    return findings


def _format_size(size: int) -> str:
    """Format file size in human-readable form."""
    if size < 1024:
        return f"{size} 字节"
    elif size < 1024 * 1024:
        return f"{size} 字节 ({size / 1024:.1f} KB)"
    else:
        return f"{size} 字节 ({size / (1024 * 1024):.1f} MB)"


def _get_unique_path(save_path: Path) -> Path:
    """Get a unique file path by appending (1), (2), etc. if file exists."""
    if not save_path.exists():
        return save_path

    stem = save_path.stem
    suffix = save_path.suffix
    parent = save_path.parent
    counter = 1
    while True:
        new_path = parent / f"{stem}({counter}){suffix}"
        if not new_path.exists():
            return new_path
        counter += 1


class DownloadAttachmentTool(Tool):
    name = "download_attachment"
    description = (
        "下载指定邮件的附件。下载前会进行安全风险分析并展示预览信息，需用户确认后才真正下载。"
        "需要先通过 read_inbox 或 search_email 获取邮件的 folder 和 uid，以及附件文件名。"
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
            "filename": {
                "type": "string",
                "description": "要下载的单个附件文件名。与 filenames 二选一，优先使用 filenames 实现批量下载。",
            },
            "filenames": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要下载的多个附件文件名列表，一次获取邮件并批量下载所有指定附件。与 filename 二选一。",
            },
            "save_dir": {
                "type": "string",
                "description": "保存目录的绝对路径，默认为用户下载目录（~/Downloads）。",
                "default": "",
            },
            "confirmed": {
                "type": "boolean",
                "description": "用户是否已确认下载。必须为 true 才会真正下载文件。默认为 false，此时只返回风险分析和预览。",
                "default": False,
            },
        },
        "required": ["folder", "uid"],
    }

    def _fetch_email_attachments(self, config, folder: str, uid: int) -> dict | None:
        """Fetch all attachments from an email by folder+uid.

        Returns dict with email metadata + list of attachment dicts,
        or None if the email itself is not found.
        Includes automatic retry on IMAP connection errors.
        """
        mgr = ConnectionManager.get_instance()
        imap = mgr.get_imap(config)

        for attempt in range(2):  # 最多重试 1 次
            try:
                conn = imap.select(folder, readonly=True)
                status, msg_data = conn.uid("fetch", str(uid), "(RFC822)")
                if status != "OK" or not msg_data or msg_data[0] is None:
                    return None

                raw_email = msg_data[0][1]
                msg = email_lib.message_from_bytes(raw_email)

                # Parse email metadata
                parsed = parse_email_message(msg)

                # Collect all attachments
                attachments = []
                if msg.is_multipart():
                    for part in msg.walk():
                        disposition = str(part.get("Content-Disposition", ""))
                        if "attachment" in disposition or "inline" in disposition:
                            att_filename = part.get_filename()
                            if att_filename:
                                att_filename = decode_mime_header(att_filename)
                                payload = part.get_payload(decode=True)
                                content_type = part.get_content_type()
                                size = len(payload) if payload else 0
                                attachments.append({
                                    "filename": att_filename,
                                    "content_type": content_type,
                                    "size": size,
                                    "payload": payload,
                                })

                return {
                    "subject": parsed["subject"],
                    "attachments_meta": parsed["attachments"],  # lightweight list from parser
                    "attachments": attachments,  # full payload list
                    "message_id": parsed["message_id"],
                    "references": parsed["references"],
                    "in_reply_to": parsed["in_reply_to"],
                    "from_name": parsed["from_name"],
                    "from_addr": parsed["from_addr"],
                    "to": parsed["to"],
                    "date": parsed["date"],
                    "body": parsed["body"],
                }

            except imaplib.IMAP4.error:
                if attempt == 0:
                    imap.force_close()  # 强制重置，下次循环建立新连接
                    continue
                raise

        return None  # unreachable, but for safety

    def execute(self, folder: str, uid: int, filename: str = "", filenames: list[str] | None = None,
                save_dir: str = "", confirmed: bool = False, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        # Normalize: single filename → filenames list
        if filenames:
            target_names = list(filenames)
        elif filename:
            target_names = [filename]
        else:
            return "错误：请提供 filename 或 filenames 参数指定要下载的附件。"

        mgr = ConnectionManager.get_instance()
        cache = mgr.cache

        # Resolve save directory
        if save_dir:
            save_path_dir = Path(save_dir)
        else:
            save_path_dir = Path.home() / "Downloads"

        # ---- Helper: get attachments (cache or fetch) ----
        def _get_email_data():
            """Get email data with all attachments. Returns (result_dict, from_cache_bool)."""
            # Try to satisfy entirely from cache
            cached_attachments = {}
            for name in target_names:
                ca = cache.get_attachment(folder, uid, name)
                if ca:
                    cached_attachments[name] = ca
                else:
                    break  # cache incomplete, need to fetch
            else:
                # All targets found in cache
                cached_email = cache.get_email(folder, uid)
                return {
                    "subject": cached_email.subject if cached_email else "",
                    "attachments_meta": cached_email.attachments if cached_email else [],
                    "attachments": [
                        {
                            "filename": ca.filename,
                            "content_type": ca.content_type,
                            "size": ca.size,
                            "payload": ca.payload,
                        }
                        for ca in cached_attachments.values()
                    ],
                }, True

            # Cache incomplete — fetch from IMAP
            try:
                result = self._fetch_email_attachments(config, folder, uid)
            except imaplib.IMAP4.error as e:
                return {"error": f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"}, False
            except Exception as e:
                return {"error": f"获取附件时出错：{type(e).__name__}: {e}"}, False

            if result is None:
                return {"error": (
                    f"未找到文件夹「{folder}」中 UID 为 {uid} 的邮件。\n"
                    f"可能原因：\n"
                    f"1. 该邮件已被删除或移至其他文件夹\n"
                    f"2. UID 已过期（邮箱发生了迁移或重建）\n"
                    f"请重新使用 read_inbox 或 search_email 获取最新的邮件列表。"
                )}, False

            # Cache email metadata and all attachment payloads
            cache.put_email(CachedEmail(
                folder=folder, uid=uid,
                message_id=result.get("message_id", ""),
                references=result.get("references", ""),
                in_reply_to=result.get("in_reply_to", ""),
                subject=result.get("subject", ""),
                from_name=result.get("from_name", ""),
                from_addr=result.get("from_addr", ""),
                to=result.get("to", ""),
                date=result.get("date", ""),
                body=result.get("body", ""),
                attachments=result.get("attachments_meta", []),
            ))
            for att in result.get("attachments", []):
                cache.put_attachment(CachedAttachment(
                    folder=folder, uid=uid,
                    filename=att["filename"],
                    content_type=att["content_type"],
                    size=att["size"],
                    payload=att["payload"],
                ))

            return result, False

        # ---- Preview mode (not confirmed) ----
        if not confirmed:
            result, from_cache = _get_email_data()
            if "error" in result:
                return result["error"]

            all_attachments = {att["filename"]: att for att in result.get("attachments", [])}
            subject = result.get("subject", "")

            # Build preview for each target attachment
            preview_parts = []
            has_high_risk = False

            for name in target_names:
                att = all_attachments.get(name)
                if att is None:
                    # Attachment not found — show available list
                    available = result.get("attachments_meta", [])
                    if not available:
                        preview_parts.append(f"❌ 附件「{name}」未找到，邮件「{subject}」没有附件。")
                    else:
                        att_list = "\n".join(
                            f"  - {a['filename']} ({_format_size(a['size'])})"
                            for a in available
                        )
                        preview_parts.append(
                            f"❌ 附件「{name}」未找到。\n"
                            f"该邮件的附件列表：\n{att_list}\n"
                            f"请检查文件名是否正确。"
                        )
                    continue

                save_path = save_path_dir / name
                risk_findings = _analyze_risk(name, att["content_type"], att["size"])
                risk_lines = []
                for finding in risk_findings:
                    risk_lines.append(f"  {finding['icon']} {finding['message']}")
                    if finding["level"] == "high":
                        has_high_risk = True

                preview_parts.append(
                    f"📎 {name}\n"
                    f"  大小：{_format_size(att['size'])}\n"
                    f"  类型：{att['content_type']}\n"
                    f"  保存至：{_get_unique_path(save_path)}\n"
                    f"  安全分析：\n" + "\n".join(risk_lines)
                )

            preview = (
                f"📋 附件下载预览\n"
                f"邮件主题：{subject}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                + "\n\n".join(preview_parts)
                + "\n━━━━━━━━━━━━━━━━━━━━\n"
            )

            if has_high_risk:
                preview += (
                    "⛔ 存在高危风险附件，强烈建议不要下载！\n"
                    "如仍需下载请回复「确认下载」。"
                )
            else:
                preview += (
                    "⚠️ 下载前请确认以上信息无误。\n"
                    "确认下载请回复「确认下载」。"
                )

            return preview

        # ---- Confirmed: download ----
        result, from_cache = _get_email_data()
        if "error" in result:
            return result["error"]

        all_attachments = {att["filename"]: att for att in result.get("attachments", [])}
        subject = result.get("subject", "")

        success_list = []
        failed_list = []

        try:
            save_path_dir.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            return f"错误：没有写入目录「{save_path_dir}」的权限，请更换保存目录。"

        for name in target_names:
            att = all_attachments.get(name)
            if att is None:
                available = result.get("attachments_meta", [])
                if not available:
                    failed_list.append(f"❌ {name} — 邮件「{subject}」没有附件")
                else:
                    att_list = "、".join(a["filename"] for a in available)
                    failed_list.append(f"❌ {name} — 未找到（可用：{att_list}）")
                continue

            try:
                actual_save_path = _get_unique_path(save_path_dir / name)
                with open(actual_save_path, "wb") as f:
                    f.write(att["payload"])
                success_list.append(f"✅ {name} → {actual_save_path}（{_format_size(att['size'])}）")
            except PermissionError:
                failed_list.append(f"❌ {name} — 没有写入权限")
            except OSError as e:
                failed_list.append(f"❌ {name} — {type(e).__name__}: {e}")

        # Build result message
        parts = []
        if success_list:
            parts.append("下载成功：\n" + "\n".join(success_list))
        if failed_list:
            parts.append("下载失败：\n" + "\n".join(failed_list))

        return "\n\n".join(parts) if parts else "没有可下载的附件。"
