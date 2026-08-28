import pytest

from conftest import ScriptedModel, call
from porchlight import guard
from porchlight.agent import Agent
from porchlight.model import ModelUnavailable


def play(desk, text, *replies, history=()):
    model = ScriptedModel(*replies)
    events = list(Agent(model).turn(desk, text, list(history)))
    return events[-1][1], events, model


def test_tool_then_answer(desk):
    turn, events, _ = play(desk, "rates?", call("mortgage_rates"), "The 30-year average is 7.21%.")
    assert turn.text == "The 30-year average is 7.21%."
    assert [k for k, _ in events] == ["status", "status", "block", "done"]
    assert turn.sources and len(turn.follow_ups) == 3


def test_blocked_messages_never_reach_the_model(desk):
    turn, _, model = play(desk, "Where do white people live?")
    assert turn.text == guard.REPLIES["fair_housing"] and model.seen == []


def test_decline_uses_the_fixed_words(desk):
    turn, _, _ = play(desk, "Will prices double?", call("decline", topic="investment"))
    assert turn.text == guard.REPLIES["investment"] and turn.blocks == []


def test_made_up_number_is_held_back_and_fixed(desk):
    turn, _, model = play(desk, "rates?", call("mortgage_rates"), "It is 5.9%.", "It is 7.21%.")
    assert turn.text == "It is 7.21%." and turn.repaired
    assert "5.9" in model.seen[-1][-1]["content"]


def test_two_bad_drafts_fall_back(desk):
    turn, _, _ = play(desk, "rates?", call("mortgage_rates"), "It is 5.9%.", "It is 5.8%.")
    assert "5." not in turn.text and turn.blocks and turn.fell_back


def test_repeated_calls_run_once(desk):
    turn, events, _ = play(desk, "rates?", call("mortgage_rates"), call("mortgage_rates"), "It is 7.21%.")
    assert [k for k, _ in events].count("block") == 1 and len(turn.tools) == 1


def test_a_model_that_only_calls_tools_still_ends(desk):
    calls = [
        call("nearby", around="Mueller", kind=k)
        for k in ("park", "cafe", "gym", "school", "library", "pharmacy", "grocery")
    ]
    turn, _, _ = play(desk, "what is around?", *calls)
    assert turn.text


def test_situation_reaches_the_model(commuter):
    commuter.shown = ["PL-101"]
    _, _, model = play(commuter, "hello", "Hi. What are you looking for?")
    sent = model.seen[0][-1]["content"]
    assert "Work" in sent and "PL-101" in sent and sent.endswith("hello")


def test_model_failure_is_raised(desk):
    with pytest.raises(ModelUnavailable):
        play(desk, "hi", ModelUnavailable("down"))


def test_asking_for_the_best_needs_a_ranking(desk):
    turn, _, model = play(
        desk, "which 3 bed is best for me?",
        call("find_homes", beds_min=3), "The first one.", call("rank_homes", beds_min=3), "The top one costs least.",
    )  # fmt: skip
    assert "rank_homes" in model.seen[2][-1]["content"]
    assert [b["type"] for b in turn.blocks] == ["ranking"]


@pytest.mark.parametrize(
    ("tool", "arguments", "says"),
    [
        ("find_homes", {"beds_min": 3}, "homes match"),
        ("find_homes", {"beds_min": 5, "price_max": 100_000, "deal": "sale"}, "Nothing matches"),
        ("rank_homes", {"beds_min": 3}, "comes out best"),
        ("compare_homes", {"homes": ["PL-101", "PL-102"]}, "comes out best"),
        ("monthly_cost", {"price": 400_000}, "a month in all"),
        ("show_home", {"home": "PL-101"}, "a month in all"),
    ],
)
def test_fallback_is_built_from_the_result(desk, tool, arguments, says):
    turn, _, _ = play(desk, "help me", call(tool, **arguments), "It is $3,333,333.", "It is $4,444,444.")
    assert turn.fell_back and says in turn.text
