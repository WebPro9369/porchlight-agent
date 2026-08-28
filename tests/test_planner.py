import pytest

from conftest import ScriptedModel, call
from porchlight.agent import Agent
from porchlight.planner import is_compound, spot

MESSAGE = "I work at the Texas Capitol. Which 3 bed is best for me? Also tell me today's mortgage rates."


def steps(*pairs):
    return call("make_plan", steps=[{"goal": goal, "tool": tool} for goal, tool in pairs])


# Clearly two requests, but none that the rules know.
VAGUE = "Tell me about PL-110 and PL-102. Then check what else is out there and compare it all."
PLAN = steps(("describe the first", "show_home"), ("compare everything", "compare_homes"))
PLACE, RANK = call("add_place", name="Work", where="Texas Capitol"), call("rank_homes", beds_min=3)


def play(desk, *replies, message=MESSAGE):
    model = ScriptedModel(*replies)
    events = list(Agent(model).turn(desk, message, []))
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
    turn, events, _ = play(desk, PLACE, RANK, call("mortgage_rates"), "The top home costs least.")
    ticks = [sum(s["done"] for s in value) for kind, value in events if kind == "plan"]
    assert ticks == [0, 1, 2, 3]
    assert all(s["done"] for s in turn.plan)


def test_a_forgotten_step_is_sent_back(desk):
    turn, _, model = play(
        desk, PLACE, RANK, "The top home is best.", call("mortgage_rates"), "Done, and rates are shown."
    )
    assert "Check mortgage rates" in model.seen[3][-1]["content"]
    assert all(s["done"] for s in turn.plan)


def test_a_step_never_done_is_admitted(desk):
    turn, _, _ = play(desk, PLACE, RANK, "The top home is best.", "The top home is best.")
    assert turn.text.endswith("I didn't get to this: check mortgage rates.")


def test_the_model_plans_what_rules_cannot(desk):
    show, compare = call("show_home", home="PL-110"), call("compare_homes", homes=["PL-110", "PL-102"])
    turn, events, _ = play(desk, PLAN, show, compare, "They differ in price.", message=VAGUE)
    assert [s["goal"] for s in turn.plan] == ["Describe the first", "Compare everything"]
    assert all(s["done"] for s in turn.plan)


def test_a_useless_plan_is_ignored(desk):
    show = call("show_home", home="PL-110")
    turn, events, _ = play(desk, steps(("fly", "fly_away")), show, "It has a yard.", message=VAGUE)
    assert turn.plan == [] and "plan" not in [kind for kind, _ in events]


def test_trace_records_every_step(desk):
    turn, _, _ = play(desk, PLACE, RANK, call("mortgage_rates"), "It costs $9,999,999.", "The top home costs least.")
    summary = turn.trace.summary()
    assert (summary["model_calls"], summary["tool_calls"], summary["drafts_held_back"]) == (5, 3, 1)
    held = next(s for s in turn.trace.spans if s.get("draft"))
    assert "9,999,999" in held["draft"] and held["problems"]


@pytest.mark.parametrize(
    ("message", "tools"),
    [
        ("I work at the Texas Capitol. Which 3-bed home under $650,000 is best for me?", ["add_place", "rank_homes"]),
        (
            "I work downtown and my partner Sam works at Dell in Round Rock. Which home suits us both?",
            ["add_place", "add_place", "rank_homes"],
        ),
        (
            "Save PL-110, show me similar homes and tell me which parks are near it.",
            ["save_home", "similar_homes", "nearby"],
        ),
        ("What are rates today? And what does PL-110 cost per month?", ["monthly_cost", "mortgage_rates"]),
        ("A pool would be nice. What are the best homes under $700k?", ["set_priorities", "rank_homes"]),
    ],
)
def test_rules_spot_common_steps(message, tools):
    assert [s.tool for s in spot(message).steps] == tools


@pytest.mark.parametrize(
    "message", ["Is it better to rent or buy PL-110?", "I have $90,000 saved", "3 bed houses with a yard"]
)
def test_rules_leave_single_requests_alone(message):
    assert spot(message) is None


def test_ranking_waits_for_the_place(desk):
    early = call("rank_homes", beds_min=2)
    model = ScriptedModel(early, PLACE, early, "The top home is best.")
    turn = list(Agent(model).turn(desk, "I work at the Texas Capitol. Which home is best for me?", []))[-1][1]
    assert [t["name"] for t in turn.tools] == ["add_place", "rank_homes"]
    assert turn.blocks[-1]["settings"]["places"]


def test_a_failed_tool_does_not_count(desk):
    lost = call("add_place", name="Work", where="Atlantis")
    model = ScriptedModel(lost, RANK, RANK, "Where is that?", "Where is that?")
    turn = list(Agent(model).turn(desk, "I work at Atlantis. Which home is best for me?", []))[-1][1]
    assert not turn.plan[0]["done"] and "add where you go" in turn.text
