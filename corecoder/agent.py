"""Core agent loop.

This is the heart of CoreCoder.  The pattern is simple:

    user message -> LLM (with tools) -> tool calls? -> execute -> loop
                                      -> text reply? -> return to user

It keeps looping until the LLM responds with plain text (no tool calls),
which means it's done working and ready to report back.

Domain rules are injected dynamically (Layer 1 of the three-layer prompt
architecture): when a tool from a given domain is first called, that domain's
rules are appended to the system prompt for the remainder of the conversation.
"""

import concurrent.futures
from .llm import LLM
from .tools import ALL_TOOLS, get_tool
from .tools.base import Tool
from .tools.agent import AgentTool
from .tools.analyze_attachment import AnalyzeAttachmentTool
from .tools.todo import TodoTool
from .prompt import core_prompt
from .context import ContextManager
from .lessons import load_lessons


class Agent:
    # Domain -> tool name mapping
    _DOMAIN_TOOLS: dict[str, set[str]] = {
        "email": {
            "read_inbox", "send_email", "reply_email", "search_email",
            "download_attachment", "read_attachment", "analyze_attachment",
            "list_folders",
        },
        "file": {"read_file", "write_file", "edit_file"},
        "todo": {"todo"},
    }

    # Domain -> lazy rule loader (avoids circular imports at module level)
    _DOMAIN_RULE_LOADERS: dict[str, dict] = {
        "email": {"module": "corecoder.knowledge.email_rules", "attr": "EMAIL_RULES"},
        "file":  {"module": "corecoder.knowledge.file_rules",  "attr": "FILE_RULES"},
        "todo":  {"module": "corecoder.knowledge.todo_rules",  "attr": "TODO_RULES"},
    }

    def __init__(
        self,
        llm: LLM,
        tools: list[Tool] | None = None,
        max_context_tokens: int = 128_000,
        max_rounds: int = 50,
        system_prompt_override: str | None = None,
    ):
        self.llm = llm
        self.tools = tools if tools is not None else ALL_TOOLS
        self.messages: list[dict] = []
        self.context = ContextManager(max_tokens=max_context_tokens)
        self.max_rounds = max_rounds

        # Dynamic domain rule injection state
        self._injected_domains: set[str] = set()
        self._domain_rules: list[str] = []
        self._lessons: list[str] = load_lessons()

        # Build initial system prompt (core only)
        if system_prompt_override:
            self._system = system_prompt_override
        else:
            self._system = self._build_system_prompt()

        # wire up sub-agent capability
        for t in self.tools:
            if isinstance(t, (AgentTool, AnalyzeAttachmentTool, TodoTool)):
                t._parent_agent = self

    def _build_system_prompt(self) -> str:
        """Dynamically assemble the system prompt: core + injected domain rules."""
        base = core_prompt(self.tools, self._lessons)
        if self._domain_rules:
            rules = "\n".join(self._domain_rules)
            return f"{base}\n# 领域规则\n{rules}\n"
        return base

    def _maybe_inject_domain(self, tool_name: str) -> None:
        """Check if a tool belongs to an uninjected domain, and inject that domain's rules."""
        for domain, tool_names in self._DOMAIN_TOOLS.items():
            if domain not in self._injected_domains and tool_name in tool_names:
                self._injected_domains.add(domain)
                # Lazy-load the domain rules
                loader = self._DOMAIN_RULE_LOADERS[domain]
                import importlib
                mod = importlib.import_module(loader["module"])
                rules = getattr(mod, loader["attr"])
                self._domain_rules.append(rules)
                # Rebuild system prompt with the new domain rules
                self._system = self._build_system_prompt()

    def _full_messages(self) -> list[dict]:
        return [{"role": "system", "content": self._system}] + self.messages

    def _tool_schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools]

    def chat(self, user_input: str, on_token=None, on_tool_complete=None) -> str:
        """Process one user message. May involve multiple LLM/tool rounds.

        Args:
            on_token: Called for each streamed text token from the LLM.
            on_tool_complete: Called after a tool finishes execution, with
                (name, arguments, result). Replaces the old on_tool + on_tool_result.
        """
        self.messages.append({"role": "user", "content": user_input})
        self.context.maybe_compress(self.messages, self.llm)

        for _ in range(self.max_rounds):
            resp = self.llm.chat(
                messages=self._full_messages(),
                tools=self._tool_schemas(),
                on_token=on_token,
            )

            # no tool calls -> LLM is done, return text
            if not resp.tool_calls:
                self.messages.append(resp.message)
                return resp.content

            # tool calls -> execute (parallel when multiple, like Claude Code's
            # StreamingToolExecutor which runs independent tools concurrently)
            self.messages.append(resp.message)

            if len(resp.tool_calls) == 1:
                tc = resp.tool_calls[0]
                result = self._exec_tool(tc)
                if on_tool_complete:
                    on_tool_complete(tc.name, tc.arguments, result)
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })
            else:
                # parallel execution for multiple tool calls
                results = self._exec_tools_parallel(resp.tool_calls, on_tool_complete)
                for tc, result in zip(resp.tool_calls, results):
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    })

            # compress if tool outputs are big
            self.context.maybe_compress(self.messages, self.llm)

        return "(reached maximum tool-call rounds)"

    def _exec_tool(self, tc) -> str:
        """Execute a single tool call, returning the result string.

        Before execution, checks whether the tool belongs to a domain whose
        rules haven't been injected yet, and injects them if needed.
        """
        self._maybe_inject_domain(tc.name)
        tool = get_tool(tc.name)
        if tool is None:
            result = f"Error: unknown tool '{tc.name}'"
        else:
            try:
                result = tool.execute(**tc.arguments)
            except TypeError as e:
                result = f"Error: bad arguments for {tc.name}: {e}"
            except Exception as e:
                result = f"Error executing {tc.name}: {e}"
        return result

    def _exec_tools_parallel(self, tool_calls, on_tool_complete=None) -> list[str]:
        """Run multiple tool calls concurrently using threads.

        This is inspired by Claude Code's StreamingToolExecutor which starts
        executing tools while the model is still generating.  We simplify to:
        when the model returns N tool calls at once, run them in parallel.
        """
        def _run_one(tc):
            result = self._exec_tool(tc)
            if on_tool_complete:
                on_tool_complete(tc.name, tc.arguments, result)
            return result

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_run_one, tc) for tc in tool_calls]
            return [f.result() for f in futures]

    def reset(self):
        """Clear conversation history."""
        self.messages.clear()
