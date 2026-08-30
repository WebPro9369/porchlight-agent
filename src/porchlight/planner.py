"""Split a message that asks for several things into steps, and keep track of them.

Small models tend to answer the first part of a long request and forget the rest. So the steps are listed first, the loop
ticks them off as tools run, and an answer isn't accepted while a step is still open. Common requests are spotted by rules,
which cost nothing. When a message clearly asks for several things and the rules can't tell what, the model lists the steps.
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

_PARTNER = r"\bmy (?:wife|husband|partner|girlfriend|boyfriend|spouse|fianc[eé]e?)\b(?: [A-Z][a-z]+)?"
_GOES = r"(?:works?|commutes?|studies|study|goes|go|drives?)"

# What common words ask for. The order is the order the steps should run in.
_SPOTS: list[tuple[str, str, str]] = [
    (rf"\bI (?:\w+ )?{_GOES}\b (?:at|to|in|near|from|downtown)\b", "Add where you go", "add_place"),
    (rf"{_PARTNER} (?:\w+ )?{_GOES}\b", "Add where your partner goes", "add_place"),
    (r"\b(?:would be nice|nice to have|don't need (?:it|them)|would love|bonus)\b", "Note what you'd like", "set_priorities"),
    (r"\b(?:rather have|prefer|like) PL-\d+ (?:\w+ )*?(?:than|over|to) PL-\d+", "Learn from your choice", "prefer_home"),
    (r"\bsave (?:PL-\d+|it|this|that|the (?:first|second|third|top))\b", "Save the home", "save_home"),
    (r"\b(?:best|suits? (?:us|me)|should (?:I|we) (?:buy|rent|pick|choose))\b(?!.{0,15}\brent or buy)", "Rank the homes", "rank_homes"),
    (r"\b(?:find|show me|show|looking for)\b(?! (?:me )?similar)[^.?!]*\b(?:homes?|houses?|condos?|townhouses?|apartments?|rentals?|beds?|bedrooms?)\b", "Find homes", "find_homes"),
    (r"\bsimilar\b", "Find similar homes", "similar_homes"),
    (r"\b(?:rent(?:ing)? or buy(?:ing)?|buy(?:ing)? or rent(?:ing)?|(?:beats?|compared (?:with|to)) renting)\b", "Compare renting with buying", "rent_or_buy"),
    (r"\bworth to (?:me|us)\b|\bmost (?:I|we) should (?:pay|offer|bid)\b|\b(?:how much|what) should (?:I|we) (?:offer|bid)\b|\bseller credit\b", "Work out your limit", "offer_limit"),
    (r"\b(?:plan|organi[sz]e|map out)\b.{0,30}\b(?:tour|visits?|viewings?|showings?)\b|\bwhat (?:should|do) (?:I|we) (?:check|look for|ask)\b", "Plan the visits", "plan_tour"),
    (r"\bwhere (?:do|did) we (?:dis)?agree|\b(?:show|check|open|what's on)\b.{0,15}\bshared (?:list|shortlist)\b", "Compare your votes", "shared_list"),
    (r"\b(?:make|write|create|give|put|print|download|get|want|need)\b.{0,40}\b(?:report|pdf|one[- ]pager|one page)\b", "Write the report", "decision_report"),
    (r"\bmonthly (?:cost|payment)|\bcost (?:me |us )?(?:a|per|each|every) month", "Work out the monthly cost", "monthly_cost"),
    (r"\bafford\b", "Work out what you can afford", "affordability"),
    (r"\b(?:mortgage|interest) rates?\b|\brates (?:today|now|are)\b|\b(?:today's|current) rates?\b|\bwhat (?:are|is) (?:the )?rates?\b", "Check mortgage rates", "mortgage_rates"),
    (r"\b(?:how (?:long|far)|drive time|travel time)\b", "Check the drive", "travel_times"),
    (r"\b(?:parks?|schools?|groceries|grocery stores?|supermarkets?|cafes?|restaurants?|libraries)\b[^.?!]{0,30}\b(?:near|nearby|around|close)\b|\bwhat's near(?:by)?\b", "Look at what's nearby", "nearby"),
    (r"\bprices in\b|\bcompare (?:the )?(?:areas?|neighbou?rhoods?)\b", "Look at area prices", "area_facts"),
]  # fmt: skip

# Steps that change how homes are ranked, so they come before any ranking.
FIRST = {"add_place", "set_priorities", "prefer_home"}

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

    def before(self, tool: str) -> list[Step]:
        """Open steps that must come before this tool."""
        if tool in ("plan_tour", "decision_report"):  # A home saved in the same message belongs in it.
            return [s for s in self.open() if s.tool in {*FIRST, "save_home"}]
        return (
            [s for s in self.open() if s.tool in FIRST]
            if tool in ("rank_homes", "compare_homes", "offer_limit")
            else []
        )

    def open(self) -> list[Step]:
        return [step for step in self.steps if not step.done]

    def as_list(self) -> list[dict]:
        return [step.as_dict() for step in self.steps]


def spot(message: str) -> Plan | None:
    """The steps that rules can see, when there are at least two."""
    text = message.replace("\u2019", "'")
    steps = [Step(goal, tool) for pattern, goal, tool in _SPOTS if re.search(pattern, text, re.I)]
    if any(s.tool == "rank_homes" for s in steps):
        steps = [s for s in steps if s.tool != "find_homes"]
    return Plan(steps[:MOST]) if len(steps) >= 2 else None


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
