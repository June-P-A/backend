import pytest
from conftest import tool_call
from langchain.messages import AIMessage, HumanMessage, ToolMessage

from june_backend.controllers.ui_stream import to_ui_messages
from june_backend.models.chat import UIChatRequest, UIMessage


def dump(messages):
    return [m.model_dump() for m in messages]


def test_a_plain_exchange():
    messages = [HumanMessage(content="hi", id="h1"), AIMessage(content="hello", id="a1")]
    assert dump(to_ui_messages(messages)) == [
        {"id": "h1", "role": "user", "parts": [{"type": "text", "text": "hi"}]},
        {
            "id": "a1",
            "role": "assistant",
            "parts": [{"type": "step-start"}, {"type": "text", "text": "hello", "state": "done"}],
        },
    ]


def test_tool_calls_become_parts_with_their_results():
    messages = [
        HumanMessage(content="total?", id="h1"),
        AIMessage(content="", id="a1", tool_calls=[tool_call("get_summary", {"month": 10}, "c1")]),
        ToolMessage(content='{"net": 5}', tool_call_id="c1"),
        AIMessage(content="You made 5.", id="a2"),
    ]
    user, assistant = to_ui_messages(messages)
    assert user.role == "user"
    assert assistant.id == "a1"  # both LLM steps belong to one assistant message
    assert assistant.parts == [
        {"type": "step-start"},
        {
            "type": "tool-get_summary",
            "toolCallId": "c1",
            "state": "output-available",
            "input": {"month": 10},
            "output": {"net": 5},
        },
        {"type": "step-start"},
        {"type": "text", "text": "You made 5.", "state": "done"},
    ]


def test_failed_tools_and_reasoning():
    messages = [
        HumanMessage(content="x", id="h1"),
        AIMessage(
            content="",
            id="a1",
            additional_kwargs={"reasoning_content": "thinking"},
            tool_calls=[tool_call("t", {}, "c1")],
        ),
        ToolMessage(content="bad input", tool_call_id="c1", status="error"),
    ]
    _, assistant = to_ui_messages(messages)
    assert assistant.parts[1] == {"type": "reasoning", "text": "thinking", "state": "done"}
    assert assistant.parts[2]["state"] == "output-error"
    assert assistant.parts[2]["errorText"] == "bad input"


def test_each_user_turn_starts_a_new_assistant_message():
    messages = [
        HumanMessage(content="one", id="h1"),
        AIMessage(content="a", id="a1"),
        HumanMessage(content="two", id="h2"),
        AIMessage(content="b", id="a2"),
    ]
    assert [m.role for m in to_ui_messages(messages)] == ["user", "assistant", "user", "assistant"]


def test_request_needs_a_user_message_with_text_and_a_plain_id():
    text = [{"type": "text", "text": "hi"}]
    assert UIChatRequest(id="abc-123_X", message=UIMessage(role="user", parts=text))
    for bad in (
        {"id": "abc", "message": UIMessage(role="assistant", parts=text)},
        {"id": "abc", "message": UIMessage(role="user", parts=[{"type": "text", "text": "  "}])},
        {"id": "abc", "message": UIMessage(role="user", parts=[])},
        {"id": "has space", "message": UIMessage(role="user", parts=text)},
        {"id": "", "message": UIMessage(role="user", parts=text)},
        {"id": "a" * 101, "message": UIMessage(role="user", parts=text)},
    ):
        try:
            UIChatRequest(**bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


@pytest.mark.parametrize(
    "body",
    [
        {"id": "abc"},  # neither a message nor answers
        {"id": "abc", "message": {"role": "user", "parts": [{"type": "text", "text": "hi"}]}, "resume": {"q": {"type": "approve"}}},
        {"id": "abc", "resume": {}},
        {"id": "abc", "resume": {"q": {"type": "maybe"}}},
        {"id": "abc", "resume": {"q": {"type": "reject", "message": "x" * 501}}},
    ],
)
def test_a_request_is_either_a_message_or_answers(body):
    with pytest.raises(ValueError):
        UIChatRequest(**body)


def test_answers_alone_are_a_valid_request():
    assert UIChatRequest(id="abc", resume={"q": {"type": "edit", "args": {"amount": "1"}}})
