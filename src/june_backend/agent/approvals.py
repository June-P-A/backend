"""Questions an agent asks the user before it acts, and the user's answers.

A paused run is waiting on one or more interrupts, found on the coordinator's state even when an agent it
called raised them. Each one is shown as a `data-approval` part, and answered with `resume_command`.

- `tool_approval`: the user approves, edits or rejects a write (see `tools.approvals`).
- `mcp_elicitation`: the user confirms a deletion (see `confirm_destructive`).
"""

import logging
from typing import Any

from langgraph.types import Command, Interrupt

from june_backend.exceptions import BusinessRuleError, ConflictError
from june_backend.models.chat import Answer

logger = logging.getLogger(__name__)

_CONFIRM = "confirm"


def waiting_on(state: Any) -> list[Interrupt]:
    """The questions a thread's saved state is waiting for the user to answer."""
    return [interrupt for task in state.tasks for interrupt in task.interrupts]


async def pending(agent: Any, config: dict[str, Any]) -> list[Interrupt]:
    return waiting_on(await agent.aget_state(config))


def _confirmation(value: dict[str, Any]) -> str | None:
    """The question of a confirmation, if that is all it asks."""
    requests = value.get("requests") or []
    if len(requests) == 1 and requests[0].get("key") == _CONFIRM:
        return requests[0]["message"]
    return None


def approval_part(interrupt: Interrupt, decision: str | None = None) -> dict[str, Any] | None:
    """The question as a `data-approval` UI part, or None for a kind of question this app doesn't know.

    Sent again with the same id and a `decision`, it turns the card from a question into the answer given.
    """
    value = interrupt.value
    kind = value.get("type") if isinstance(value, dict) else None
    if kind == "tool_approval":
        data = {"kind": "action", "tool": value["name"], "args": value["args"], "decisions": ["approve", "edit", "reject"]}
    elif kind == "mcp_elicitation" and (message := _confirmation(value)):
        data = {"kind": "confirm", "tool": value["tool_name"], "message": message, "decisions": ["approve", "reject"]}
    else:
        logger.error("A question the app can't show was asked: %r", value)
        return None
    if decision:
        data["decision"] = decision
    return {"type": "data-approval", "id": interrupt.id, "data": {"interruptId": interrupt.id, **data}}


def _decision(interrupt: Interrupt, answer: Answer) -> dict[str, Any]:
    value = interrupt.value
    if value.get("type") == "tool_approval":
        if answer.type == "approve":
            return {"type": "approve"}
        if answer.type == "reject":
            return {"type": "reject", **({"message": answer.message} if answer.message else {})}
        if answer.args is None:
            raise BusinessRuleError("Send the changed values to edit this action.")
        return {"type": "edit", "edited_action": {"name": value["name"], "args": answer.args}}
    if answer.type == "edit":
        raise BusinessRuleError("This can only be approved or rejected.")
    if answer.type == "approve":
        return {"responses": {_CONFIRM: {"action": "accept", "content": {_CONFIRM: True}}}}
    return {"responses": {_CONFIRM: {"action": "decline"}}}


def resume_command(waiting: list[Interrupt], answers: dict[str, Answer]) -> Command:
    """Check that `answers` are for exactly the questions still waiting, and turn them into a resume.

    A stale or repeated answer would otherwise run (or skip) an action the user didn't mean.
    """
    if not waiting:
        raise ConflictError("Nothing is waiting for approval.")
    if set(answers) != {interrupt.id for interrupt in waiting}:
        raise ConflictError("These approvals are out of date. Reload the page to see what is waiting.")
    return Command(resume={interrupt.id: _decision(interrupt, answers[interrupt.id]) for interrupt in waiting})
