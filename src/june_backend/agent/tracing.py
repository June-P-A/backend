"""A readable trace of each agent run: the prompt, every LLM call and tool call, and any failure.

LangChain reports all of these through callbacks, so one handler passed to the agent's run config is enough.
Each request gets its own handler (see `trace_config`), which keeps the counters and the run id per request.

`full` traces include prompts, tool arguments and results, which is personal financial data, so it is opt-in
(`JUNE_AGENT_TRACE`). Values are cut to `JUNE_AGENT_TRACE_MAX_CHARS`.
"""

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult

from june_backend import config

logger = logging.getLogger("june_backend.agent.trace")

_RECENT_MESSAGES = 4  # how many of the latest messages an LLM call's input shows in `full` mode


def _clip(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", "\\n")
    limit = config.AGENT_TRACE_MAX_CHARS
    return text if len(text) <= limit else f"{text[:limit]}... [{len(text) - limit} more chars]"


def _message_text(message: BaseMessage) -> str:
    return message.text if message.text else ""


def _describe_message(message: BaseMessage) -> str:
    text = _clip(_message_text(message))
    calls = getattr(message, "tool_calls", None)
    if calls:
        text += " tool_calls=" + ", ".join(f"{call['name']}({_clip(call['args'])})" for call in calls)
    name = getattr(message, "name", None)
    status = getattr(message, "status", None)
    label = message.type + (f":{name}" if name else "") + (f"[{status}]" if status == "error" else "")
    return f"{label}: {text}"


def _tool_names(kwargs: dict[str, Any]) -> list[str]:
    """Names of the tools bound to the model, from whichever shape the provider reports them in."""
    tools = (kwargs.get("invocation_params") or {}).get("tools") or []
    return [(tool.get("function") or tool).get("name", "?") for tool in tools if isinstance(tool, dict)]


class AgentTraceHandler(AsyncCallbackHandler):
    def __init__(self, *, full: bool) -> None:
        self._full = full
        self._run = "------"
        self._root: UUID | None = None
        self._started: dict[UUID, float] = {}
        self._tool_names: dict[UUID, str] = {}
        self._llm_calls = 0
        self._tool_calls = 0
        self._failed = False
        self._tool_errors = 0
        self._system_shown = False

    def _log(self, label: str, text: str, level: int = logging.INFO) -> None:
        logger.log(level, "[%s] %-7s %s", self._run, label, text)
        if config.AGENT_TRACE_FILE:
            record = {"ts": datetime.now(UTC).isoformat(), "run": self._run, "event": label.strip(), "text": text}
            with open(config.AGENT_TRACE_FILE, "a", encoding="utf-8") as sink:
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _elapsed_ms(self, run_id: UUID) -> float:
        return (time.perf_counter() - self._started.pop(run_id, time.perf_counter())) * 1000

    async def on_chain_start(
        self, serialized: Any, inputs: Any, *, run_id: UUID, parent_run_id: UUID | None = None, **kwargs: Any
    ) -> None:
        if parent_run_id is not None or self._root is not None:
            return
        self._root = run_id
        self._run = run_id.hex[-6:]  # the start of a UUIDv7 is a timestamp, so use the random end
        self._started[run_id] = time.perf_counter()
        messages = inputs.get("messages", []) if isinstance(inputs, dict) else []
        prompt = next((m for m in reversed(messages) if getattr(m, "type", "") == "human"), None)
        if prompt is None:
            self._log("USER", "(no user message)")
        elif self._full:
            self._log("USER", _clip(_message_text(prompt)))
        else:  # what the user wrote is personal; a summary only says how long it was
            self._log("USER", f"{len(_message_text(prompt))} chars")

    async def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        if run_id != self._root:
            return
        seconds = self._elapsed_ms(run_id) / 1000
        self._log(
            "DONE" if not self._failed else "FAILED",
            f"{self._llm_calls} llm calls, {self._tool_calls} tool calls"
            + (f" ({self._tool_errors} failed)" if self._tool_errors else "")
            + f", {seconds:.1f}s",
            logging.INFO if not self._failed else logging.WARNING,
        )

    async def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        if run_id != self._root:
            return
        self._failed = True
        self._log("ERROR", f"run failed: {type(error).__name__}: {_clip(str(error))}", logging.ERROR)

    async def on_chat_model_start(
        self,
        serialized: Any,
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        self._llm_calls += 1
        self._started[run_id] = time.perf_counter()
        history = messages[0] if messages else []
        tools = _tool_names(kwargs)
        listed = f" [{', '.join(tools)}]" if self._full and tools else ""
        self._log("LLM ->", f"{len(history)} messages, {len(tools)} tools{listed}")
        if not self._full:
            return
        if history and history[0].type == "system" and not self._system_shown:
            self._system_shown = True
            self._log("SYSTEM", _clip(_message_text(history[0])))
        for message in [m for m in history if m.type != "system"][-_RECENT_MESSAGES:]:
            self._log("  in", _describe_message(message))

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        message = response.generations[0][0].message if response.generations and response.generations[0] else None
        usage = getattr(message, "usage_metadata", None) or {}
        calls = getattr(message, "tool_calls", None) or []
        summary = f"{self._elapsed_ms(run_id):.0f}ms"
        if usage:
            summary += f", {usage.get('input_tokens', '?')} in / {usage.get('output_tokens', '?')} out tokens"
        summary += f", tool_calls=[{', '.join(call['name'] for call in calls)}]" if calls else ", final answer"
        self._log("LLM <-", summary)
        if not self._full or message is None:
            return
        reasoning = message.additional_kwargs.get("reasoning_content")
        if reasoning:
            self._log("  think", _clip(reasoning))
        if message.text:
            self._log("  out", _clip(message.text))
        for call in calls:
            self._log("  call", f"{call['name']}({_clip(call['args'])})")

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._failed = True
        self._started.pop(run_id, None)
        self._log("LLM !!", f"{type(error).__name__}: {_clip(str(error))}", logging.ERROR)

    async def on_tool_start(
        self, serialized: Any, input_str: str, *, run_id: UUID, inputs: dict[str, Any] | None = None, **kwargs: Any
    ) -> None:
        self._tool_calls += 1
        name = (serialized or {}).get("name") or kwargs.get("name") or "?"
        self._started[run_id] = time.perf_counter()
        self._tool_names[run_id] = name
        self._log("TOOL ->", f"{name} {_clip(inputs if inputs is not None else input_str)}" if self._full else name)

    async def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        name = self._tool_names.pop(run_id, "?")
        failed = getattr(output, "status", "success") == "error"
        self._tool_errors += failed
        text = output.text if isinstance(output, BaseMessage) else str(output)
        outcome = "error" if failed else "ok"
        detail = f" {_clip(text) or '(empty result)'}" if self._full or failed else ""
        self._log("TOOL <-", f"{name} {outcome} ({self._elapsed_ms(run_id):.0f}ms){detail}", logging.WARNING if failed else logging.INFO)

    async def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        name = self._tool_names.pop(run_id, "?")
        self._tool_errors += 1
        self._started.pop(run_id, None)
        self._log("TOOL !!", f"{name}: {type(error).__name__}: {_clip(str(error))}", logging.ERROR)


def trace_config() -> dict[str, Any]:
    """Run config for one agent run; pass it as `config=` to `astream`/`ainvoke`."""
    if config.AGENT_TRACE == "off":
        return {}
    return {"callbacks": [AgentTraceHandler(full=config.AGENT_TRACE == "full")]}
