"""Todo tool — manage todo tasks extracted from emails."""

import json
from datetime import datetime
from typing import Optional

from .base import Tool
from ..todo.store import TodoItem, TodoStore, ScannedUIDs, generate_todo_id


# --- Sub-Agent prompt for task extraction ---

TASK_EXTRACT_PROMPT = """你是 MailMind 的邮件待办任务提取助手。你的任务是扫描用户的邮件正文，从中识别包含时间敏感的待办事项。

# 工作流程
1. 调用 read_inbox 读取邮件列表（先读取 INBOX，每次最多20封）
2. 对每封邮件，仔细阅读正文内容，识别其中是否包含时间敏感的待办任务
3. 对识别到的每个任务，调用 todo 工具（action=add）创建待办

# 提取范围
从邮件正文中识别以下类型的待办：
- 在线笔试/考试（含截止时间）
- 面试邀请（含具体时间）
- 会议/活动（含时间地点）
- 缴费/还款截止（含截止日期）
- 报名/申请截止（含截止日期）
- 作业/报告提交（含截止时间）
- 其他任何带有明确截止时间的待办事项

# 核心原则
**宁可漏掉也不误判** — 如果不确定是否是待办任务，或无法确定具体截止时间，则不提取。

# 优先级判断
- high: 考试、面试、紧急缴费、当日截止的任务
- medium: 报名申请、本周内截止的任务
- low: 距截止日期较远（超过7天）的任务

# 标签分类
自动为每个任务添加标签：求职/考试/财务/会议/学业/其他

# 提取要求
- 必须有明确的截止时间才能提取
- title 简洁明了，如"完成XX公司在线笔试"
- description 包含邮件中的关键信息（时间、地点、链接、要求等）
- due_date 使用 ISO 格式，如 "2026-05-28T18:00:00"
- 记录来源邮件信息（source_email, source_subject, source_from）

# 注意事项
- 只分析邮件正文，不分析附件内容
- 不要重复提取已有任务
- 扫描完成后，简要报告提取了多少个任务
"""


class TodoTool(Tool):
    name = "todo"
    description = (
        "管理待办任务列表。支持从邮件中自动提取带有截止日期的任务，"
        "也可以手动添加、查看、完成、取消任务。"
        "动作：scan（扫描邮件提取任务）、add（添加任务）、list（列出任务）、"
        "complete（完成任务）、cancel（取消任务）、update（更新任务）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["scan", "add", "list", "complete", "cancel", "update"],
                "description": "要执行的操作。",
            },
            "todo_id": {
                "type": "string",
                "description": "任务ID（complete/cancel/update 操作必需）。",
            },
            "title": {
                "type": "string",
                "description": "任务标题（add 操作必需）。",
            },
            "description": {
                "type": "string",
                "description": "任务描述（add 操作可选）。",
            },
            "due_date": {
                "type": "string",
                "description": "截止时间，ISO 格式如 '2026-05-28T18:00:00'（add 操作可选）。",
            },
            "priority": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "优先级（add 操作可选，默认 medium）。",
            },
            "tags": {
                "type": "string",
                "description": "标签，逗号分隔（add 操作可选）。",
            },
            "status": {
                "type": "string",
                "description": "按状态筛选任务（list 操作可选）：pending/completed/expired/all。",
            },
            "source_email": {
                "type": "string",
                "description": "来源邮件标识，如 'INBOX:12345'（add 操作可选）。",
            },
            "source_subject": {
                "type": "string",
                "description": "来源邮件主题（add 操作可选）。",
            },
            "source_from": {
                "type": "string",
                "description": "来源邮件发件人（add 操作可选）。",
            },
        },
        "required": ["action"],
    }

    # Shared store instance — set once at startup
    _store: Optional[TodoStore] = None
    _scanned_uids: Optional[ScannedUIDs] = None
    _parent_agent = None

    @classmethod
    def get_store(cls) -> TodoStore:
        if cls._store is None:
            cls._store = TodoStore()
        return cls._store

    @classmethod
    def get_scanned_uids(cls) -> ScannedUIDs:
        if cls._scanned_uids is None:
            cls._scanned_uids = ScannedUIDs()
        return cls._scanned_uids

    def execute(
        self,
        action: str,
        todo_id: str = "",
        title: str = "",
        description: str = "",
        due_date: str = "",
        priority: str = "medium",
        tags: str = "",
        status: str = "pending",
        source_email: str = "",
        source_subject: str = "",
        source_from: str = "",
    ) -> str:
        store = self.get_store()

        if action == "scan":
            return self._scan()
        elif action == "add":
            return self._add(
                store, title, description, due_date, priority, tags,
                source_email, source_subject, source_from,
            )
        elif action == "list":
            return self._list(store, status)
        elif action == "complete":
            return self._complete(store, todo_id)
        elif action == "cancel":
            return self._cancel(store, todo_id)
        elif action == "update":
            return self._update(store, todo_id, title, description, due_date, priority, tags)
        else:
            return f"错误：未知操作 '{action}'，支持的操作：scan/add/list/complete/cancel/update"

    def _scan(self) -> str:
        """Spawn a sub-agent to scan emails and extract tasks."""
        if self._parent_agent is None:
            return "错误：todo 工具未初始化（没有父 agent）"

        from ..agent import Agent
        from .read_inbox import ReadInboxTool
        from .search_email import SearchEmailTool

        # Create a sub-agent with isolated context
        # The sub-agent uses a simplified todo tool that only supports 'add' action
        sub_todo = _SubTodoAddTool()
        sub = Agent(
            llm=self._parent_agent.llm,
            tools=[ReadInboxTool(), SearchEmailTool(), sub_todo],
            max_context_tokens=self._parent_agent.context.max_tokens,
            max_rounds=20,
            system_prompt_override=TASK_EXTRACT_PROMPT,
        )

        scanned_uids = self.get_scanned_uids()
        is_first_scan = scanned_uids.count == 0
        limit = 50 if is_first_scan else 20

        prompt = f"请扫描用户的收件箱，提取其中的待办任务。{'这是首次扫描，请扫描最近50封邮件。' if is_first_scan else f'请扫描最近{limit}封邮件，只处理新的未扫描邮件。'}已扫描过的邮件UID数量：{scanned_uids.count}。"

        try:
            result = sub.chat(prompt)
            return f"邮件扫描完成。\n\n{result}"
        except Exception as e:
            return f"邮件扫描出错：{type(e).__name__}: {e}"

    def _add(
        self, store: TodoStore, title: str, description: str = "",
        due_date: str = "", priority: str = "medium", tags: str = "",
        source_email: str = "", source_subject: str = "", source_from: str = "",
    ) -> str:
        if not title:
            return "错误：添加任务需要提供 title"

        item = TodoItem(
            id=generate_todo_id(),
            title=title,
            description=description,
            priority=priority,
            due_date=due_date if due_date else None,
            tags=[t.strip() for t in tags.split(",") if t.strip()] if tags else [],
            source_email=source_email if source_email else None,
            source_subject=source_subject if source_subject else None,
            source_from=source_from if source_from else None,
        )
        store.add(item)

        # Mark source email as scanned
        if source_email:
            uid = source_email.split(":")[-1] if ":" in source_email else source_email
            self.get_scanned_uids().mark_scanned(uid)

        due_info = f"\n截止时间：{due_date}" if due_date else ""
        return f"已添加待办任务：{title}（优先级：{priority}，ID：{item.id}）{due_info}"

    def _list(self, store: TodoStore, status: str = "pending") -> str:
        if status == "all":
            items = store.list_todos()
        else:
            items = store.list_todos(status=status)

        if not items:
            status_label = {"pending": "待办", "completed": "已完成", "expired": "已过期", "all": ""}.get(status, status)
            return f"没有{status_label}任务。"

        lines = [f"待办任务列表（共 {len(items)} 项）：\n"]
        for item in items:
            priority_icon = {"high": "🔴", "medium": "🟡", "low": "🔵"}.get(item.priority, "⚪")
            status_icon = ""
            if item.status == "expired":
                status_icon = f" ❌ {item.expired_duration()}"
            elif item.status == "completed":
                status_icon = " ✅"

            due_info = ""
            if item.due_date:
                if item.status == "pending":
                    remaining = item.remaining_duration()
                    due_info = f"  截止：{item.due_date}  ⏰ 剩余 {remaining}" if remaining else f"  截止：{item.due_date}"
                else:
                    due_info = f"  截止：{item.due_date}"

            source_info = ""
            if item.source_subject:
                source_info = f"  来源：{item.source_from or ''} - 「{item.source_subject}」"

            tags_info = f"  标签：{', '.join(item.tags)}" if item.tags else ""

            lines.append(
                f"{priority_icon} [{item.priority}] {item.title}{status_icon}\n"
                f"  ID：{item.id}{due_info}{source_info}{tags_info}"
            )
            if item.description:
                lines.append(f"  描述：{item.description}")
            lines.append("")

        return "\n".join(lines)

    def _complete(self, store: TodoStore, todo_id: str) -> str:
        if not todo_id:
            return "错误：请提供 todo_id"
        item = store.update(todo_id, status="completed")
        if item:
            return f"已完成任务：{item.title}（ID：{todo_id}）"
        return f"错误：未找到任务 {todo_id}"

    def _cancel(self, store: TodoStore, todo_id: str) -> str:
        if not todo_id:
            return "错误：请提供 todo_id"
        deleted = store.delete(todo_id)
        if deleted:
            return f"已取消并删除任务（ID：{todo_id}）"
        return f"错误：未找到任务 {todo_id}"

    def _update(
        self, store: TodoStore, todo_id: str, title: str = "",
        description: str = "", due_date: str = "", priority: str = "",
        tags: str = "",
    ) -> str:
        if not todo_id:
            return "错误：请提供 todo_id"
        kwargs = {}
        if title:
            kwargs["title"] = title
        if description:
            kwargs["description"] = description
        if due_date:
            kwargs["due_date"] = due_date
        if priority:
            kwargs["priority"] = priority
        if tags:
            kwargs["tags"] = [t.strip() for t in tags.split(",") if t.strip()]

        if not kwargs:
            return "错误：没有提供需要更新的字段"

        item = store.update(todo_id, **kwargs)
        if item:
            return f"已更新任务：{item.title}（ID：{todo_id}）"
        return f"错误：未找到任务 {todo_id}"


class _SubTodoAddTool(Tool):
    """Simplified todo tool for sub-agent — only supports 'add' action.

    This prevents the sub-agent from doing list/complete/cancel/scan operations
    and keeps it focused on extracting tasks.
    """
    name = "todo"
    description = (
        "添加待办任务。从邮件中识别到带有截止日期的待办事项后，使用此工具创建任务。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add"],
                "description": "操作类型，子助手仅支持 add。",
            },
            "title": {
                "type": "string",
                "description": "任务标题，简洁明了，如「完成XX公司在线笔试」。",
            },
            "description": {
                "type": "string",
                "description": "任务描述，包含关键信息（时间、地点、链接、要求等）。",
            },
            "due_date": {
                "type": "string",
                "description": "截止时间，ISO 格式如 '2026-05-28T18:00:00'。",
            },
            "priority": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "优先级。",
            },
            "tags": {
                "type": "string",
                "description": "标签，逗号分隔，如「求职,笔试」。",
            },
            "source_email": {
                "type": "string",
                "description": "来源邮件标识，如 'INBOX:12345'。",
            },
            "source_subject": {
                "type": "string",
                "description": "来源邮件主题。",
            },
            "source_from": {
                "type": "string",
                "description": "来源邮件发件人。",
            },
        },
        "required": ["action", "title"],
    }

    def execute(
        self,
        action: str = "add",
        title: str = "",
        description: str = "",
        due_date: str = "",
        priority: str = "medium",
        tags: str = "",
        source_email: str = "",
        source_subject: str = "",
        source_from: str = "",
    ) -> str:
        # Delegate to the main TodoTool's add logic
        store = TodoTool.get_store()
        tool = TodoTool()
        return tool._add(
            store, title, description, due_date, priority, tags,
            source_email, source_subject, source_from,
        )
