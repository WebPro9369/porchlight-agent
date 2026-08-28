"""A record of how one answer was made: each model call, tool and check, with how long it took."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Trace:
    spans: list[dict] = field(default_factory=list)
    _started: float = field(default_factory=time.monotonic)

    @contextmanager
    def span(self, kind: str, name: str) -> Iterator[dict]:
        """Times a step. The caller may add details to the dictionary it gets."""
        started = time.monotonic()
        entry = {"kind": kind, "name": name, "at_ms": round((started - self._started) * 1000)}
        try:
            yield entry
        finally:
            entry["ms"] = round((time.monotonic() - started) * 1000)
            self.spans.append(entry)

    def summary(self) -> dict:
        models = [s for s in self.spans if s["kind"] == "model"]
        return {
            "ms": round((time.monotonic() - self._started) * 1000),
            "model_ms": sum(s["ms"] for s in models),
            "model_calls": len(models),
            "tool_calls": sum(s["kind"] == "tool" for s in self.spans),
            "tokens_in": sum(s.get("tokens_in", 0) for s in models),
            "tokens_out": sum(s.get("tokens_out", 0) for s in models),
            "drafts_held_back": sum(s["kind"] == "check" and bool(s.get("problems")) for s in self.spans),
        }
