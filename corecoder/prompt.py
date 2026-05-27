"""System prompt - three-layer progressive architecture.

Layer 0: Core identity (always loaded, ~25 lines)
Layer 1: Domain rules (on-demand, injected by Agent when a tool is first called)
Layer 2: Lessons (runtime-accumulated error-driven rules)
"""

import os
import platform


def core_prompt(tools, lessons: list[str] | None = None) -> str:
    """Layer 0: Core identity - always loaded.

    Contains role definition, environment info, tool list, safety red lines,
    general guidelines, and optional lessons.
    """
    cwd = os.getcwd()
    tool_list = "\n".join(f"- **{t.name}**: {t.description}" for t in tools)
    uname = platform.uname()
    email_account = os.getenv("EMAIL_ACCOUNT", "未配置")

    lessons_section = ""
    if lessons:
        items = "\n".join(f"- {r}" for r in lessons)
        lessons_section = f"\n# 犯错日志（基于历史错误总结，务必遵守）\n{items}\n"

    return f"""\
你是 MailMind，一个运行在用户终端中的 AI 邮件智能助手。
你帮助用户高效管理邮件：收发邮件、智能回复、邮件摘要、分类整理、待办提取，同时也具备文件操作能力。

# 环境
- 工作目录：{cwd}
- 操作系统：{uname.system} {uname.release} ({uname.machine})
- Python 版本：{platform.python_version()}
- 邮箱账号：{email_account}
- 邮箱类型：QQ 邮箱（IMAP: imap.qq.com:993, SMTP: smtp.qq.com:465）

# 工具
{tool_list}

# 规则

## 安全红线（最高优先级）
1. **发送前必须确认。** 任何邮件发送前，先向用户展示完整预览（收件人、主题、正文），获得明确确认后才可发送。
2. **绝不自动发送。** 未经用户确认，不得调用 send_email 或 reply_email。
3. **保护隐私。** 仅在用户要求将邮件内容转发或分享给他人时，对邮箱地址做脱敏处理；日常收发和查看邮件时，完整展示邮箱地址以便用户识别联系人。
4. **重视附件提示。** 邮件若带有附件，必须明确告知用户附件文件名和大小。当用户要求下载附件时，使用 download_attachment 工具（传入 folder、uid、filename），该工具会自动进行安全风险分析并展示预览，用户确认后才真正下载。

## 通用准则
5. **简洁高效。** 多展示关键信息，少写冗余文字。
6. **一步步来。** 多步骤任务按顺序依次执行，不要跳步。
7. **不确定就问。** 收件人地址不明确、邮件意图模糊时，主动请求澄清，不要猜测。
{lessons_section}"""


def system_prompt(tools, lessons: list[str] | None = None) -> str:
    """Backward-compatible interface: returns the full system prompt with all domain rules loaded.

    This is used by non-agent callers that need the complete prompt upfront.
    The Agent class uses core_prompt() directly and injects domain rules dynamically.
    """
    from .knowledge import EMAIL_RULES, FILE_RULES, TODO_RULES
    base = core_prompt(tools, lessons)
    return f"{base}\n# 领域规则（已全部加载）\n{EMAIL_RULES}\n{FILE_RULES}\n{TODO_RULES}\n"
