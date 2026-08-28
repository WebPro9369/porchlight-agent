import json

import httpx
import pytest

from porchlight.model import AnthropicModel, Call, ModelUnavailable, OllamaModel, OpenAICompatibleModel, connect
from porchlight.tools import specs

CONVERSATION = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "rates and parks?"},
    {"role": "assistant", "content": "ok", "calls": [Call("mortgage_rates", {}, "a1"), Call("nearby", {"kind": "park"}, "a2")], "raw": [
        {"type": "tool_use", "id": "a1", "name": "mortgage_rates", "input": {}},
        {"type": "tool_use", "id": "a2", "name": "nearby", "input": {"kind": "park"}},
    ]},
    {"role": "tool", "call": "a1", "name": "mortgage_rates", "content": "7.21%"},
    {"role": "tool", "call": "a2", "name": "nearby", "content": "Zilker"},
]  # fmt: skip


def answering(model, reply, status=200):
    """Replace the network with one fixed reply, and keep what was sent."""
    sent = {}

    def handle(request):
        sent.update(body=json.loads(request.content), path=request.url.path, headers=request.headers)
        return httpx.Response(status, json=reply)

    model._http = httpx.Client(
        base_url=model._http.base_url, headers=model._http.headers, transport=httpx.MockTransport(handle)
    )
    return sent


def test_ollama():
    model = OllamaModel("m", "http://x")
    sent = answering(model, {"message": {"content": "<think>hm</think> Hi", "tool_calls": [{"function": {"name": "nearby", "arguments": {"kind": "park"}}}]}, "prompt_eval_count": 9, "eval_count": 2})  # fmt: skip
    reply = model.reply(CONVERSATION, specs())
    assert (reply.text, reply.calls[0].name, reply.calls[0].arguments, reply.tokens_in) == (
        "Hi",
        "nearby",
        {"kind": "park"},
        9,
    )
    assert sent["body"]["messages"][2]["tool_calls"][1]["function"] == {"name": "nearby", "arguments": {"kind": "park"}}
    assert sent["body"]["messages"][3] == {"role": "tool", "tool_name": "mortgage_rates", "content": "7.21%"}


def test_openai_compatible():
    model = OpenAICompatibleModel("m", "http://x/v1", "secret")
    call = {"id": "c9", "type": "function", "function": {"name": "nearby", "arguments": '{"kind": "park"}'}}
    sent = answering(model, {"choices": [{"message": {"content": None, "tool_calls": [call]}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}})  # fmt: skip
    reply = model.reply(CONVERSATION, specs(), may_call=False)
    assert (reply.calls[0].id, reply.calls[0].arguments) == ("c9", {"kind": "park"})
    assert sent["path"] == "/v1/chat/completions" and sent["headers"]["authorization"] == "Bearer secret"
    assert sent["body"]["tool_choice"] == "none"
    assert sent["body"]["messages"][3]["tool_call_id"] == "a1"


def test_anthropic():
    model = AnthropicModel("m", "secret", "http://x")
    content = [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "Hi"},
               {"type": "tool_use", "id": "t1", "name": "nearby", "input": {"kind": "park"}}]  # fmt: skip
    sent = answering(
        model, {"content": content, "usage": {"input_tokens": 3, "cache_read_input_tokens": 7, "output_tokens": 1}}
    )
    reply = model.reply(CONVERSATION, specs())
    body = sent["body"]
    assert (reply.text, reply.calls[0].id, reply.tokens_in) == ("Hi", "t1", 10)
    assert reply.as_message()["raw"] == content
    assert "temperature" not in body and body["system"][0]["text"] == "Be brief."
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert [r["tool_use_id"] for r in body["messages"][-1]["content"]] == ["a1", "a2"]
    again = model._messages([*CONVERSATION[:2], reply.as_message()])
    assert again[-1]["content"] == content


@pytest.mark.parametrize("status", [401, 429, 500])
def test_server_errors_become_one_kind(status):
    model = OllamaModel("m", "http://x")
    answering(model, {"error": "no"}, status)
    with pytest.raises(ModelUnavailable, match=str(status)):
        model.reply(CONVERSATION, [])


def test_connect_checks_settings(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert connect("ollama", "").name == "qwen3:8b"
    for provider, name in (("other", "m"), ("openai", ""), ("anthropic", "m")):
        with pytest.raises(ValueError):
            connect(provider, name)
