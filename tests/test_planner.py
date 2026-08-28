import pytest

from conftest import ScriptedModel, call
from porchlight.agent import Agent
from porchlight.planner import is_compound

MESSAGE = "I work at the Texas Capitol. Which 3 bed is best for me? Also tell me today's mortgage rates."


def steps(*pairs):
    return call("make_plan", steps=[{"goal": goal, "tool": tool} for goal, tool in pairs])


PLAN = steps(
    ("add your work", "add_place"), ("find the best 3-bed", "rank_homes"), ("check mortgage rates", "mortgage_rates")
)
PLACE, RANK = call("add_place", name="Work", where="Texas Capitol"), call("rank_homes", beds_min=3)


def play(desk, *replies):
    model = ScriptedModel(*replies)
    events = list(Agent(model).turn(desk, MESSAGE, []))
    return events[-1][1], events, model


@pytest.mark.parametrize(
    ("message", "compound"),
    [
        (MESSAGE, True),
        ("Find 2-bed condos and then compare the first two", True),
        ("Save PL-101, and show me similar homes", True),
        ("3 bed houses under $600k with a yard and a garage", False),
        ("What are mortgage rates?", False),
        ("I like the first one more than the second", False),
    ],
)
def test_only_compound_messages_are_planned(message, compound):
    assert is_compound(message) is compound


def test_steps_are_ticked_off(desk):
    turn, events, _ = play(desk, PLAN, PLACE, RANK, call("mortgage_rates"), "The top home costs least.")
    ticks = [sum(s["done"] for s in value) for kind, value in events if kind == "plan"]
    assert ticks == [0, 1, 2, 3]
    assert all(s["done"] for s in turn.plan)


def test_a_forgotten_step_is_sent_back(desk):
    turn, _, model = play(
        desk, PLAN, PLACE, RANK, "The top home is best.", call("mortgage_rates"), "Done, and rates are shown."
    )
    assert "Check mortgage rates" in model.seen[4][-1]["content"]
    assert all(s["done"] for s in turn.plan)


def test_a_step_never_done_is_admitted(desk):
    turn, _, _ = play(desk, PLAN, PLACE, RANK, "The top home is best.", "The top home is best.")
    assert turn.text.endswith("I didn't get to this: check mortgage rates.")


def test_a_useless_plan_is_ignored(desk):
    turn, events, _ = play(desk, steps(("fly", "fly_away")), PLACE, RANK, "The top home is best.")
    assert turn.plan == [] and "plan" not in [k for k, _ in events]


def test_trace_records_every_step(desk):
    turn, _, _ = play(
        desk, PLAN, PLACE, RANK, call("mortgage_rates"), "It costs $9,999,999.", "The top home costs least."
    )
    summary = turn.trace.summary()
    assert (summary["model_calls"], summary["tool_calls"], summary["drafts_held_back"]) == (6, 3, 1)
    held = next(s for s in turn.trace.spans if s.get("draft"))
    assert "9,999,999" in held["draft"] and held["problems"]
