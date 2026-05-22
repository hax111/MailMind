"""Multi-layer context compression.

Claude Code uses a 4-layer strategy:
  1. HISTORY_SNIP   - trim old tool outputs to a one-line summary
  2. Microcompact   - LLM-powered summary of old turns (cached)
  3. CONTEXT_COLLAPSE - aggressive compression when nearing hard limit
  4. Autocompact    - periodic background compaction

CoreCoder implements the same idea in 3 layers:
  Layer 1 (tool_snip)   - replace verbose tool results with truncated versions
  Layer 2 (summarize)   - LLM-powered summary of old conversation
  Layer 3 (hard_collapse) - last resort: drop everything except summary + recent
"""

from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .llm import LLM


def _approx_tokens(text: str) -> int:
    """Rough token count. ~3.5 chars/token for mixed en/zh content."""
    return len(text) // 3


def estimate_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        if m.get("content"):
            total += _approx_tokens(m["content"])
        if m.get("tool_calls"):
            total += _approx_tokens(str(m["tool_calls"]))
    return total


class ContextManager:
    def __init__(self, max_tokens: int = 128_000):
        self.max_tokens = max_tokens
        # layer thresholds (fraction of max_tokens)
        self._snip_at = int(max_tokens * 0.50)    # 50% -> snip tool outputs
        self._summarize_at = int(max_tokens * 0.70)  # 70% -> LLM summarize
        self._collapse_at = int(max_tokens * 0.90)   # 90% -> hard collapse

    def maybe_compress(self, messages: list[dict], llm: LLM | None = None) -> bool:
        """Apply compression layers as needed. Returns True if any compression happened."""
        current = estimate_tokens(messages)
        compressed = False

        # Layer 1: snip verbose tool outputs
        if current > self._snip_at:
            if self._snip_tool_outputs(messages):
                compressed = True
                current = estimate_tokens(messages)

        # Layer 2: LLM-powered summarization of old turns
        if current > self._summarize_at and len(messages) > 10:
            if self._summarize_old(messages, llm, keep_recent=8):
                compressed = True
                current = estimate_tokens(messages)

        # Layer 3: hard collapse - last resort
        if current > self._collapse_at and len(messages) > 4:
            self._hard_collapse(messages, llm)
            compressed = True

        return compressed

    @staticmethod
    def _snip_tool_outputs(messages: list[dict]) -> bool:
        """Layer 1: Truncate tool results over 1500 chars to their first/last lines.

        This mirrors Claude Code's HISTORY_SNIP which replaces old tool outputs
        with a one-line summary to reclaim context space.

        The most recent 3 tool messages are protected from snipping, as the LLM
        may not have consumed them yet (e.g., right after tool execution in the
        agent loop). Older tool outputs are safe to snip because the LLM has
        already processed them, and the email assistant will re-invoke tools
        rather than relying on cached results for fresh data.
        """
        # Find indices of all tool messages
        tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]

        # Protect the most recent 3 tool messages (LLM hasn't consumed them yet)
        protected = set(tool_indices[-3:]) if tool_indices else set()

        changed = False
        for idx in tool_indices:
            if idx in protected:
                continue
            m = messages[idx]
            content = m.get("content", "")
            if len(content) <= 1500:
                continue
            lines = content.splitlines()
            if len(lines) <= 6:
                # Few lines but very long content (e.g., base64, long JSON):
                # truncate by character count instead of skipping
                half = 700
                m["content"] = (
                    content[:half]
                    + f"\n... ({len(lines)} lines, {len(content)} chars, "
                    f"snipped {len(content) - 2 * half} chars to save context. "
                    f"NOTE: This data may be outdated or incomplete — re-invoke the tool for full, fresh results.) ...\n"
                    + content[-half:]
                )
                changed = True
                continue
            # keep first 3 + last 3 lines
            snipped = (
                "\n".join(lines[:3])
                + f"\n... ({len(lines)} lines, snipped to save context. "
                f"NOTE: This data may be outdated or incomplete — re-invoke the tool for full, fresh results.) ...\n"
                + "\n".join(lines[-3:])
            )
            m["content"] = snipped
            changed = True
        return changed

    def _summarize_old(self, messages: list[dict], llm: LLM | None,
                       keep_recent: int = 8) -> bool:
        """Layer 2: Summarize old conversation, keep recent messages intact."""
        if len(messages) <= keep_recent:
            return False

        old = messages[:-keep_recent]
        tail = messages[-keep_recent:]

        summary = self._get_summary(old, llm)

        messages.clear()
        messages.append({
            "role": "user",
            "content": f"[Context compressed - conversation summary]\n{summary}",
        })
        messages.append({
            "role": "assistant",
            "content": "Got it, I have the context from our earlier conversation.",
        })
        messages.extend(tail)
        return True

    def _hard_collapse(self, messages: list[dict], llm: LLM | None):
        """Layer 3: Emergency compression. Keep only last 4 messages + summary."""
        tail = messages[-4:] if len(messages) > 4 else messages[-2:]
        summary = self._get_summary(messages[:-len(tail)], llm, layer="collapse")

        messages.clear()
        messages.append({
            "role": "user",
            "content": f"[Hard context reset]\n{summary}",
        })
        messages.append({
            "role": "assistant",
            "content": "Context restored. Continuing from where we left off.",
        })
        messages.extend(tail)

    def _get_summary(self, messages: list[dict], llm: LLM | None,
                     layer: str = "summarize") -> str:
        """Generate summary via LLM or fallback to extraction.

        Args:
            layer: "summarize" for Layer 2 (70%), "collapse" for Layer 3 (90%).
        """
        flat = self._flatten(messages)

        if llm:
            try:
                if layer == "collapse":
                    system_prompt = (
                        "紧急上下文压缩！上下文即将溢出，请极简输出。\n\n"
                        "仅保留以下核心信息（每项最多1-2行）：\n"
                        "- 正在处理的邮件主题和发件人\n"
                        "- 尚未执行的关键操作\n"
                        "- 紧急截止日期\n\n"
                        "丢弃一切细节、解释和已完成的操作。"
                    )
                else:
                    system_prompt = (
                        "你是一个邮件助手的上下文压缩模块。请将以下对话压缩为简洁摘要。\n\n"
                        "必须保留：\n"
                        "- 邮件发件人/收件人及邮件主题\n"
                        "- 关键决策与待办事项（含截止日期）\n"
                        "- 紧急/重要标记\n"
                        "- 当前任务状态与未完成操作\n\n"
                        "应当丢弃：\n"
                        "- 邮件正文的大段引用\n"
                        "- 重复的来回确认\n"
                        "- 已完成的中间步骤\n\n"
                        "摘要格式：\n"
                        "【邮件摘要】(列出涉及的关键邮件)\n"
                        "【待办事项】(列出未完成任务)\n"
                        "【当前状态】(一句话描述进展)"
                    )
                resp = llm.chat(
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": flat[:15000]},
                    ],
                )
                return resp.content
            except Exception:
                pass

        # fallback: extract key lines
        return self._extract_key_info(messages)

    @staticmethod
    def _flatten(messages: list[dict]) -> str:
        parts = []
        for m in messages:
            role = m.get("role", "?")
            text = m.get("content", "") or ""
            if text:
                parts.append(f"[{role}] {text[:400]}")
        return "\n".join(parts)

    @staticmethod
    def _extract_key_info(messages: list[dict]) -> str:
        """Fallback: extract email addresses, urgent items, and subjects without LLM."""
        import re
        emails_seen = set()
        urgent_lines = []
        subject_lines = []

        for m in messages:
            text = m.get("content", "") or ""
            # extract email addresses
            for match in re.finditer(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', text):
                emails_seen.add(match.group())
            for line in text.splitlines():
                stripped = line.strip()
                # extract urgent/TODO lines
                if any(kw in stripped.lower() for kw in
                       ('紧急', 'urgent', 'todo', '截止', 'deadline', '重要', 'asap')):
                    urgent_lines.append(stripped[:150])
                # extract subject lines
                if any(kw in stripped.lower() for kw in
                       ('主题', 'subject', 're:', 'fwd:', '转发', '回复')):
                    subject_lines.append(stripped[:150])

        parts = []
        if emails_seen:
            parts.append(f"相关邮箱: {', '.join(sorted(emails_seen)[:20])}")
        if urgent_lines:
            parts.append(f"紧急事项: {'; '.join(urgent_lines[:5])}")
        if subject_lines:
            parts.append(f"邮件主题: {'; '.join(subject_lines[:5])}")
        return "\n".join(parts) or "(无可提取的邮件上下文)"
