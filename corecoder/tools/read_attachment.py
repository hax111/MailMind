"""Read attachment tool - extract text content from email attachments using LangChain loaders."""

import os
import tempfile
import imaplib
import email as email_lib
from pathlib import Path

from .base import Tool
from .email_connection import decode_mime_header, parse_email_message
from .email_connection_pool import ConnectionManager, CachedEmail, CachedAttachment


# Supported format extensions (lowercase, with dot)
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".csv"}


def _extract_text(file_path: str) -> str:
    """Extract text content from a file using the appropriate LangChain loader.

    Returns the extracted text, or an error message string.
    """
    ext = Path(file_path).suffix.lower()

    try:
        if ext == ".pdf":
            from langchain_community.document_loaders import PyPDFLoader
            loader = PyPDFLoader(file_path)
            docs = loader.load()
            return "\n\n".join(doc.page_content for doc in docs)

        elif ext == ".docx":
            from langchain_community.document_loaders import Docx2txtLoader
            loader = Docx2txtLoader(file_path)
            docs = loader.load()
            return "\n\n".join(doc.page_content for doc in docs)

        elif ext == ".txt":
            from langchain_community.document_loaders import TextLoader
            loader = TextLoader(file_path, encoding="utf-8")
            docs = loader.load()
            return "\n\n".join(doc.page_content for doc in docs)

        elif ext == ".csv":
            from langchain_community.document_loaders import CSVLoader
            loader = CSVLoader(file_path, encoding="utf-8")
            docs = loader.load()
            return "\n\n".join(doc.page_content for doc in docs)

        else:
            return f"不支持该格式（{ext}），目前支持的格式：pdf、docx、txt、csv"

    except ImportError as e:
        return f"缺少必要的依赖包来解析 {ext} 文件：{e}。请运行 pip install 安装对应依赖。"
    except Exception as e:
        return f"解析 {ext} 文件时出错：{type(e).__name__}: {e}"


def _fetch_attachment_payload(config, folder: str, uid: int, filename: str) -> bytes | None:
    """Fetch a single attachment's payload from IMAP.

    Returns the raw bytes, or None if not found.
    Includes automatic retry on IMAP connection errors.
    """
    mgr = ConnectionManager.get_instance()

    # Try cache first
    cached = mgr.cache.get_attachment(folder, uid, filename)
    if cached and cached.payload:
        return cached.payload

    # Fetch from IMAP
    imap = mgr.get_imap(config)

    for attempt in range(2):
        try:
            conn = imap.select(folder, readonly=True)
            status, msg_data = conn.uid("fetch", str(uid), "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                return None

            raw_email = msg_data[0][1]
            msg = email_lib.message_from_bytes(raw_email)

            # Cache email metadata
            parsed = parse_email_message(msg)
            cache = mgr.cache
            cache.put_email(CachedEmail(
                folder=folder, uid=uid,
                message_id=parsed["message_id"],
                references=parsed["references"],
                in_reply_to=parsed["in_reply_to"],
                subject=parsed["subject"],
                from_name=parsed["from_name"],
                from_addr=parsed["from_addr"],
                to=parsed["to"],
                date=parsed["date"],
                body=parsed["body"],
                attachments=parsed["attachments"],
            ))

            # Find and cache the target attachment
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

                            # Cache every attachment found
                            cache.put_attachment(CachedAttachment(
                                folder=folder, uid=uid,
                                filename=att_filename,
                                content_type=content_type,
                                size=size,
                                payload=payload,
                            ))

                            if att_filename == filename:
                                return payload

            return None  # Attachment not found in this email

        except imaplib.IMAP4.error:
            if attempt == 0:
                imap.force_close()
                continue
            raise

    return None


class ReadAttachmentTool(Tool):
    name = "read_attachment"
    description = (
        "读取指定邮件附件的文本内容。支持格式：pdf、docx、txt、csv。"
        "需要提供 folder、uid 和 filename 参数来定位附件。"
        "不支持图片、音视频、压缩包等格式。"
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
                "description": "附件文件名，如 report.pdf。",
            },
        },
        "required": ["folder", "uid", "filename"],
    }

    def execute(self, folder: str, uid: int, filename: str, **kwargs) -> str:
        from corecoder.config import Config

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return "错误：邮箱账号或授权码未配置。请在 .env 文件中设置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE。"

        # Check format support
        ext = Path(filename).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return (
                f"不支持该格式（{ext}），目前支持的内容解析格式：pdf、docx、txt、csv。"
                f"建议使用 download_attachment 下载到本地后查看。"
            )

        # Fetch attachment payload
        try:
            payload = _fetch_attachment_payload(config, folder, uid, filename)
        except imaplib.IMAP4.error as e:
            return f"IMAP 连接错误：{e}\n请检查邮箱账号和授权码是否正确。"
        except Exception as e:
            return f"获取附件时出错：{type(e).__name__}: {e}"

        if payload is None:
            return (
                f"未找到文件夹「{folder}」中 UID 为 {uid} 的邮件的附件「{filename}」。\n"
                f"可能原因：\n"
                f"1. 邮件或附件不存在\n"
                f"2. 文件名不匹配\n"
                f"请重新使用 read_inbox 或 search_email 获取最新的邮件列表，确认附件文件名。"
            )

        if len(payload) == 0:
            return f"附件「{filename}」内容为空。"

        # Write to temp file, extract text, then cleanup
        tmp_dir = tempfile.mkdtemp(prefix="mailmind_")
        tmp_path = os.path.join(tmp_dir, filename)

        try:
            with open(tmp_path, "wb") as f:
                f.write(payload)

            text = _extract_text(tmp_path)

            if not text or not text.strip():
                return f"附件「{filename}」未能提取到文本内容。文件可能是扫描件或纯图片 PDF，建议使用 download_attachment 下载到本地查看。"

            return text

        finally:
            # Cleanup temp file
            try:
                os.remove(tmp_path)
                os.rmdir(tmp_dir)
            except OSError:
                pass
