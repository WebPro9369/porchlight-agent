"""The language model. Anything with a `reply` method like this one can take its place."""

import json
from dataclasses import dataclass, field
from typing import Protocol

import httpx


class ModelUnavailable(Exception):
    """The model could not be reached or gave no usable reply."""


@dataclass
class Call:
    name: str
    arguments: dict


@dataclass
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)


class Model(Protocol):
    def reply(self, messages: list[dict], tools: list[dict]) -> Reply: ...


class OllamaModel:
    """A model served by Ollama on this machine."""

    def __init__(self, name: str = "qwen3:8b", url: str = "http://127.0.0.1:11434", timeout: float = 180):
        self.name = name
        self._http = httpx.Client(base_url=url, timeout=httpx.Timeout(timeout, connect=3))

    def reply(self, messages: list[dict], tools: list[dict]) -> Reply:
        body = {
            "model": self.name,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "think": False,
            "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 7, "num_ctx": 16384, "num_predict": 700},
        }
        try:
            answer = self._http.post("/api/chat", json=body)
            answer.raise_for_status()
            message = answer.json()["message"]
        except (httpx.HTTPError, KeyError, ValueError) as error:
            raise ModelUnavailable(str(error)) from error
        calls = []
        for call in message.get("tool_calls") or []:
            arguments = call["function"].get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {}
            calls.append(Call(call["function"]["name"], arguments))
        return Reply((message.get("content") or "").split("</think>")[-1].strip(), calls)
