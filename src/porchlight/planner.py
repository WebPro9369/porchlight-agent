"""Split a message that asks for several things into steps, and keep track of them.

Small models tend to answer the first part of a long request and forget the rest. For such messages the model first lists
the steps, the loop ticks them off as tools run, and an answer isn't accepted while a step is still open.
"""

import re
from dataclasses import dataclass, field

from .model import Model, Reply

MOST = 6

_JOINS = re.compile(
    r"\b(?:and then|then|also|as well as|plus|after that|and (?:show|tell|find|compare|save|check|what|how|which|is|are|do|can))\b",
    re.I,
)
_ASKS = re.compile(
    r"\b(?:show|find|compare|rank|save|tell|check|list|look|what|how|which|where|work out|calculate|estimate)\b", re.I
)

# Tools that also cover what another one does.
_COVERS = {
    "find_homes": {"rank_homes"},
    "show_home": {"monthly_cost", "compare_homes"},
    "monthly_cost": {"show_home"},
    "compare_homes": {"rank_homes"},
}

PROMPT = """Split the user's message into the steps an assistant must do, in order. Use one step for each separate thing they
asked for or told you. Don't add steps they didn't ask for. A place they go regularly is an add_place step. Things they would
like but don't need are a set_priorities step. Asking which home is best is one rank_homes step, with no find_homes before it.

Call make_plan once."""


@dataclass
class Step:
    goal: str
    tool: str
    done: bool = False

    def as_dict(self) -> dict:
        return {"goal": self.goal, "done": self.done}


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)

    def tick(self, tool: str) -> bool:
        """Mark the first open step that this tool settles."""
        for step in self.steps:
            if not step.done and (step.tool == tool or tool in _COVERS.get(step.tool, ())):
                step.done = True
                return True
        return False

    def open(self) -> list[Step]:
        return [step for step in self.steps if not step.done]

    def as_list(self) -> list[dict]:
        return [step.as_dict() for step in self.steps]


def is_compound(message: str) -> bool:
    """Whether a message is worth a planning call. Most aren't."""
    asks = len(_ASKS.findall(message))
    sentences = len([s for s in re.split(r"[.?!;]\s+", message.strip()) if len(s.split()) > 2])
    return asks >= 2 and (sentences >= 3 or (sentences >= 2 and asks >= 3) or bool(_JOINS.search(message)))


def spec(tools: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": "make_plan",
            "description": "Record the steps.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "goal": {
                                    "type": "string",
                                    "description": "the step in under 10 words, starting with a verb",
                                },
                                "tool": {"type": "string", "enum": tools},
                            },
                            "required": ["goal", "tool"],
                        },
                    }
                },
                "required": ["steps"],
            },
        },
    }


def make_plan(model: Model, message: str, situation: str, tools: dict[str, str]) -> tuple[Plan | None, Reply]:
    """A plan of at least two steps, or None when the message turns out to need no plan."""
    listing = "\n".join(f"- {name}: {about}" for name, about in tools.items())
    reply = model.reply(
        [
            {"role": "system", "content": f"{PROMPT}\n\nTools:\n{listing}"},
            {"role": "user", "content": f"<situation>\n{situation}\n</situation>\n\n{message}"},
        ],
        [spec(list(tools))],
    )
    raw = next((c.arguments.get("steps") for c in reply.calls if c.name == "make_plan"), None)
    steps, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or item.get("tool") not in tools:
            continue
        goal = re.sub(r"[*_`#\n]+", " ", str(item.get("goal", ""))).strip().rstrip(".")[:80]
        if goal and goal.lower() not in seen:
            seen.add(goal.lower())
            steps.append(Step(goal[0].upper() + goal[1:], item["tool"]))
    return (Plan(steps[:MOST]) if len(steps) >= 2 else None), reply
