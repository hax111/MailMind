# Agent 层优化方案

> 本方案聚焦于 Agent 架构层面的优化，不涉及工具（Tool）层面的改动。
> 基于对 `agent.py`、`context.py`、`prompt.py`、`llm.py`、`session.py`、`tools/agent.py` 等核心模块的深度分析。

---

## 一、高影响优化

### 1. Agent 循环缺少"反思/规划"步骤（ReAct 模式不完整）

**现状**：`agent.py` 的循环是纯粹的 `LLM → tool_calls → 执行 → LLM → ...`，缺少显式的"思考"环节。

**问题**：当工具返回错误或意外结果时，Agent 没有结构化的"分析失败原因 → 调整策略"步骤，完全依赖 LLM 自行判断是否重试。对于邮件助手这种 I/O 操作多的场景，网络超时、IMAP 连接断开等错误很常见，LLM 可能会盲目重试或直接放弃。

**涉及代码**：`corecoder/agent.py` 第 47-91 行 `chat()` 方法

**优化方案**：在工具执行后、下一轮 LLM 调用前，插入"工具结果后处理"步骤，对错误进行分类并给出结构化提示：

```python
def _post_process_tool_result(self, tc, result: str) -> str:
    """工具执行结果后处理：错误分类 + 结构化提示"""
    if result.startswith("Error"):
        if "connection" in result.lower() or "timeout" in result.lower():
            return result + "\n[系统提示：这是网络/连接错误，建议重试当前操作]"
        if "authentication" in result.lower() or "login" in result.lower():
            return result + "\n[系统提示：这是认证错误，请检查邮箱配置]"
        if "not found" in result.lower():
            return result + "\n[系统提示：资源未找到，请检查参数是否正确]"
    return result
```

**预期收益**：Agent 对错误的处理更智能，减少盲目重试和无效操作。

**改动量**：约 30 行

---

### 2. Token 估算严重不准，导致压缩时机判断失误

**现状**：`context.py` 中 `_approx_tokens` 使用 `len(text) // 3` 估算 token 数。

**问题**：`len(text) // 3` 对中文内容严重高估。中文文本的 token 比约 1.5-2 字符/token（而非 3.5），这意味着：
- 中文邮件对话中，`estimate_tokens` 可能高估 50%-100%
- 压缩过早触发，浪费上下文空间
- `_snip_at`、`_summarize_at`、`_collapse_at` 三个阈值实际上在更低的真实 token 占比时就被触发了

**涉及代码**：`corecoder/context.py` 第 22-24 行

**优化方案**：根据内容语言特征动态调整：

```python
def _approx_tokens(text: str) -> int:
    """更准确的 token 估算。中英文混合内容约 2 字符/token，纯英文约 4 字符/token。"""
    if not text:
        return 0
    # 统计中文字符占比
    cn_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    cn_ratio = cn_chars / len(text) if text else 0
    # 中文约 1.5-2 字符/token，英文约 3.5-4 字符/token，加权平均
    chars_per_token = 1.5 + 2.5 * (1 - cn_ratio)
    return int(len(text) / chars_per_token)
```

**预期收益**：上下文空间利用率提升 30%-50%。

**改动量**：约 10 行

---

### 3. 系统提示词是静态的，缺少"当前状态"注入

**现状**：`prompt.py` 的 `system_prompt()` 只在 Agent 初始化时构建一次，之后就固定了。

**问题**：邮件助手的状态是动态变化的（当前正在处理哪封邮件、上次查询收件箱的时间、有哪些未完成的任务），但系统提示词无法反映这些动态状态。

**涉及代码**：`corecoder/prompt.py` 第 7-9 行

**优化方案**：将系统提示词分为"静态部分"和"动态部分"，每轮对话前刷新动态部分：

```python
class Agent:
    def __init__(self, ...):
        self._system_static = self._build_static_system()
        self._state = {"last_inbox_check": None, "pending_tasks": []}

    def _full_messages(self) -> list[dict]:
        dynamic = self._build_dynamic_system()
        system_content = self._system_static + "\n\n# 当前状态\n" + dynamic
        return [{"role": "system", "content": system_content}] + self.messages

    def _build_dynamic_system(self) -> str:
        parts = []
        if self._state["last_inbox_check"]:
            parts.append(f"- 上次查询收件箱时间：{self._state['last_inbox_check']}")
        if self._state["pending_tasks"]:
            parts.append(f"- 待处理任务：{'; '.join(self._state['pending_tasks'][:5])}")
        return "\n".join(parts) or "- 无特殊状态"
```

**预期收益**：LLM 对当前状态感知更准确，减少无关操作。

**改动量**：约 40 行

---

### 4. 子代理（AgentTool）缺少上下文传递和工具定制能力

**现状**：`tools/agent.py` 的 `AgentTool.execute()` 中，子代理从零开始，不知道父代理已经做了什么，且继承所有工具。

**问题**：
- 子代理从零开始，不知道父代理已经做了什么（无上下文传递）
- 子代理继承所有工具，即使它只需要用其中几个（浪费 token）
- 结果截断过于粗暴（4500 字符硬切），可能丢失关键信息

**涉及代码**：`corecoder/tools/agent.py` 第 14-58 行

**优化方案**：

1. 扩展 `AgentTool` 的参数定义，增加 `context` 和 `tools` 可选参数
2. 子代理创建时根据参数定制工具集
3. 将父代理上下文作为子代理的初始消息注入
4. 智能截断：优先保留结论部分

```python
class AgentTool(Tool):
    parameters = {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "子代理要完成的任务"},
            "context": {"type": "string", "description": "传递给子代理的上下文信息（可选）"},
            "tools": {
                "type": "array",
                "items": {"type": "string"},
                "description": "子代理可用的工具名称列表（可选，默认全部）"
            },
        },
        "required": ["task"],
    }

    def execute(self, task: str, context: str = "", tools: list[str] | None = None) -> str:
        parent = self._parent_agent

        # 定制工具集
        if tools:
            sub_tools = [t for t in parent.tools if t.name in tools]
        else:
            sub_tools = [t for t in parent.tools if t.name != "agent"]

        sub = Agent(llm=parent.llm, tools=sub_tools, max_rounds=20)

        # 注入上下文
        if context:
            sub.messages.append({
                "role": "user",
                "content": f"[父代理上下文]\n{context}\n\n[任务]\n{task}"
            })
            result = sub.chat("")
        else:
            result = sub.chat(task)

        # 智能截断：优先保留最后部分（结论）
        if len(result) > 5000:
            cut_point = max(result.rfind("\n\n", 3000, 4800), 3000)
            result = result[:cut_point] + "\n... (中间部分省略) ...\n" + result[-500:]

        return f"[Sub-agent completed]\n{result}"
```

**预期收益**：子代理效率和准确性显著提升。

**改动量**：约 30 行

---

## 二、中等影响优化

### 5. 缺少 Agent 级别的"记忆"机制

**现状**：每次会话都是全新的，没有跨会话的持久化记忆。

**问题**：对于邮件助手，以下信息应该跨会话保留：
- 常用联系人及其沟通偏好
- 用户的邮件处理习惯
- 之前的待办事项完成状态

**优化方案**：在 `~/.corecoder/` 下增加 `memory.json`，Agent 初始化时加载，对话中动态更新：

```python
# corecoder/memory.py
class AgentMemory:
    def __init__(self):
        self._path = Path.home() / ".corecoder" / "memory.json"
        self._data = self._load()

    def _load(self) -> dict:
        if self._path.exists():
            return json.loads(self._path.read_text())
        return {"contacts": {}, "preferences": {}, "pending_todos": []}

    def update_contact(self, email: str, info: dict):
        """更新联系人信息（如常用称呼、正式程度等）"""
        self._data["contacts"].setdefault(email, {}).update(info)
        self._save()

    def get_contact(self, email: str) -> dict:
        return self._data["contacts"].get(email, {})

    def add_todo(self, item: str):
        self._data["pending_todos"].append(item)
        self._save()

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2))
```

然后在系统提示词中注入记忆摘要。

**预期收益**：跨会话学习，体验提升。

**改动量**：约 80 行

---

### 6. 会话恢复时的上下文膨胀问题

**现状**：恢复会话时直接加载全部 messages，对于长会话会导致第一轮 LLM 调用就消耗大量 token，甚至超出上下文窗口。

**涉及代码**：`corecoder/session.py` 第 51-58 行 `load_session()`

**优化方案**：恢复会话时主动触发一次压缩：

```python
# 在 cli.py 的 resume 逻辑中
if args.resume:
    loaded = load_session(args.resume)
    if loaded:
        agent.messages, loaded_model = loaded
        # 主动压缩恢复的上下文
        agent.context.maybe_compress(agent.messages, agent.llm)
```

**预期收益**：长会话恢复后不再浪费 token。

**改动量**：约 5 行

---

### 7. 并行工具执行的"确认阻塞"问题

**现状**：`_exec_tools_parallel` 会将所有工具调用提交到线程池并行执行，但如果并行工具中有需要用户确认的（如 `send_email`），确认是交互式的，不能并行。

**涉及代码**：`corecoder/agent.py` 第 105-118 行

**优化方案**：并行执行前先做一轮确认拦截：

```python
def _exec_tools_parallel(self, tool_calls, on_tool=None) -> list[str]:
    # 先串行做确认检查
    for tc in tool_calls:
        if self.guard and self.guard.should_confirm(tc.name, tc.arguments):
            if not self._ask_user(confirm_msg):
                tc._cancelled = True

    # 并行执行未被取消的工具
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for tc in tool_calls:
            if getattr(tc, '_cancelled', False):
                futures.append(None)
            else:
                futures.append(pool.submit(self._exec_tool, tc))

        results = []
        for f in futures:
            if f is None:
                results.append("⛔ 用户取消了此操作")
            else:
                results.append(f.result())
        return results
```

**预期收益**：配合 guard 机制的必要改动，防止危险操作被并行绕过确认。

**改动量**：约 20 行

---

### 8. LLM 调用缺少 Fallback 模型机制

**现状**：当主模型完全不可用时（如 API 服务宕机），Agent 直接崩溃。

**涉及代码**：`corecoder/llm.py` 第 188-203 行 `_call_with_retry()`

**优化方案**：配置 Fallback 模型链：

```python
# config.py
fallback_model: str = ""  # 如 "gpt-4o-mini"

# llm.py
class LLM:
    def __init__(self, ..., fallback_model: str | None = None):
        self.fallback_model = fallback_model
        if fallback_model:
            self._fallback_client = OpenAI(api_key=api_key, base_url=base_url)

    def chat(self, messages, tools=None, on_token=None) -> LLMResponse:
        try:
            return self._do_chat(messages, tools, on_token)
        except Exception as e:
            if self.fallback_model:
                return self._do_chat_fallback(messages, tools, on_token)
            raise
```

**预期收益**：可靠性提升，主模型不可用时自动降级。

**改动量**：约 30 行

---

## 三、低影响但值得关注的优化

### 9. `max_rounds` 达到上限时的处理过于简单

**现状**：直接返回 `"(reached maximum tool-call rounds)"`，用户不知道 Agent 做了什么、做到哪一步了。

**涉及代码**：`corecoder/agent.py` 第 91 行

**优化方案**：让 LLM 做一次最终总结：

```python
if rounds_exhausted:
    self.messages.append({
        "role": "user",
        "content": "[系统] 已达到最大工具调用轮次，请总结目前已完成的工作和未完成的部分。"
    })
    resp = self.llm.chat(messages=self._full_messages(), on_token=on_token)
    return resp.content
```

**预期收益**：用户体验改善，不会突然中断。

**改动量**：约 10 行

---

### 10. 上下文压缩的 `_flatten` 损失信息过多

**现状**：每条消息截断到 400 字符，对于邮件内容来说太短了。

**涉及代码**：`corecoder/context.py` 第 211-218 行

**优化方案**：按消息角色差异化截断：

```python
@staticmethod
def _flatten(messages: list[dict]) -> str:
    parts = []
    for m in messages:
        role = m.get("role", "?")
        text = m.get("content", "") or ""
        if not text:
            continue
        # assistant 消息通常更简洁，可以少截
        # user/tool 消息可能包含重要上下文，多保留
        limit = 200 if role == "assistant" else 600
        parts.append(f"[{role}] {text[:limit]}")
    return "\n".join(parts)
```

**预期收益**：压缩质量微调，保留更多关键信息。

**改动量**：约 5 行

---

### 11. 缺少 Agent 级别的"防幻觉"机制

**现状**：邮件助手中，LLM 可能会编造不存在的邮件 UID、混淆不同邮件的信息、在摘要中添加邮件原文没有的内容。

**优化方案**：在系统提示词中增加"防幻觉"规则：

```
## 防幻觉规则
22. **只使用工具返回的真实数据。** 不要编造邮件内容、发件人或主题。
23. **UID 来自工具返回。** 回复或操作邮件时，UID 必须来自 read_inbox/search_email 的返回结果，不要自行构造。
24. **区分事实与推测。** 如果某信息不在邮件原文中，明确标注为推测。
```

**预期收益**：邮件信息准确性提升。

**改动量**：约 5 行

---

## 优先级总览

| 优先级 | 编号 | 优化项 | 预期收益 | 改动量 |
|:---:|:---:|------|------|------|
| **P0** | 2 | Token 估算修正 | 上下文空间利用率提升 30%-50% | ~10 行 |
| **P0** | 1 | 工具结果后处理（错误分类提示） | Agent 对错误的处理更智能，减少盲目重试 | ~30 行 |
| **P1** | 3 | 动态系统提示词（状态注入） | LLM 对当前状态感知更准确 | ~40 行 |
| **P1** | 4 | 子代理优化（上下文传递 + 工具定制） | 子代理效率和准确性提升 | ~30 行 |
| **P1** | 6 | 会话恢复时主动压缩 | 长会话恢复后不再浪费 token | ~5 行 |
| **P1** | 9 | max_rounds 达上限时的优雅退出 | 用户体验改善 | ~10 行 |
| **P2** | 5 | Agent 级记忆机制 | 跨会话学习，体验提升 | ~80 行 |
| **P2** | 7 | 并行工具的确认阻塞处理 | 配合 guard 机制的必要改动 | ~20 行 |
| **P2** | 8 | Fallback 模型 | 可靠性提升 | ~30 行 |
| **P2** | 11 | 防幻觉规则 | 邮件信息准确性提升 | ~5 行 |
| **P3** | 10 | _flatten 差异化截断 | 压缩质量微调 | ~5 行 |

---

## 实施建议

1. **第一阶段**（P0）：先修 Token 估算和工具结果后处理，这两项改动量小但收益大，且互不依赖，可并行开发。
2. **第二阶段**（P1）：动态系统提示词和子代理优化是核心架构改进，需要仔细测试。会话恢复压缩和优雅退出可同步进行。
3. **第三阶段**（P2）：记忆机制是最大改动，建议单独迭代。并行确认和 Fallback 可在 P1 完成后顺手加入。
4. **第四阶段**（P3）：差异化截断和防幻觉规则属于润色级别，可随时补充。
