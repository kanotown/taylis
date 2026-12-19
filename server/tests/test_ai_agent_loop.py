"""M252 (docs/AI.md §18.3): the providers' tool loops against stubbed SDK clients. No network."""

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import openai
import pytest
from openai.types.responses import Response

from app.modules.ai.llm import (
    LAST_STEP_NOTE,
    OPENAI_REASONING_ROOM,
    AgentRequest,
    AnthropicProvider,
    LlmError,
    OpenAIProvider,
    ToolCall,
    ToolReply,
    ToolSpec,
)

TOOL = ToolSpec(
    name="read_channel",
    description="Read a channel",
    schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
)


def _request(model: str, *, max_steps: int = 10, web_search: bool = False) -> AgentRequest:
    return AgentRequest(
        model=model,
        effort="medium",
        system="決まり",
        user="頼むこと",
        max_tokens=4000,
        tools=(TOOL,),
        web_search=web_search,
        max_steps=max_steps,
    )


class _Tools:
    """A tool handler that records the calls and answers from `replies` (else "ok")."""

    def __init__(self, replies: list[ToolReply] | None = None) -> None:
        self.calls: list[ToolCall] = []
        self.replies = replies or []

    async def __call__(self, call: ToolCall) -> ToolReply:
        self.calls.append(call)
        return self.replies.pop(0) if self.replies else ToolReply("ok")


# --- Anthropic --------------------------------------------------------------------------------


class _Messages:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        # The messages list grows in place between requests: keep a copy of what was sent.
        self.calls.append({**kwargs, "messages": json.loads(json.dumps(kwargs["messages"]))})
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class _AnthropicClient:
    def __init__(self, responses: list[Any]) -> None:
        self.messages = _Messages(responses)
        self.beta = SimpleNamespace(messages=self.messages)


class _Block(SimpleNamespace):
    def to_dict(self) -> dict[str, Any]:
        return dict(vars(self))


def _message(content: list[Any], stop: str) -> Any:
    return SimpleNamespace(
        content=content,
        stop_reason=stop,
        model="claude-opus-5-5",
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=100,
            cache_read_input_tokens=500,
            cache_creation_input_tokens=0,
            server_tool_use=None,
        ),
    )


def _anthropic(responses: list[Any]) -> tuple[AnthropicProvider, _Messages]:
    provider = AnthropicProvider("k")
    client = _AnthropicClient(responses)
    provider._client = client  # type: ignore[assignment]
    return provider, client.messages


THINKING = _Block(type="thinking", thinking="", signature="sig_1")


def _use(number: int, limit: int = 5) -> _Block:
    return _Block(
        type="tool_use", id=f"toolu_{number}", name="read_channel", input={"limit": limit}
    )


async def test_anthropic_tool_loop_sends_each_turn_back_unchanged() -> None:
    first = _message([THINKING, _Block(type="text", text="読みます"), _use(1)], "tool_use")
    final = _message([_Block(type="text", text="まとめです")], "end_turn")
    provider, messages = _anthropic([first, final])
    tools = _Tools([ToolReply("見つかりません", is_error=True)])

    result = await provider.run_agent(_request("claude-opus-5-5"), tools)

    assert tools.calls == [ToolCall(id="toolu_1", name="read_channel", arguments={"limit": 5})]
    one, two = messages.calls
    assert one["tools"] == [
        {"name": "read_channel", "description": "Read a channel", "input_schema": TOOL.schema}
    ]
    assert one["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert one["output_config"] == {"effort": "medium"} and one["max_tokens"] == 4000
    assert one["messages"] == [{"role": "user", "content": "頼むこと"}]
    # The thinking block and the text go back as they came, then the tool result.
    assert two["messages"][1] == {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig_1"},
            {"type": "text", "text": "読みます"},
            {"type": "tool_use", "id": "toolu_1", "name": "read_channel", "input": {"limit": 5}},
        ],
    }
    assert two["messages"][2] == {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_1",
                "content": "見つかりません",
                "is_error": True,
            }
        ],
    }
    # Only the last turn's text is the answer; the tokens of both requests are added up.
    assert result.text == "まとめです" and result.stop_reason == "end_turn"
    assert (result.input_tokens, result.output_tokens, result.cache_read_tokens) == (
        2000,
        200,
        1000,
    )


async def test_anthropic_a_paused_turn_goes_on_in_the_same_assistant_message() -> None:
    search = _Block(type="server_tool_use", id="srv_1", name="web_search", input={"query": "q"})
    paused = _message([THINKING, search], "pause_turn")
    rest = _message([_Block(type="text", text="調べました"), _use(1)], "tool_use")
    final = _message([_Block(type="text", text="答え")], "end_turn")
    provider, messages = _anthropic([paused, rest, final])

    result = await provider.run_agent(_request("claude-opus-5-5", web_search=True), _Tools())

    one, two, three = messages.calls
    assert any(t.get("name") == "web_search" for t in one["tools"])
    # After the pause: the paused assistant message is sent back, with no user message after it.
    assert [m["role"] for m in two["messages"]] == ["user", "assistant"]
    # The rest of the turn joins the same assistant message; then the tool result.
    assert [m["role"] for m in three["messages"]] == ["user", "assistant", "user"]
    assert [b["type"] for b in three["messages"][1]["content"]] == [
        "thinking",
        "server_tool_use",
        "text",
        "tool_use",
    ]
    assert result.text == "答え" and result.input_tokens == 3000


async def test_anthropic_running_out_of_steps() -> None:
    provider, messages = _anthropic([_message([_use(1)], "tool_use")] * 2)
    tools = _Tools()

    result = await provider.run_agent(_request("claude-opus-5-5", max_steps=2), tools)

    # The note goes with the results the last request reads; the last request's own tool calls
    # are not run (nothing would read them).
    assert len(tools.calls) == 1 and len(messages.calls) == 2
    assert messages.calls[1]["messages"][2]["content"][0]["content"] == "ok" + LAST_STEP_NOTE
    assert result.stop_reason == "tool_use" and result.input_tokens == 2000


async def test_anthropic_a_failure_mid_loop_keeps_the_billed_usage() -> None:
    failure = anthropic.InternalServerError(
        "down",
        response=httpx2.Response(500, request=httpx2.Request("POST", "https://api.anthropic.com")),
        body=None,
    )
    provider, _ = _anthropic([_message([_use(1)], "tool_use"), failure])

    with pytest.raises(LlmError) as raised:
        await provider.run_agent(_request("claude-opus-5-5"), _Tools())

    assert raised.value.retryable is True
    assert raised.value.usage is not None and raised.value.usage.input_tokens == 1000


# --- OpenAI -----------------------------------------------------------------------------------


class _Responses:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _OpenAIClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.responses = _Responses(outcomes)


USAGE = {
    "input_tokens": 1500,
    "input_tokens_details": {"cached_tokens": 1000},
    "output_tokens": 300,
    "output_tokens_details": {"reasoning_tokens": 200},
    "total_tokens": 1800,
}


def _reasoning(number: int) -> dict[str, Any]:
    return {"type": "reasoning", "id": f"rs_{number}", "summary": [], "encrypted_content": "enc"}


def _call(number: int, arguments: str = '{"limit": 5}') -> dict[str, Any]:
    return {
        "type": "function_call",
        "id": f"fc_{number}",
        "call_id": f"call_{number}",
        "name": "read_channel",
        "arguments": arguments,
        "status": "completed",
    }


def _said(text: str) -> dict[str, Any]:
    return {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def _response(output: list[dict[str, Any]]) -> Response:
    return Response.construct(
        id="resp_1",
        object="response",
        model="gpt-6.1-sol-2026-09-30",
        status="completed",
        output=output,
        usage=USAGE,
    )


async def test_openai_tool_loop_passes_the_items_back() -> None:
    client = _OpenAIClient(
        [
            _response([_reasoning(1), _call(1), _call(2, "not json")]),
            _response([_reasoning(2), _said("まとめです")]),
        ]
    )
    tools = _Tools()

    result = await OpenAIProvider("k", client=client).run_agent(_request("gpt-6.1-sol"), tools)

    one, two = client.responses.calls
    assert one["store"] is False and one["include"] == ["reasoning.encrypted_content"]
    assert one["tools"] == [
        {
            "type": "function",
            "name": "read_channel",
            "description": "Read a channel",
            "parameters": TOOL.schema,
            "strict": False,
        }
    ]
    assert one["max_output_tokens"] == 4000 + OPENAI_REASONING_ROOM
    # The arguments that were not JSON never reached the tool; the model is told so.
    assert tools.calls == [ToolCall(id="call_1", name="read_channel", arguments={"limit": 5})]
    sent = two["input"]
    assert sent[0] == {"role": "user", "content": "頼むこと"}
    assert sent[1] == _reasoning(1)
    assert sent[2]["call_id"] == "call_1" and sent[3]["call_id"] == "call_2"
    assert sent[4] == {"type": "function_call_output", "call_id": "call_1", "output": "ok"}
    assert sent[5]["call_id"] == "call_2" and "not a JSON object" in sent[5]["output"]
    assert result.text == "まとめです" and result.stop_reason == "end_turn"
    # Cached tokens are kept apart from the rest of the input, for both requests.
    assert (result.input_tokens, result.cache_read_tokens, result.output_tokens) == (
        1000,
        2000,
        600,
    )


async def test_openai_running_out_of_steps() -> None:
    client = _OpenAIClient([_response([_call(1)]), _response([_call(2)])])
    tools = _Tools()

    result = await OpenAIProvider("k", client=client).run_agent(
        _request("gpt-6.1-sol", max_steps=2), tools
    )

    assert len(tools.calls) == 1
    assert client.responses.calls[1]["input"][-1]["output"] == "ok" + LAST_STEP_NOTE
    assert result.stop_reason == "tool_use" and result.input_tokens == 1000


async def test_openai_a_failure_mid_loop_keeps_the_billed_usage() -> None:
    failure = openai.APIConnectionError(request=httpx2.Request("POST", "https://api.openai.com"))
    client = _OpenAIClient([_response([_call(1)]), failure])

    with pytest.raises(LlmError) as raised:
        await OpenAIProvider("k", client=client).run_agent(_request("gpt-6.1-sol"), _Tools())

    assert raised.value.retryable is True
    assert raised.value.usage is not None and raised.value.usage.output_tokens == 300
