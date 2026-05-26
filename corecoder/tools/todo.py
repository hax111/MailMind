"""Todo tool — manage todo tasks extracted from emails."""

import json
from datetime import datetime
from typing import Optional

from .base import Tool
from ..todo.store import TodoItem, TodoStore, ScannedUIDs, generate_todo_id


# --- Pipeline prompt for task extraction + dedup ---

TASK_DEDUP_PROMPT = """你是 MailMind 的邮件待办任务提取与去重助手。

# 输入
你会收到两部分信息：
1. new_emails：新邮件列表（含正文和发送日期）
2. existing_tasks：当前未过期的待办任务列表

# 任务
1. 从 new_emails 中提取时间敏感的待办任务
2. 将提取结果与 existing_tasks 进行语义去重

# 截止时间推算规则（重要！）
推算 due_date 时，**必须以邮件的 date 字段（发送日期）为基准**，而不是当前日期。
例如：邮件发送日期是 5月20日，邮件中说"3天后截止"，则 due_date 应为 5月23日，而非从今天推算。
- 如果邮件中有明确的绝对日期/时间，直接使用该日期
- 如果邮件中是相对时间（如"3天后"、"本周五"），从邮件的 date 字段推算
- 每封邮件的 date 可能不同，请分别根据各自的 date 推算

# 提取范围
从邮件正文中识别以下类型的待办：
- 在线笔试/考试（含截止时间）
- 面试邀请（含具体时间）
- 会议/活动（含时间地点）
- 缴费/还款截止（含截止日期）
- 报名/申请截止（含截止日期）
- 作业/报告提交（含截止时间）
- 其他任何带有明确截止时间的待办事项

# 去重判断规则
判断两个任务是否为"同一件事"：
- 核心事件相同（同一考试、同一会议、同一缴费）
- 时间相近或可以合并（新信息更精确则更新）
- 不同阶段的提醒邮件描述的是同一任务 → 判定为重复

# 输出格式（严格 JSON）
{
  "actions": [
    {
      "type": "add",
      "item": {
        "title": "任务标题",
        "description": "任务描述",
        "due_date": "2026-05-28T18:00:00",
        "email_date": "2026-05-20T10:00:00",
        "priority": "high",
        "tags": ["求职", "笔试"],
        "source_email": "INBOX:12345",
        "source_subject": "笔试通知",
        "source_from": "hr@xx.com"
      }
    },
    {
      "type": "update",
      "existing_id": "todo_1716624000_a3f2",
      "reason": "同一笔试的提醒邮件，截止时间更精确",
      "updates": {
        "due_date": "2026-05-28T18:00:00",
        "description": "更新后的描述",
        "source_email": "INBOX:12346",
        "source_subject": "笔试提醒"
      }
    }
  ]
}

# 重复任务处理方式：更新模式
当判定为重复时，将新信息合并到已有任务中：
- due_date：取更精确/更新的值
- description：取信息更完整的版本，或合并两者
- priority：取更高的优先级
- tags：取并集
- source_email/source_subject/source_from：更新为最新来源

# 提取原则
- 宁可漏掉也不误判
- 必须有明确截止时间才能提取
- 不确定是否重复时，当作新任务处理（宁可重复也不漏掉）

# 优先级判断
- high: 考试、面试、紧急缴费、当日截止的任务
- medium: 报名申请、本周内截止的任务
- low: 距截止日期较远（超过7天）的任务

# 标签分类
自动为每个任务添加标签：求职/考试/财务/会议/学业/其他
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
    _cached_list_items: list = []  # 缓存最近一次 list 的结果，供结构化渲染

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
        """Pipeline 模式扫描邮件并提取任务（替代 Sub-Agent）。"""
        if self._parent_agent is None:
            return "错误：todo 工具未初始化（没有父 agent）"

        try:
            return self._pipeline_scan()
        except Exception as e:
            return f"邮件扫描出错：{type(e).__name__}: {e}"

    def _pipeline_scan(self) -> str:
        """Pipeline 模式：代码控流 + LLM 仅做语义理解（提取+去重）。"""
        store = self.get_store()
        scanned_uids = self.get_scanned_uids()
        is_first_scan = scanned_uids.count == 0
        limit = 50 if is_first_scan else 20

        # Step 1: 读取邮件列表
        from .read_inbox import ReadInboxTool
        inbox_tool = ReadInboxTool()
        raw_result = inbox_tool.execute(folder="INBOX", limit=limit)
        email_list = self._parse_inbox_result(raw_result)

        # Step 2: 过滤已扫描 UID（第一层去重）
        new_emails = [e for e in email_list if not scanned_uids.is_scanned(e["uid"])]
        if not new_emails:
            return "没有新邮件需要扫描。"

        # Step 3: 读取新邮件正文
        new_emails_with_body = []
        for email_info in new_emails:
            email_data = self._read_email_body(email_info["uid"])
            if email_data and email_data.get("body"):
                new_emails_with_body.append({
                    **email_info,
                    "body": email_data["body"],
                    "date": email_data.get("date") or email_info.get("date", ""),
                })

        if not new_emails_with_body:
            return "没有可读取的新邮件正文。"

        # Step 4: 批量 LLM 调用（提取 + 第二层语义去重）
        existing_tasks = store.list_todos(status="pending")
        unexpired_tasks = [t for t in existing_tasks if not t.is_expired()]
        llm_result = self._call_llm_dedup(new_emails_with_body, unexpired_tasks)

        # 第三层兜底：代码包含匹配
        actions = self._apply_containment_dedup(llm_result, unexpired_tasks)

        # Step 5: 写入存储
        added, updated = 0, 0
        for action in actions:
            if action["type"] == "add":
                item_data = action["item"]
                item = TodoItem(
                    id=generate_todo_id(),
                    title=item_data.get("title", ""),
                    description=item_data.get("description", ""),
                    priority=item_data.get("priority", "medium"),
                    due_date=item_data.get("due_date") or None,
                    email_date=self._parse_email_date_to_iso(item_data.get("email_date", "")),
                    tags=item_data.get("tags", []),
                    source_email=item_data.get("source_email") or None,
                    source_subject=item_data.get("source_subject") or None,
                    source_from=item_data.get("source_from") or None,
                )
                store.add(item)
                added += 1
            elif action["type"] == "update":
                updates = action.get("updates", {})
                # 对 email_date 做 ISO 格式化
                if "email_date" in updates and updates["email_date"]:
                    updates["email_date"] = self._parse_email_date_to_iso(updates["email_date"])
                store.update(action["existing_id"], **updates)
                updated += 1

        # 标记已扫描
        scanned_uids.mark_scanned_batch([e["uid"] for e in new_emails])

        return f"扫描完成：新增 {added} 项任务，更新 {updated} 项任务。"

    def _call_llm_dedup(self, new_emails: list[dict], existing_tasks: list[TodoItem]) -> dict:
        """批量 LLM 调用：提取任务并语义去重。"""
        emails_data = [
            {
                "uid": e["uid"],
                "subject": e.get("subject", ""),
                "from": e.get("from", ""),
                "date": e.get("date", ""),   # 邮件发送日期，推算截止时间的基准
                "body": e.get("body", ""),
            }
            for e in new_emails
        ]
        tasks_data = [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "due_date": t.due_date,
                "priority": t.priority,
                "tags": t.tags,
            }
            for t in existing_tasks
        ]

        user_message = f"""# 新邮件

{json.dumps(emails_data, ensure_ascii=False, indent=2)}

# 现有待办任务

{json.dumps(tasks_data, ensure_ascii=False, indent=2)}"""

        # 调用 LLM（无 tools，纯文本生成）
        messages = [
            {"role": "system", "content": TASK_DEDUP_PROMPT},
            {"role": "user", "content": user_message},
        ]
        response = self._parent_agent.llm.chat(messages=messages)
        return self._parse_json_response(response.content)

    def _apply_containment_dedup(self, llm_result: dict, existing_tasks: list[TodoItem]) -> list:
        """第三层兜底：代码包含匹配，防止 LLM 遗漏的语义重复。"""
        actions = llm_result.get("actions", [])
        final_actions = []
        existing_titles = {t.id: t.title for t in existing_tasks}

        for action in actions:
            if action["type"] == "add":
                new_title = action["item"].get("title", "")
                matched_id = None
                for tid, existing_title in existing_titles.items():
                    if (len(new_title) >= 6 and new_title in existing_title) or \
                       (len(existing_title) >= 6 and existing_title in new_title):
                        matched_id = tid
                        break

                if matched_id:
                    # LLM 遗漏的重复 → 转为更新模式
                    final_actions.append({
                        "type": "update",
                        "existing_id": matched_id,
                        "updates": action["item"],
                    })
                else:
                    final_actions.append(action)
            else:
                final_actions.append(action)

        return final_actions

    def _parse_inbox_result(self, result: str) -> list[dict]:
        """解析 read_inbox 返回的纯文本为结构化邮件列表。"""
        import re
        emails = []
        blocks = re.split(r"---\s*邮件\s*---", result)
        for block in blocks:
            if not block.strip():
                continue
            email_info = {}
            m = re.search(r"主题[：:]\s*(.+)", block)
            if m:
                email_info["subject"] = m.group(1).strip()
            m = re.search(r"发件人[：:]\s*(.+)", block)
            if m:
                email_info["from"] = m.group(1).strip()
            m = re.search(r"日期[：:]\s*(.+)", block)
            if m:
                email_info["date"] = m.group(1).strip()
            m = re.search(r"UID[：:]\s*(.+)", block)
            if m:
                email_info["uid"] = m.group(1).strip()
            if email_info:
                emails.append(email_info)
        return emails

    def _read_email_body(self, uid: str) -> dict:
        """根据 UID 读取邮件正文和发送日期。

        Returns:
            dict with keys 'body' and 'date', or empty dict on failure.
        """
        from corecoder.config import Config
        from .email_connection import parse_email_message
        from .email_connection_pool import ConnectionManager

        config = Config.from_env()
        if not config.email_account or not config.email_auth_code:
            return {}

        try:
            mgr = ConnectionManager.get_instance()
            imap = mgr.get_imap(config)
            conn = imap.select("INBOX", readonly=True)
            status, msg_data = conn.uid("fetch", uid.encode(), "(RFC822)")
            if status != "OK":
                return {}
            import email as email_lib
            msg = email_lib.message_from_bytes(msg_data[0][1])
            parsed = parse_email_message(msg)
            return {
                "body": parsed.get("body", ""),
                "date": parsed.get("date", ""),
            }
        except Exception:
            return {}

    def _parse_json_response(self, response: str) -> dict:
        """从 LLM 响应中提取 JSON（兼容 markdown 代码块包裹）。"""
        import re
        # 尝试提取 ```json ... ``` 块
        m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", response, re.DOTALL)
        if m:
            json_str = m.group(1).strip()
        else:
            json_str = response.strip()

        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            return {"actions": []}

    @staticmethod
    def _parse_email_date_to_iso(date_str: str) -> Optional[str]:
        """将邮件日期字符串转换为 ISO 格式。

        支持的格式：
        - RFC 2822: "Sun, 24 May 2025 16:05:23 +0800"
        - ISO: "2026-05-20T10:00:00"
        - 简单: "2026-05-20 10:00:00"

        Returns:
            ISO 格式字符串，或 None（解析失败时）。
        """
        if not date_str:
            return None
        date_str = date_str.strip()
        # 尝试 RFC 2822 格式
        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%d %b %Y %H:%M:%S %z"):
            try:
                dt = datetime.strptime(date_str, fmt)
                return dt.isoformat()
            except (ValueError, TypeError):
                continue
        # 尝试 ISO / 简单格式
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(date_str, fmt)
                return dt.isoformat()
            except (ValueError, TypeError):
                continue
        return None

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

        # 缓存 TodoItem 对象，供 email_display 结构化渲染
        TodoTool._cached_list_items = items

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
