"""Email connection utilities - shared IMAP/SMTP connection management."""

import imaplib
import smtplib
import email
from email.header import decode_header
from email.utils import parseaddr
from contextlib import contextmanager
from bs4 import BeautifulSoup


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
    """Convert HTML email body to plain text."""
    soup = BeautifulSoup(html_content, "html.parser")
    return soup.get_text(separator="\n", strip=True)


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

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition", ""))
            if "attachment" in disposition:
                continue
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
