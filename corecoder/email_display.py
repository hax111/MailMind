"""Email display module — Rich terminal rendering for email data.

This module intercepts tool results and renders them with rich formatting
in the terminal. The LLM still receives plain text results for reasoning;
this is a purely visual enhancement layer.

Architecture:
    Tool executes → plain text result → on_tool_complete callback
                                              ↓
                                   display_tool_result() dispatches
                                              ↓
                               parse_*() → render_*() → console.print()
"""

import re
from datetime import datetime
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from rich import box


# ---------------------------------------------------------------------------
#  Parsing helpers — extract structured data from tool plain-text output
# ---------------------------------------------------------------------------

def _parse_email_list_result(result: str) -> list[dict]:
    """Parse email list output from read_inbox / search_email.

    Returns list of dicts with keys:
        subject, from_name, from_addr, date, uid, body, attachments
    """
    emails = []
    blocks = re.split(r"---\s*邮件\s*---", result)
    for block in blocks:
        if not block.strip():
            continue
        email = {}
        # Subject
        m = re.search(r"主题[：:]\s*(.+)", block)
        if m:
            email["subject"] = m.group(1).strip()
        # From
        m = re.search(r"发件人[：:]\s*(.+?)\s*<(.+?)>", block)
        if m:
            email["from_name"] = m.group(1).strip()
            email["from_addr"] = m.group(2).strip()
        else:
            m = re.search(r"发件人[：:]\s*(.+)", block)
            if m:
                email["from_name"] = m.group(1).strip()
                email["from_addr"] = ""
        # Date
        m = re.search(r"日期[：:]\s*(.+)", block)
        if m:
            email["date"] = m.group(1).strip()
        # UID
        m = re.search(r"UID[：:]\s*(.+)", block)
        if m:
            email["uid"] = m.group(1).strip()
        # Body
        m = re.search(r"正文[：:]\s*(.+?)(?:\n附件|$)", block, re.DOTALL)
        if m:
            email["body"] = m.group(1).strip()
        else:
            m = re.search(r"正文[：:]\s*(.+)", block, re.DOTALL)
            if m:
                email["body"] = m.group(1).strip()
        # Attachments
        m = re.search(r"附件[：:]\s*(.+)", block)
        if m:
            email["attachments"] = m.group(1).strip()
        else:
            email["attachments"] = ""
        if email:
            emails.append(email)
    return emails


def _parse_folder_list_result(result: str) -> list[dict]:
    """Parse folder list output from list_folders.

    Returns list of dicts with keys: name, alias, attrs
    """
    folders = []
    for m in re.finditer(r"\d+\.\s+(.+?)(?:（(.+?)）)?(?:\s*\[(.+?)\])?$", result, re.MULTILINE):
        name = m.group(1).strip()
        alias = m.group(2) or ""
        attrs = m.group(3) or ""
        folders.append({"name": name, "alias": alias, "attrs": attrs})
    return folders


def _parse_send_preview_result(result: str) -> dict | None:
    """Parse send_email preview output."""
    if "邮件预览" not in result and "尚未发送" not in result:
        return None
    info = {}
    m = re.search(r"收件人[：:]\s*(.+)", result)
    if m:
        info["to"] = m.group(1).strip()
    m = re.search(r"发件人[：:]\s*(.+)", result)
    if m:
        info["from"] = m.group(1).strip()
    m = re.search(r"抄送[：:]\s*(.+)", result)
    if m:
        info["cc"] = m.group(1).strip()
    m = re.search(r"主题[：:]\s*(.+)", result)
    if m:
        info["subject"] = m.group(1).strip()
    # Extract body — between the second separator line and attachments/sentinel
    parts = re.split(r"━━+", result)
    if len(parts) >= 3:
        info["body"] = parts[2].strip()
    else:
        info["body"] = ""
    # Attachments
    m = re.search(r"附件（\d+个[^）]*）[：:]?\s*\n((?:\s+.*\n?)*)", result)
    if m:
        info["attachments"] = m.group(1).strip()
    else:
        info["attachments"] = ""
    return info if info else None


def _parse_reply_preview_result(result: str) -> dict | None:
    """Parse reply_email preview output."""
    if "回复邮件预览" not in result and "尚未发送" not in result:
        return None
    info = {}
    m = re.search(r"回复给[：:]\s*(.+)", result)
    if m:
        info["reply_to"] = m.group(1).strip()
    m = re.search(r"原始主题[：:]\s*(.+)", result)
    if m:
        info["original_subject"] = m.group(1).strip()
    m = re.search(r"回复主题[：:]\s*(.+)", result)
    if m:
        info["reply_subject"] = m.group(1).strip()
    # Extract reply body
    parts = re.split(r"━━+", result)
    if len(parts) >= 3:
        info["body"] = parts[2].strip()
    else:
        info["body"] = ""
    m = re.search(r"附件（\d+个[^）]*）[：:]?\s*\n((?:\s+.*\n?)*)", result)
    if m:
        info["attachments"] = m.group(1).strip()
    else:
        info["attachments"] = ""
    return info if info else None


def _parse_download_preview_result(result: str) -> dict | None:
    """Parse download_attachment preview output."""
    if "附件下载预览" not in result:
        return None
    info = {}
    m = re.search(r"邮件主题[：:]\s*(.+)", result)
    if m:
        info["subject"] = m.group(1).strip()
    # Parse each attachment block
    attachments = []
    att_blocks = re.split(r"📎\s*", result)
    for block in att_blocks[1:]:  # skip first (before 📎)
        att = {}
        m = re.match(r"(.+)\n", block)
        if m:
            att["filename"] = m.group(1).strip()
        m = re.search(r"大小[：:]\s*(.+)", block)
        if m:
            att["size"] = m.group(1).strip()
        m = re.search(r"类型[：:]\s*(.+)", block)
        if m:
            att["content_type"] = m.group(1).strip()
        m = re.search(r"保存至[：:]\s*(.+)", block)
        if m:
            att["save_path"] = m.group(1).strip()
        # Risk findings
        risks = []
        for rm in re.finditer(r"[🔴🟡🔵✅⛔]\s*(.+)", block):
            risks.append(rm.group(1).strip())
        att["risks"] = risks
        # Determine risk level
        if any("危险" in r or "高危" in r or "不匹配" in r for r in risks):
            att["risk_level"] = "high"
        elif any("宏" in r or "压缩" in r for r in risks):
            att["risk_level"] = "medium"
        else:
            att["risk_level"] = "safe"
        if att:
            attachments.append(att)
    info["attachments"] = attachments
    return info if info else None


def _parse_email_detail_result(result: str) -> dict | None:
    """Parse a single email detail (from read_inbox/search_email with 1 result)."""
    emails = _parse_email_list_result(result)
    if len(emails) == 1:
        return emails[0]
    return None


# ---------------------------------------------------------------------------
#  Rendering functions — produce rich renderables
# ---------------------------------------------------------------------------

def _extract_summary_line(result: str) -> str | None:
    """Extract the summary header line (e.g. '共找到 42 封邮件，显示最新 10 封')."""
    m = re.search(r"(共找到\s*\d+\s*封邮件.+)", result)
    if m:
        return m.group(1).strip()
    m = re.search(r"(搜索「.+?」共找到\s*\d+\s*封邮件.+)", result)
    if m:
        return m.group(1).strip()
    return None


def _extract_summary_stats(summary: str | None) -> tuple[str, str]:
    """Extract total count and shown count from summary line.

    Returns (total, shown) e.g. ('2415', '10').
    """
    if not summary:
        return ("", "")
    m_total = re.search(r"共找到\s*(\d+)", summary)
    m_shown = re.search(r"(?:显示最新|显示前)\s*(\d+)", summary)
    total = m_total.group(1) if m_total else ""
    shown = m_shown.group(1) if m_shown else ""
    return (total, shown)


def _format_date_short(date_str: str) -> str:
    """Format email date to short form: 'MM-dd HH:mm'.

    Handles common IMAP date formats like:
    - 'Sun, 24 May 2025 16:05:23 +0800'
    - '2025-05-24 16:05:23'
    - Falls back to truncated original string.
    """
    if not date_str:
        return ""

    # Try RFC 2822 format: "Sun, 24 May 2025 16:05:23 +0800"
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%d %b %Y %H:%M:%S %z"):
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            return dt.strftime("%m-%d %H:%M")
        except (ValueError, TypeError):
            continue

    # Try ISO-like format: "2025-05-24 16:05:23"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            return dt.strftime("%m-%d %H:%M")
        except (ValueError, TypeError):
            continue

    # Fallback: truncate to first 12 chars
    return date_str[:12]


def render_email_list(console: Console, emails: list[dict], summary: str | None = None):
    """Render email list as a compact dimmed table (reference data layer).

    The table uses dimmed styling to indicate it's background data,
    while the LLM's summary (rendered as Markdown) is the foreground highlight.
    """
    total, shown = _extract_summary_stats(summary)

    # Build table title with stats
    if total and shown:
        title = f"📧 共 {total} 封 · 最新 {shown} 封"
    elif total:
        title = f"📧 共 {total} 封"
    else:
        title = "📧 邮件列表"

    table = Table(
        box=box.SIMPLE,
        show_header=True,
        header_style="bold dim",
        title=title,
        title_style="dim",
        border_style="dim",
        pad_edge=False,
        padding=(0, 1),
    )
    table.add_column("#", style="dim", width=3, justify="right")
    table.add_column("主题", style="dim cyan", min_width=15, max_width=45, no_wrap=True)
    table.add_column("发件人", style="dim green", min_width=8, max_width=20, no_wrap=True)
    table.add_column("日期", style="dim", width=12, no_wrap=True)
    table.add_column("📎", width=2, justify="center")

    for i, email in enumerate(emails, 1):
        subject = email.get("subject", "")
        from_name = email.get("from_name", "")
        date = _format_date_short(email.get("date", ""))
        has_attach = "📎" if email.get("attachments") else ""
        table.add_row(str(i), subject, from_name, date, has_attach)

    console.print(table)


def render_email_detail(console: Console, email: dict):
    """Render a single email detail as a rich panel."""
    subject = email.get("subject", "(无主题)")
    from_name = email.get("from_name", "")
    from_addr = email.get("from_addr", "")
    date = email.get("date", "")
    body = email.get("body", "")
    attachments = email.get("attachments", "")

    # Build content
    lines = []
    if from_name or from_addr:
        lines.append(f"[green]发件人：[/green]{from_name} [dim]<{from_addr}>[/dim]")
    if date:
        lines.append(f"[dim]日期：{date}[/dim]")
    if attachments:
        lines.append(f"[yellow]附件：{attachments}[/yellow]")
    lines.append("")  # blank line before body
    lines.append(body)

    content = "\n".join(lines)
    panel = Panel(
        content,
        title=f"📧 {subject}",
        border_style="blue",
        padding=(1, 2),
    )
    console.print(panel)


def render_folder_list(console: Console, folders: list[dict]):
    """Render folder list as a rich table."""
    table = Table(
        box=box.ROUNDED,
        show_header=True,
        header_style="bold cyan",
        pad_edge=False,
    )
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("文件夹", style="cyan", min_width=15)
    table.add_column("中文名", style="green", min_width=8)
    table.add_column("属性", style="dim", min_width=8)

    for i, folder in enumerate(folders, 1):
        name = folder.get("name", "")
        alias = folder.get("alias", "")
        attrs = folder.get("attrs", "")
        table.add_row(str(i), name, alias, attrs)

    console.print(table)


def render_send_preview(console: Console, info: dict):
    """Render send email preview as a rich panel."""
    lines = []
    if info.get("to"):
        lines.append(f"[green]收件人：[/green]{info['to']}")
    if info.get("from"):
        lines.append(f"[dim]发件人：{info['from']}[/dim]")
    if info.get("cc"):
        lines.append(f"[dim]抄送：{info['cc']}[/dim]")
    if info.get("subject"):
        lines.append(f"[cyan]主题：[/cyan]{info['subject']}")
    lines.append("")
    if info.get("body"):
        lines.append(info["body"])
    if info.get("attachments"):
        lines.append(f"\n[yellow]📎 附件：{info['attachments']}[/yellow]")

    content = "\n".join(lines)
    panel = Panel(
        content,
        title="⚠️ 发送邮件预览",
        border_style="yellow",
        padding=(1, 2),
    )
    console.print(panel)


def render_reply_preview(console: Console, info: dict):
    """Render reply email preview as a rich panel."""
    lines = []
    if info.get("reply_to"):
        lines.append(f"[green]回复给：[/green]{info['reply_to']}")
    if info.get("original_subject"):
        lines.append(f"[dim]原始主题：{info['original_subject']}[/dim]")
    if info.get("reply_subject"):
        lines.append(f"[cyan]回复主题：[/cyan]{info['reply_subject']}")
    lines.append("")
    if info.get("body"):
        lines.append(info["body"])
    if info.get("attachments"):
        lines.append(f"\n[yellow]📎 附件：{info['attachments']}[/yellow]")

    content = "\n".join(lines)
    panel = Panel(
        content,
        title="⚠️ 回复邮件预览",
        border_style="yellow",
        padding=(1, 2),
    )
    console.print(panel)


def _risk_style(level: str) -> str:
    """Return rich style string for a risk level."""
    if level == "high":
        return "red bold"
    elif level == "medium":
        return "yellow"
    else:
        return "green"


def render_download_preview(console: Console, info: dict):
    """Render download attachment preview as rich panels."""
    subject = info.get("subject", "")
    if subject:
        console.print(f"[dim]邮件主题：{subject}[/dim]")

    for att in info.get("attachments", []):
        filename = att.get("filename", "")
        size = att.get("size", "")
        content_type = att.get("content_type", "")
        save_path = att.get("save_path", "")
        risks = att.get("risks", [])
        risk_level = att.get("risk_level", "safe")

        lines = []
        if size:
            lines.append(f"大小：{size}")
        if content_type:
            lines.append(f"类型：{content_type}")
        if save_path:
            lines.append(f"保存至：{save_path}")
        if risks:
            lines.append("")
            lines.append("[bold]安全分析：[/bold]")
            for risk in risks:
                style = _risk_style(risk_level)
                lines.append(f"  [{style}]• {risk}[/{style}]")

        content = "\n".join(lines)
        border_style = _risk_style(risk_level)
        panel = Panel(
            content,
            title=f"📎 {filename}",
            border_style=border_style,
            padding=(1, 2),
        )
        console.print(panel)


# ---------------------------------------------------------------------------
#  Dispatch function — entry point called from CLI callback
# ---------------------------------------------------------------------------

def _parse_todo_list_result(result: str) -> list[dict] | None:
    """Parse todo list output from todo tool.

    Returns list of dicts with keys: id, title, priority, status, due_date, ...
    """
    if "待办任务列表" not in result and "没有" not in result:
        return None
    items = []
    # Parse each todo item block — pattern: priority_icon [priority] title...
    for m in re.finditer(
        r"[🔴🟡🔵⚪]\s+\[(\w+)\]\s+(.+?)(?:\s+[❌✅].*?)?\n\s+ID[：:]\s*(\S+)"
        r"(?:\s+截止[：:]\s*(.+?)(?:\s+⏰\s*剩余\s*(.+?))?)?(?:\n\s+来源[：:]\s*(.+?))?"
        r"(?:\n\s+标签[：:]\s*(.+?))?(?:\n\s+描述[：:]\s*(.+?))?",
        result, re.MULTILINE,
    ):
        item = {
            "priority": m.group(1),
            "title": m.group(2).strip(),
            "id": m.group(3),
            "due_date": (m.group(4) or "").strip(),
            "remaining": (m.group(5) or "").strip(),
            "source": (m.group(6) or "").strip(),
            "tags": (m.group(7) or "").strip(),
            "description": (m.group(8) or "").strip(),
        }
        # Detect expired
        if "❌" in result[result.find(m.group(2)):result.find(m.group(2))+100]:
            exp_m = re.search(r"❌\s*(已过期\s*\S*)", result[result.find(m.group(2)):result.find(m.group(2))+100])
            item["expired"] = exp_m.group(1) if exp_m else "已过期"
        else:
            item["expired"] = ""
        items.append(item)
    return items if items else None


def render_todo_list(console: Console, items: list[dict]):
    """Render todo list as a rich table (from parsed plain-text dicts)."""
    table = Table(
        box=box.ROUNDED,
        show_header=True,
        header_style="bold cyan",
        pad_edge=False,
        title="📋 待办任务",
        title_style="bold",
    )
    table.add_column("优先级", width=6, justify="center")
    table.add_column("任务", style="cyan", min_width=15, max_width=40, no_wrap=True)
    table.add_column("截止时间", style="dim", min_width=10, max_width=20)
    table.add_column("状态", min_width=8, max_width=16)
    table.add_column("来源", style="dim", min_width=8, max_width=25, no_wrap=True)

    for item in items:
        priority = item.get("priority", "medium")
        priority_icon = {"high": "🔴", "medium": "🟡", "low": "🔵"}.get(priority, "⚪")
        title = item.get("title", "")
        due_date = item.get("due_date", "")
        expired = item.get("expired", "")
        remaining = item.get("remaining", "")
        source = item.get("source", "")

        # Format due date for display
        due_display = ""
        if due_date:
            try:
                dt = datetime.fromisoformat(due_date)
                due_display = dt.strftime("%m-%d %H:%M")
            except (ValueError, TypeError):
                due_display = due_date[:12]

        # Status display
        if expired:
            status_display = f"[red]{expired}[/red]"
        elif remaining:
            status_display = f"[green]⏰ {remaining}[/green]"
        else:
            status_display = "[dim]待办[/dim]"

        table.add_row(priority_icon, title, due_display, status_display, source)

    console.print(table)


def render_todo_list_from_items(console: Console, items: list):
    """直接从 TodoItem 对象渲染待办列表，实时计算剩余时间。

    与 render_todo_list 不同，本函数接收 TodoItem 对象而非解析后的 dict，
    因此：
    - 截止日期不会被正则截断
    - remaining_duration() 实时计算，每次渲染都是最新值
    """
    from corecoder.todo.store import TodoItem

    table = Table(
        box=box.ROUNDED,
        show_header=True,
        header_style="bold cyan",
        pad_edge=False,
        title="📋 待办任务",
        title_style="bold",
    )
    table.add_column("优先级", width=6, justify="center")
    table.add_column("任务", style="cyan", min_width=15, max_width=40, no_wrap=True)
    table.add_column("截止时间", style="dim", min_width=10, max_width=20)
    table.add_column("状态", min_width=8, max_width=16)
    table.add_column("来源", style="dim", min_width=8, max_width=25, no_wrap=True)

    for item in items:
        if not isinstance(item, TodoItem):
            continue

        # 优先级图标
        priority_icon = {"high": "🔴", "medium": "🟡", "low": "🔵"}.get(item.priority, "⚪")

        # 截止时间格式化（直接访问字段，不会被截断）
        due_display = ""
        if item.due_date:
            try:
                dt = datetime.fromisoformat(item.due_date)
                due_display = dt.strftime("%m-%d %H:%M")
            except (ValueError, TypeError):
                due_display = item.due_date[:16]

        # 状态：实时计算剩余时间 / 已过期
        if item.is_expired():
            status_display = f"[red]❌ {item.expired_duration()}[/red]"
        elif item.due_date:
            remaining = item.remaining_duration()
            if remaining:
                # 如果有 email_date，额外显示邮件原始剩余时间
                original_hint = ""
                if item.email_date:
                    try:
                        email_dt = datetime.fromisoformat(item.email_date)
                        due_dt = datetime.fromisoformat(item.due_date)
                        orig_delta = due_dt - email_dt
                        orig_days = orig_delta.days
                        orig_hours = orig_delta.seconds // 3600
                        parts = []
                        if orig_days > 0:
                            parts.append(f"{orig_days}天")
                        if orig_hours > 0:
                            parts.append(f"{orig_hours}小时")
                        if parts:
                            original_hint = f"（邮件称{''.join(parts)}）"
                    except (ValueError, TypeError):
                        pass
                status_display = f"[green]⏰ 剩余 {remaining}{original_hint}[/green]"
            else:
                status_display = "[dim]待办[/dim]"
        else:
            status_display = "[dim]待办[/dim]"

        # 来源
        source = item.source_subject or item.source_email or ""

        table.add_row(priority_icon, item.title, due_display, status_display, source)

    console.print(table)


def display_tool_result(console: Console, tool_name: str, kwargs: dict, result: str) -> bool:
    """Dispatch tool result to the appropriate renderer.

    This is the main entry point called by the on_tool_complete callback.
    It detects the tool type, parses the result, and renders it.

    Returns:
        True if the result was successfully parsed and rendered, False otherwise.
    """
    try:
        if tool_name == "todo":
            # 优先使用结构化缓存渲染（避免正则截断 + 实时剩余时间）
            from corecoder.tools.todo import TodoTool
            cached = TodoTool._cached_list_items
            if cached:
                render_todo_list_from_items(console, cached)
                return True
            # 回退：正则解析纯文本
            items = _parse_todo_list_result(result)
            if items:
                render_todo_list(console, items)
                return True
            # For non-list results (add/complete/cancel/scan), just return False
            # and let the plain text be shown via Markdown
            return False

        if tool_name in ("read_inbox", "search_email"):
            emails = _parse_email_list_result(result)
            if not emails:
                return False
            if len(emails) == 1:
                render_email_detail(console, emails[0])
            else:
                summary = _extract_summary_line(result)
                render_email_list(console, emails, summary)
            return True

        elif tool_name == "list_folders":
            folders = _parse_folder_list_result(result)
            if folders:
                render_folder_list(console, folders)
                return True

        elif tool_name == "send_email":
            info = _parse_send_preview_result(result)
            if info:
                render_send_preview(console, info)
                return True

        elif tool_name == "reply_email":
            info = _parse_reply_preview_result(result)
            if info:
                render_reply_preview(console, info)
                return True

        elif tool_name == "download_attachment":
            info = _parse_download_preview_result(result)
            if info:
                render_download_preview(console, info)
                return True

    except Exception:
        # Silently fail — rendering is a best-effort visual enhancement
        pass

    return False
