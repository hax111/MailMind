"""Interactive REPL - the user-facing terminal interface."""

import sys
import os
import argparse

from rich.console import Console
from rich.markdown import Markdown
from rich.live import Live
from rich.panel import Panel
from prompt_toolkit import prompt as pt_prompt
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings

from .agent import Agent
from .llm import LLM, LiteLLM
from .config import Config
from .session import save_session, load_session, list_sessions
from . import __version__

console = Console()


def _parse_args():
    p = argparse.ArgumentParser(
        prog="corecoder",
        description="Minimal AI coding agent. Works with any OpenAI-compatible LLM.",
    )
    p.add_argument("-m", "--model", help="Model name (default: $CORECODER_MODEL or gpt-4o)")
    p.add_argument("--base-url", help="API base URL (default: $OPENAI_BASE_URL)")
    p.add_argument("--api-key", help="API key (default: $OPENAI_API_KEY)")
    p.add_argument("-p", "--prompt", help="One-shot prompt (non-interactive mode)")
    p.add_argument("-r", "--resume", metavar="ID", help="Resume a saved session")
    p.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args()


def main():
    args = _parse_args()
    config = Config.from_env()

    # CLI args override env vars
    if args.model:
        config.model = args.model
    if args.base_url:
        config.base_url = args.base_url
    if args.api_key:
        config.api_key = args.api_key

    if not config.api_key:
        console.print("[red bold]No API key found.[/]")
        console.print(
            "Set one of: OPENAI_API_KEY, DEEPSEEK_API_KEY, or CORECODER_API_KEY\n"
            "\nExamples:\n"
            "  # OpenAI\n"
            "  export OPENAI_API_KEY=sk-...\n"
            "\n"
            "  # DeepSeek\n"
            "  export OPENAI_API_KEY=sk-... OPENAI_BASE_URL=https://api.deepseek.com\n"
            "\n"
            "  # Ollama (local)\n"
            "  export OPENAI_API_KEY=ollama OPENAI_BASE_URL=http://localhost:11434/v1 CORECODER_MODEL=qwen2.5-coder\n"
        )
        sys.exit(1)

    llm_cls = LiteLLM if config.provider == "litellm" else LLM
    llm = llm_cls(
        model=config.model,
        api_key=config.api_key,
        base_url=config.base_url,
        temperature=config.temperature,
        max_tokens=config.max_tokens,
    )
    agent = Agent(llm=llm, max_context_tokens=config.max_context_tokens)

    # Initialize todo scheduler
    from .todo import TodoStore, Notifier, Scheduler
    from .tools.todo import TodoTool

    todo_store = TodoTool.get_store()
    todo_notifier = Notifier(config)
    todo_scheduler = Scheduler(todo_store, todo_notifier, config)

    # Set scan callback — the scheduler will call this to trigger a scan
    def _todo_scan_callback():
        """Run a scan via TodoTool directly (not through agent loop)."""
        tool = TodoTool()
        tool._parent_agent = agent
        return tool.execute(action="scan")

    todo_scheduler.set_scan_callback(_todo_scan_callback)

    # resume saved session
    if args.resume:
        loaded = load_session(args.resume)
        if loaded:
            agent.messages, loaded_model = loaded
            # restore the model from the saved session unless overridden by CLI
            if not args.model:
                agent.llm.model = loaded_model
                config.model = loaded_model
            console.print(f"[green]Resumed session: {args.resume} (model: {agent.llm.model})[/green]")
        else:
            console.print(f"[red]Session '{args.resume}' not found.[/red]")
            sys.exit(1)

    # one-shot mode
    if args.prompt:
        _run_once(agent, args.prompt)
        return

    # interactive REPL
    _repl(agent, config, todo_scheduler)


def _run_once(agent: Agent, prompt: str):
    """Non-interactive: run one prompt and exit."""
    streamed: list[str] = []
    live = None

    def on_token(tok):
        nonlocal live
        streamed.append(tok)
        if live is None:
            live = Live(Markdown(""), console=console, refresh_per_second=8, vertical_overflow="visible")
            live.start()
        live.update(Markdown("".join(streamed)))

    def on_tool_complete(name, kwargs, result):
        nonlocal live
        if live is not None:
            live.stop()
            live = None
            console.print()
        console.print(f"[dim]> {name}({_brief(kwargs)})[/dim]")
        from .email_display import display_tool_result
        display_tool_result(console, name, kwargs, result)
        streamed.clear()

    try:
        agent.chat(prompt, on_token=on_token, on_tool_complete=on_tool_complete)
    finally:
        if live is not None:
            live.stop()

    if streamed:
        console.print()
    _cleanup()


def _cleanup():
    """Clean up resources before exit."""
    try:
        from .tools.email_connection_pool import ConnectionManager
        ConnectionManager.get_instance().close_all()
    except Exception:
        pass


def _repl(agent: Agent, config: Config, todo_scheduler=None):
    """Interactive read-eval-print loop."""
    # Start todo scheduler
    if todo_scheduler:
        todo_scheduler.start()

    # Show startup todo summary
    _show_todo_summary(console)

    console.print(Panel(
        f"[bold]CoreCoder[/bold] v{__version__}\n"
        f"Model: [cyan]{config.model}[/cyan]"
        + (f"  Base: [dim]{config.base_url}[/dim]" if config.base_url else "")
        + "\nType [bold]/help[/bold] for commands, [bold]Ctrl+C[/bold] to cancel, [bold]quit[/bold] to exit.",
        border_style="blue",
    ))

    hist_path = os.path.expanduser("~/.corecoder_history")
    history = FileHistory(hist_path)

    # Enter submits, Escape+Enter inserts a newline (for pasting code blocks etc.)
    kb = KeyBindings()

    @kb.add("enter")
    def _submit(event):
        event.current_buffer.validate_and_handle()

    @kb.add("escape", "enter")
    def _newline(event):
        event.current_buffer.insert_text("\n")

    while True:
        try:
            user_input = pt_prompt(
                "You > ",
                history=history,
                multiline=True,
                key_bindings=kb,
                prompt_continuation="...  ",
            ).strip()
        except (EOFError, KeyboardInterrupt):
            _cleanup()
            console.print("\nBye!")
            break

        if not user_input:
            continue

        # built-in commands
        if user_input.lower() in ("quit", "exit", "/quit", "/exit"):
            _cleanup()
            break
        if user_input == "/help":
            _show_help()
            continue
        if user_input == "/reset":
            agent.reset()
            console.print("[yellow]Conversation reset.[/yellow]")
            continue
        if user_input == "/tokens":
            p = agent.llm.total_prompt_tokens
            c = agent.llm.total_completion_tokens
            line = f"Tokens: [cyan]{p}[/cyan] prompt + [cyan]{c}[/cyan] completion = [bold]{p+c}[/bold] total"
            cost = agent.llm.estimated_cost
            if cost is not None:
                line += f"  (~${cost:.4f})"
            console.print(line)
            continue
        if user_input == "/model" or user_input.startswith("/model "):
            new_model = user_input[7:].strip() if user_input.startswith("/model ") else ""
            if new_model:
                agent.llm.model = new_model
                config.model = new_model
                console.print(f"Switched to [cyan]{new_model}[/cyan]")
            else:
                console.print(f"Current model: [cyan]{config.model}[/cyan]")
            continue
        if user_input == "/compact":
            from .context import estimate_tokens
            before = estimate_tokens(agent.messages)
            compressed = agent.context.maybe_compress(agent.messages, agent.llm)
            after = estimate_tokens(agent.messages)
            if compressed:
                console.print(f"[green]Compressed: {before} → {after} tokens ({len(agent.messages)} messages)[/green]")
            else:
                console.print(f"[dim]Nothing to compress ({before} tokens, {len(agent.messages)} messages)[/dim]")
            continue
        if user_input == "/save":
            sid = save_session(agent.messages, config.model)
            console.print(f"[green]Session saved: {sid}[/green]")
            console.print(f"Resume with: corecoder -r {sid}")
            continue
        if user_input == "/diff":
            from .tools.edit import _changed_files
            if not _changed_files:
                console.print("[dim]No files modified this session.[/dim]")
            else:
                console.print(f"[bold]Files modified this session ({len(_changed_files)}):[/bold]")
                for f in sorted(_changed_files):
                    console.print(f"  [cyan]{f}[/cyan]")
            continue
        if user_input == "/sessions":
            sessions = list_sessions()
            if not sessions:
                console.print("[dim]No saved sessions.[/dim]")
            else:
                for s in sessions:
                    console.print(f"  [cyan]{s['id']}[/cyan] ({s['model']}, {s['saved_at']}) {s['preview']}")
            continue
        if user_input == "/todo" or user_input.startswith("/todo "):
            _handle_todo_command(console, agent, user_input)
            continue
        if user_input == "/lessons":
            _show_lessons(console)
            continue
        if user_input.startswith("/learn "):
            rule = user_input[7:].strip()
            if rule:
                from .lessons import add_lesson, load_lessons
                add_lesson(rule, source="user_report")
                # Reload lessons into agent's system prompt
                agent._lessons = load_lessons()
                agent._system = agent._build_system_prompt()
                console.print(f"[green]已记录新规则：{rule}[/green]")
            else:
                console.print("[yellow]用法：/learn <规则内容>[/yellow]")
            continue

        # call the agent — Live + Markdown rendering for LLM output
        streamed: list[str] = []
        rendered_tools: set[str] = set()
        live = None

        def on_token(tok):
            nonlocal live
            streamed.append(tok)
            if live is None:
                live = Live(
                    Markdown(""),
                    console=console,
                    refresh_per_second=8,
                    vertical_overflow="visible",
                )
                live.start()
            live.update(Markdown("".join(streamed)))

        def on_tool_complete(name, kwargs, result):
            nonlocal live
            # Stop Live if active (tool execution interrupts text streaming)
            if live is not None:
                live.stop()
                live = None
                console.print()
            # Show compact tool call + result
            console.print(f"[dim]> {name}({_brief(kwargs)})[/dim]")
            from .email_display import display_tool_result
            rendered = display_tool_result(console, name, kwargs, result)
            if rendered:
                rendered_tools.add(name)
            # Clear streamed text — next LLM response starts fresh
            streamed.clear()

        try:
            response = agent.chat(user_input, on_token=on_token, on_tool_complete=on_tool_complete)

            # Stop Live if still active (final text response was streamed)
            if live is not None:
                live.stop()
                live = None

            if streamed:
                # Tokens were rendered via Live, just add trailing newline
                console.print()
            elif response:
                # No streaming (rare: tool-only round with no final text),
                # render the response as Markdown
                console.print(Markdown(response))

            # Dim hint if tools were rendered as reference data
            if rendered_tools:
                console.print("[dim]📊 完整数据见上方表格[/dim]\n")

        except KeyboardInterrupt:
            if live is not None:
                live.stop()
                live = None
            console.print("\n[yellow]Interrupted.[/yellow]")
        except Exception as e:
            if live is not None:
                live.stop()
                live = None
            console.print(f"\n[red]Error: {e}[/red]")


def _show_help():
    console.print(Panel(
        "[bold]Commands:[/bold]\n"
        "  /help          Show this help\n"
        "  /reset         Clear conversation history\n"
        "  /model         Show current model\n"
        "  /model <name>  Switch model mid-conversation\n"
        "  /tokens        Show token usage\n"
        "  /compact       Compress conversation context\n"
        "  /diff          Show files modified this session\n"
        "  /save          Save session to disk\n"
        "  /sessions      List saved sessions\n"
        "  /todo          Show todo task list\n"
        "  /todo scan     Scan emails for new tasks\n"
        "  /lessons       Show learned lessons log\n"
        "  /learn <rule>  Add a new lesson rule\n"
        "  quit           Exit CoreCoder\n"
        "\n"
        "[bold]Input:[/bold]\n"
        "  Enter          Submit message\n"
        "  Esc+Enter      Insert newline (for pasting code)",
        title="CoreCoder Help",
        border_style="dim",
    ))


def _brief(kwargs: dict, maxlen: int = 80) -> str:
    s = ", ".join(f"{k}={repr(v)[:40]}" for k, v in kwargs.items())
    return s[:maxlen] + ("..." if len(s) > maxlen else "")


def _show_lessons(console: Console):
    """Display all learned lessons."""
    from .lessons import list_lessons
    lessons = list_lessons()
    if not lessons:
        console.print("[dim]暂无犯错日志。使用 /learn <规则> 添加。[/dim]")
        return
    console.print("[bold]犯错日志：[/bold]")
    source_map = {"manual": "手动", "auto_detect": "自动", "user_report": "用户上报"}
    for item in lessons:
        source = source_map.get(item.get("source", ""), item.get("source", ""))
        console.print(f"  [{source}] {item['rule']}")


def _show_todo_summary(console: Console):
    """Show a brief todo summary at startup if there are pending tasks."""
    try:
        from .tools.todo import TodoTool
        store = TodoTool.get_store()
        store.check_expired()  # Update expired status
        pending = store.list_todos(status="pending")
        expired = store.list_todos(status="expired")
        if pending or expired:
            parts = []
            if pending:
                parts.append(f"{len(pending)} 项待办")
            if expired:
                parts.append(f"{len(expired)} 项已过期")
            summary = "，".join(parts)
            console.print(f"🔔 你有 {summary}任务。输入 [bold]/todo[/bold] 查看详情。\n")
    except Exception:
        pass  # Silently skip if todo is not available


def _handle_todo_command(console: Console, agent: Agent, user_input: str):
    """Handle /todo slash command."""
    try:
        from .tools.todo import TodoTool
        from .email_display import display_tool_result

        tool = TodoTool()
        tool._parent_agent = agent
        store = TodoTool.get_store()
        store.check_expired()  # Update expired status

        # Parse sub-command
        parts = user_input.strip().split(maxsplit=1)
        sub_cmd = parts[1].strip() if len(parts) > 1 else ""

        if sub_cmd == "scan":
            result = tool.execute(action="scan")
            console.print(f"[dim]> todo(action=scan)[/dim]")
            display_tool_result(console, "todo", {"action": "scan"}, result) or console.print(result)
        elif sub_cmd in ("all", "completed", "expired"):
            result = tool.execute(action="list", status=sub_cmd)
            console.print(f"[dim]> todo(action=list, status={sub_cmd})[/dim]")
            display_tool_result(console, "todo", {"action": "list", "status": sub_cmd}, result) or console.print(result)
        elif sub_cmd:
            # Try to match as a todo_id for complete/cancel
            if sub_cmd.startswith("complete "):
                todo_id = sub_cmd[9:].strip()
                result = tool.execute(action="complete", todo_id=todo_id)
                console.print(result)
            elif sub_cmd.startswith("cancel "):
                todo_id = sub_cmd[7:].strip()
                result = tool.execute(action="cancel", todo_id=todo_id)
                console.print(result)
            else:
                console.print(f"[yellow]未知的 /todo 子命令: {sub_cmd}[/yellow]")
                console.print("可用命令: /todo, /todo scan, /todo all, /todo completed, /todo expired, /todo complete <id>, /todo cancel <id>")
        else:
            # Default: list pending
            result = tool.execute(action="list", status="pending")
            console.print(f"[dim]> todo(action=list, status=pending)[/dim]")
            display_tool_result(console, "todo", {"action": "list", "status": "pending"}, result) or console.print(result)
    except Exception as e:
        console.print(f"[red]待办命令出错: {e}[/red]")
