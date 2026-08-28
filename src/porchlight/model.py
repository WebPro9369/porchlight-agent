"""Language models. Anything with a `reply` method like these can take their place.

Conversations use one neutral form, which each class turns into its server's own:

    {"role": "system" | "user", "content": text}
    {"role": "assistant", "content": text, "calls": [Call], "raw": whatever the server sent}
    {"role": "tool", "call": id, "name": tool, "content": text}
"""

import json
import os
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Protocol

import httpx

_ids = count(1)


class ModelUnavailable(Exception):
    """The model could not be reached or gave no usable reply."""


@dataclass
class Call:
    name: str
    arguments: dict
    id: str = field(default_factory=lambda: f"call_{next(_ids)}")


@dataclass
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    raw: Any = None  # kept for servers that need their own message back unchanged

    def as_message(self) -> dict:
        return {"role": "assistant", "content": self.text, "calls": self.calls, "raw": self.raw}


class Model(Protocol):
    name: str

    def reply(self, messages: list[dict], tools: list[dict], may_call: bool = True) -> Reply: ...


def _arguments(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _plain(text: str | None) -> str:
    """Drops the reasoning that some open models leave in their text."""
    return (text or "").split("</think>")[-1].strip()


class _Server:
    def __init__(self, name: str, url: str, headers: dict[str, str] | None = None, timeout: float = 180):
        self.name = name
        self._http = httpx.Client(base_url=url, headers=headers, timeout=httpx.Timeout(timeout, connect=5))

    def _post(self, path: str, body: dict) -> dict:
        try:
            answer = self._http.post(path, json=body)
            answer.raise_for_status()
            return answer.json()
        except httpx.HTTPStatusError as error:
            detail = error.response.text[:300]
            raise ModelUnavailable(f"{error.response.status_code} from {error.request.url.host}: {detail}") from error
        except (httpx.HTTPError, ValueError) as error:
            raise ModelUnavailable(str(error) or type(error).__name__) from error


class OllamaModel(_Server):
    """Ollama's own API, which is the only one of its APIs that can turn thinking off and set the context size."""

    def reply(self, messages: list[dict], tools: list[dict], may_call: bool = True) -> Reply:
        answer = self._post("/api/chat", {
            "model": self.name,
            "messages": [self._message(m) for m in messages],
            "tools": tools if may_call else [],
            "stream": False,
            "think": False,
            "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 7, "num_ctx": 16384, "num_predict": 700},
        })  # fmt: skip
        message = answer.get("message") or {}
        calls = [
            Call(c["function"]["name"], _arguments(c["function"].get("arguments")))
            for c in message.get("tool_calls") or []
        ]
        return Reply(
            _plain(message.get("content")), calls, answer.get("prompt_eval_count", 0), answer.get("eval_count", 0)
        )

    @staticmethod
    def _message(m: dict) -> dict:
        if m["role"] == "tool":
            return {"role": "tool", "tool_name": m["name"], "content": m["content"]}
        out = {"role": m["role"], "content": m["content"]}
        if m.get("calls"):
            out["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}} for c in m["calls"]]
        return out


class OpenAICompatibleModel(_Server):
    """Any server with an OpenAI-style /chat/completions, such as vLLM, LM Studio or a hosted one."""

    def __init__(self, name: str, url: str, key: str = "", timeout: float = 180):
        super().__init__(name, url, {"Authorization": f"Bearer {key}"} if key else None, timeout)

    def reply(self, messages: list[dict], tools: list[dict], may_call: bool = True) -> Reply:
        body = {"model": self.name, "messages": [self._message(m) for m in messages]}
        if tools:
            body |= {"tools": tools, "tool_choice": "auto" if may_call else "none"}
        answer = self._post("/chat/completions", body)
        try:
            message = answer["choices"][0]["message"]
        except (KeyError, IndexError) as error:
            raise ModelUnavailable("The server sent a reply without a message.") from error
        calls = [Call(c["function"]["name"], _arguments(c["function"].get("arguments")), c["id"])
                 for c in message.get("tool_calls") or []]  # fmt: skip
        usage = answer.get("usage") or {}
        return Reply(
            _plain(message.get("content")), calls, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        )

    @staticmethod
    def _message(m: dict) -> dict:
        if m["role"] == "tool":
            return {"role": "tool", "tool_call_id": m["call"], "content": m["content"]}
        out = {"role": m["role"], "content": m["content"]}
        if m.get("calls"):
            out["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                                 for c in m["calls"]]  # fmt: skip
        return out


class AnthropicModel(_Server):
    """The Claude API."""

    VERSION = "2026-10-21"

    def __init__(self, name: str, key: str, url: str = "https://api.anthropic.com", timeout: float = 180):
        super().__init__(name, url, {"x-api-key": key, "anthropic-version": self.VERSION}, timeout)

    def reply(self, messages: list[dict], tools: list[dict], may_call: bool = True) -> Reply:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        body = {
            "model": self.name,
            "max_tokens": 4096,
            # Marking the end of the system prompt also caches the tools, which come before it.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": self._messages(messages),
        }
        if tools:
            body["tools"] = [{"name": t["function"]["name"], "description": t["function"]["description"],
                              "input_schema": t["function"]["parameters"]} for t in tools]  # fmt: skip
            body["tool_choice"] = {"type": "auto" if may_call else "none"}
        answer = self._post("/v1/messages", body)
        content = answer.get("content") or []
        text = "".join(part["text"] for part in content if part["type"] == "text")
        calls = [Call(p["name"], _arguments(p["input"]), p["id"]) for p in content if p["type"] == "tool_use"]
        usage = answer.get("usage") or {}
        read = sum(
            usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        return Reply(_plain(text), calls, read, usage.get("output_tokens", 0), content)

    @staticmethod
    def _messages(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "system":
                continue
            if m["role"] == "tool":
                result = {"type": "tool_result", "tool_use_id": m["call"], "content": m["content"]}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(result)  # Results of one reply's calls go back together.
                else:
                    out.append({"role": "user", "content": [result]})
            else:
                # Claude's own content goes back unchanged: it can hold thinking that the next step needs.
                out.append({"role": m["role"], "content": m.get("raw") or m["content"]})
        return out


DEFAULT_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


def connect(provider: str, name: str, url: str = "") -> Model:
    """The model to use. Keys come from the environment and are never stored."""
    if provider not in DEFAULT_URLS:
        raise ValueError(f"PORCHLIGHT_PROVIDER must be one of {', '.join(DEFAULT_URLS)}, not {provider!r}.")
    url = url or DEFAULT_URLS[provider]
    if provider == "ollama":
        return OllamaModel(name or "qwen3:8b", url)
    if not name:
        raise ValueError(f"Set PORCHLIGHT_MODEL to the model to use with {provider}.")
    if provider == "openai":
        return OpenAICompatibleModel(name, url, os.environ.get("OPENAI_API_KEY", ""))
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key and url == DEFAULT_URLS["anthropic"]:
        raise ValueError("Set ANTHROPIC_API_KEY to use Claude.")
    return AnthropicModel(name, key, url)
