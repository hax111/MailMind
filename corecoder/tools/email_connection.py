"""Email connection utilities - shared IMAP/SMTP connection management."""

import imaplib
import smtplib
import email
from email.header import decode_header
from email.utils import parseaddr
from contextlib import contextmanager
import re
from bs4 import BeautifulSoup, Comment


def decode_mime_header(value: str) -> str:
    """Decode MIME encoded header value."""
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for part, charset in parts:
        if isinstance(part, bytes):
            decoded.append(part.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(part)
    return "".join(decoded)


def html_to_text(html_content: str) -> str:
    """Convert HTML email body to structured Markdown text."""
    if not html_content or not html_content.strip():
        return ""

    soup = BeautifulSoup(html_content, "html.parser")

    # Remove script and style tags
    for tag in soup(["script", "style"]):
        tag.decompose()

    result = _element_to_markdown(soup)

    # Clean up excessive blank lines
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def _element_to_markdown(element):
    """Recursively convert a BeautifulSoup element tree to Markdown text."""
    # Text node (NavigableString)
    if element.name is None:
        if isinstance(element, Comment):
            return ""
        text = str(element)
        text = re.sub(r"[ \t]+", " ", text)
        return text

    tag = element.name

    # Pre-formatted text - preserve whitespace
    if tag == "pre":
        code_tag = element.find("code")
        code_text = (code_tag or element).get_text()
        return f"\n```\n{code_text}\n```\n"

    # Headings
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(tag[1])
        text = element.get_text(strip=True)
        return f"\n{'#' * level} {text}\n"

    # Horizontal rule
    if tag == "hr":
        return "\n---\n"

    # Line break
    if tag == "br":
        return "\n"

    # Inline formatting
    if tag in ("strong", "b"):
        text = element.get_text(strip=True)
        return f"**{text}**" if text else ""

    if tag in ("em", "i"):
        text = element.get_text(strip=True)
        return f"*{text}*" if text else ""

    if tag in ("s", "strike", "del"):
        text = element.get_text(strip=True)
        return f"~~{text}~~" if text else ""

    # Links
    if tag == "a":
        text = element.get_text(strip=True)
        href = element.get("href", "")
        if href and href != text:
            return f"{text}({href})"
        return text

    # Images
    if tag == "img":
        alt = element.get("alt", "图片")
        src = element.get("src", "")
        return f"[{alt}]({src})" if src else f"[{alt}]"

    # Blockquote
    if tag == "blockquote":
        inner = _children_to_markdown(element).strip()
        lines = inner.split("\n")
        return "\n" + "\n".join(f"> {line}" for line in lines) + "\n"

    # Table
    if tag == "table":
        return _table_to_markdown(element)

    # Ordered list
    if tag == "ol":
        items = []
        for i, li in enumerate(element.find_all("li", recursive=False), 1):
            inner = _children_to_markdown(li).strip()
            items.append(f"{i}. {inner}")
        return "\n" + "\n".join(items) + "\n"

    # Unordered list
    if tag == "ul":
        items = []
        for li in element.find_all("li", recursive=False):
            inner = _children_to_markdown(li).strip()
            items.append(f"- {inner}")
        return "\n" + "\n".join(items) + "\n"

    # Paragraph
    if tag == "p":
        inner = _children_to_markdown(element)
        return f"\n{inner.strip()}\n"

    # Block-level containers
    if tag in ("div", "section", "article", "main", "header", "footer", "nav"):
        inner = _children_to_markdown(element)
        return f"\n{inner}\n"

    # List item (fallback when not inside ol/ul handler)
    if tag == "li":
        inner = _children_to_markdown(element).strip()
        return f"- {inner}\n"

    # Default: process children
    return _children_to_markdown(element)


def _children_to_markdown(element):
    """Convert all children of an element to Markdown."""
    parts = []
    for child in element.children:
        parts.append(_element_to_markdown(child))
    return "".join(parts)


def _table_to_markdown(table):
    """Convert HTML table to Markdown table."""
    rows = []
    for tr in table.find_all("tr"):
        cells = []
        for cell in tr.find_all(["td", "th"]):
            cells.append(cell.get_text(strip=True))
        if cells:
            rows.append(cells)

    if not rows:
        return ""

    max_cols = max(len(row) for row in rows)
    for row in rows:
        while len(row) < max_cols:
            row.append("")

    lines = []
    lines.append("| " + " | ".join(rows[0]) + " |")
    lines.append("| " + " | ".join(["---"] * max_cols) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")

    return "\n" + "\n".join(lines) + "\n"


def parse_email_message(msg: email.message.Message) -> dict:
    """Parse an email.message.Message into a structured dict."""
    subject = decode_mime_header(msg.get("Subject", ""))
    from_raw = decode_mime_header(msg.get("From", ""))
    from_name, from_addr = parseaddr(from_raw)
    to_raw = decode_mime_header(msg.get("To", ""))
    date = msg.get("Date", "")
    message_id = msg.get("Message-ID", "")
    references = msg.get("References", "")
    in_reply_to = msg.get("In-Reply-To", "")

    body_text = ""
    body_html = ""
    attachments = []

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition", ""))

            # Collect attachment metadata
            if "attachment" in disposition or "inline" in disposition:
                filename = part.get_filename()
                if filename:
                    filename = decode_mime_header(filename)
                    payload = part.get_payload(decode=True)
                    size = len(payload) if payload else 0
                    attachments.append({
                        "filename": filename,
                        "content_type": content_type,
                        "size": size,
                    })
                if "attachment" in disposition:
                    continue  # Attachment content not added to body

            try:
                payload = part.get_payload(decode=True)
                if payload is None:
                    continue
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                if content_type == "text/plain":
                    body_text = text
                elif content_type == "text/html":
                    body_html = text
            except Exception:
                continue
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload:
                charset = msg.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
                content_type = msg.get_content_type()
                if content_type == "text/html":
                    body_html = text
                else:
                    body_text = text
        except Exception:
            pass

    # Prefer plain text, fall back to HTML converted to text
    body = body_text if body_text.strip() else html_to_text(body_html) if body_html.strip() else ""

    return {
        "subject": subject,
        "from_name": from_name or from_addr,
        "from_addr": from_addr,
        "to": to_raw,
        "date": date,
        "body": body[:5000],  # Truncate very long bodies
        "message_id": message_id,
        "references": references,
        "in_reply_to": in_reply_to,
        "attachments": attachments,
        "has_attachments": len(attachments) > 0,
    }


@contextmanager
def imap_connect(config):
    """Context manager for IMAP connection."""
    conn = imaplib.IMAP4_SSL(config.imap_server, config.imap_port)
    try:
        conn.login(config.email_account, config.email_auth_code)
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass
        conn.logout()


@contextmanager
def smtp_connect(config):
    """Context manager for SMTP connection."""
    conn = smtplib.SMTP_SSL(config.smtp_server, config.smtp_port)
    try:
        conn.login(config.email_account, config.email_auth_code)
        yield conn
    finally:
        conn.quit()
