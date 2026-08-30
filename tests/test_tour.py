from dataclasses import replace
from datetime import date
from itertools import permutations

import pytest
from fastapi.testclient import TestClient

from conftest import CAPITOL, ScriptedModel, call
from porchlight import guard, planner, tools, tour
from porchlight.agent import Agent
from porchlight.api import create_app
from porchlight.catalog import FEATURES
from porchlight.config import Settings
from porchlight.geo import Spot
from porchlight.store import Partner, Profile, Store
from porchlight.tools import Desk

SAVED = ["PL-101", "PL-104", "PL-110", "PL-120", "PL-133"]
START = Spot("Texas Capitol", CAPITOL.lat, CAPITOL.lon)
TODAY = date(2026, 6, 1)


@pytest.fixture
def buyer(catalog, maps):
    return Desk(catalog, maps, Profile(places=[CAPITOL], wishes=["home office"]), list(SAVED))


def ask(desk, message, **arguments):
    desk.said = desk.message = message
    return tools.run(desk, "plan_tour", arguments)


# The route
@pytest.mark.parametrize("start", [None, START])
def test_no_order_has_less_driving(catalog, start):
    homes = [catalog.find(i) for i in SAVED]
    best = tour.driving(tour.order(homes, start), start)
    assert best == min(tour.driving(list(way), start) for way in permutations(homes))


def test_times_add_up(catalog, maps):
    homes = [catalog.find(i) for i in SAVED[:3]]
    stops = tour.schedule(homes, START, 9 * 60, 40, maps)
    clock = 9 * 60
    for stop in stops:
        assert 0 <= stop.arrive - clock - stop.drive.minutes < 5 and stop.arrive % 5 == 0
        assert stop.leave == stop.arrive + 40
        clock = stop.leave
    assert tour.schedule(homes, None, 9 * 60, 40, maps)[0].arrive == 9 * 60


def test_what_does_not_fit_is_the_lowest_ranked(catalog, maps):
    ranked = [catalog.find(i) for i in SAVED]
    stops, dropped = tour.fit(ranked, None, 600, 30, 100, maps)
    assert {s.home.id for s in stops} == set(SAVED[: len(stops)]) and stops[-1].leave - 600 <= 100
    assert [h.id for h in dropped] == SAVED[len(stops) :]
    assert len(tour.fit(ranked, None, 600, 30, 10, maps)[0]) == 1, "one home always stays"
    assert len(tour.fit(catalog.homes[:9], None, 600, 30, None, maps)[0]) == tour.MOST_STOPS


@pytest.mark.parametrize(
    ("text", "minute"),
    [("9", 540), ("9:30 am", 570), ("2pm", 840), ("2", 840), ("14:00", 840), ("12 pm", 720), ("12am", 0), ("afternoon", 780),
     ("09:00:00", 540), ("whenever", None), ("25:00", None)],
)  # fmt: skip
def test_reading_times(text, minute):
    assert tour.read_time(text) == minute


def test_writing_times():
    assert [tour.clock(m) for m in (0, 545, 720, 805)] == ["12:00 am", "9:05 am", "12:00 pm", "1:25 pm"]
    assert [tour.length(m) for m in (0, 45, 60, 135)] == ["0 min", "45 min", "1 h", "2 h 15 min"]


# What to check
def words(home, missing=(), trips=()):
    return " ".join(c["text"] for c in tour.checks(home, list(missing), list(trips), TODAY))


def test_checks_follow_the_listing(catalog):
    base = replace(catalog.find("PL-110"), hoa=0, features=(), year_built=2020, days_listed=3, previous_price=None)
    plain = words(base)
    assert "HOA" not in plain and "water heater" not in plain and "lead" not in plain
    assert "lead-paint disclosure" in words(replace(base, year_built=1977))
    assert "lead-paint" not in words(replace(base, year_built=1978))
    assert "$270 a month" in words(replace(base, hoa=270))
    assert "leased" in words(replace(base, features=("solar panels",)))
    assert "after 90 days" in words(replace(base, days_listed=90))
    assert "come down from $600,000" in words(replace(base, previous_price=600_000))
    assert "clay soil" in plain and "clay soil" not in words(replace(base, kind="condo"))


def test_renters_get_renters_checks(catalog):
    rental = next(h for h in catalog.homes if h.deal == "rent" and h.year_built < 1978)
    text = words(rental)
    assert "landlord" in text and "on top of the rent" in text
    assert "roof" not in text and "HOA" not in text


def test_checks_follow_the_buyer(catalog):
    home = catalog.find("PL-110")
    assert words(home, ["home office"]).startswith("Is there room for a home office?")
    assert "Drive to Work" in words(home, trips=[("Work", 33), ("Gym", 8)])
    assert "Drive to" not in words(home, trips=[("Gym", 8)])
    assert all(tour.checks(home, [wish], [])[0]["text"].count("?") for wish in FEATURES)
    assert len(tour.checks(home, list(FEATURES), [("Work", 50)])) == tour.MOST_CHECKS


# The tool
def test_saved_homes_by_default(buyer):
    block = ask(buyer, "Plan a tour of my saved homes", homes=["PL-102"]).block
    assert {s["home"]["id"] for s in block["stops"]} == set(SAVED) and block["basis"] == "your saved homes"
    assert buyer.shown == [s["home"]["id"] for s in block["stops"]]
    assert sum(s["favorite"] for s in block["stops"]) == 1
    assert all(s["favorite"] or "a month" in s["against"] or "same" in s["against"] for s in block["stops"])


def test_homes_the_user_names(buyer):
    block = ask(buyer, "Plan a visit to PL-102 and PL-110 on Saturday", homes=["PL-102", "PL-110", "PL-101"]).block
    assert {s["home"]["id"] for s in block["stops"]} == {"PL-102", "PL-110"}


def test_this_means_the_open_home(buyer):
    buyer.page_home = "PL-102"
    for refs in ([], ["this home"], ["PL-101"]):
        block = ask(buyer, "What should I check at this home?", homes=refs).block
        assert [s["home"]["id"] for s in block["stops"]] == ["PL-102"]


def test_details_nobody_gave_are_dropped(buyer):
    block = ask(buyer, "Plan a tour", start="Dell", time="8 am", hours=2, minutes_each=15, finish_by="1 pm").block
    assert (block["start"], block["begin"], block["each"], block["minutes"]) == (None, tour.START, tour.EACH, None)


def test_details_the_user_gave_are_kept(buyer):
    said = "Plan a tour from the Capitol at 9, three hours, 20 minutes in each home"
    block = ask(buyer, said, start="the Capitol", time="09:00", hours=3, minutes_each=20).block
    assert block["start"]["name"] == "Texas Capitol"
    assert (block["begin"], block["each"], block["minutes"]) == (540, 20, 180)
    assert block["finish"] <= 540 + 180
    block = ask(buyer, "Plan a tour from 10 am, done by 1 pm", time="10 am", finish_by="1 pm").block
    assert block["minutes"] == 180


def test_a_time_given_as_the_starting_place(buyer):
    block = ask(buyer, "I'd start at 9 am", start="9:00 am", time="Saturday").block
    assert block["begin"] == 540 and block["start"] is None


def test_homes_over_the_limit_are_left_out_unless_named(buyer):
    buyer.profile.monthly_limit = 5400
    block = ask(buyer, "Plan a tour of my saved homes").block
    assert block["left_out"] and all("over your limit" in out["why"] for out in block["left_out"])
    assert all(s["monthly"] <= 5400 for s in block["stops"])
    named = ask(buyer, "Plan a visit to PL-104 and PL-110", homes=["PL-104", "PL-110"]).block
    assert len(named["stops"]) == 2
    buyer.profile.monthly_limit = 100
    assert ask(buyer, "Plan a tour of my saved homes").block["stops"], "all over: better a tour than nothing"


def test_two_buyers_both_get_checks(buyer):
    dell = CAPITOL.model_copy(update={"name": "Dell", "lat": 30.4866, "lon": -97.6675})
    buyer.profile.partner = Partner(name="Sam", places=[dell], wishes=["pool"])
    text = " ".join(c["text"] for s in ask(buyer, "Plan a tour").block["stops"] for c in s["checks"])
    assert "Dell (Sam)" in text and "Is there a pool?" in text


def test_no_homes_at_all(catalog, maps):
    assert ask(Desk(catalog, maps, Profile(), []), "Plan a tour").failed


def test_no_booking_is_claimed(buyer):
    block = ask(buyer, "Plan a tour").block
    answer = tools.tour_answer(block)
    assert "Nothing is booked" in answer and guard.check_conclusion(answer, [block]) == []
    ends = " and ".join(block["stops"][i]["home"]["address"] for i in (0, -1))
    assert guard.check_conclusion(f"Your tour takes in {ends}. You agree the times.", [block]) == []
    assert guard.check_conclusion(f"I've scheduled {ends}.", [block])
    assert guard.check_conclusion("The tour visits all your saved homes.", [block])


# Knowing when to use it
@pytest.mark.parametrize(
    "message",
    [
        "Plan a tour of my saved homes",
        "I want to visit these on Saturday",
        "What order should I see them in, best route?",
        "What should I check at PL-110?",
        "What should I look for when I visit the first one?",
        "Can we see all three in one afternoon?",
        "Plan our viewings for this weekend",
    ],
)
def test_tour_questions(message):
    assert guard.asks_tour(message)


@pytest.mark.parametrize(
    "message",
    ["Book a tour of PL-110", "Can you schedule a showing for Saturday?", "Show me my saved homes", "What should I look for in a loan?",
     "Which home is best for me?", "I visit my mom every weekend", "How far is the first one from work?"],
)  # fmt: skip
def test_other_questions(message):
    assert not guard.asks_tour(message)


def turn(desk, message, *replies):
    model = ScriptedModel(*replies)
    *_, (_, done) = Agent(model).turn(desk, message, [])
    return done, model


@pytest.mark.parametrize("reply", ["I can't schedule tours.", "Sure, go early."])
def test_a_model_that_skips_the_tool_gets_its_result(buyer, reply):
    done, _ = turn(buyer, "Plan a tour of my saved homes", reply)
    assert [t["name"] for t in done.tools] == ["plan_tour"] and "Nothing is booked" in done.text


@pytest.mark.parametrize(
    ("message", "change"),
    [
        ("Start from the Texas Capitol at 9 am", {"start": "Texas Capitol", "time": "9 am"}),
        ("What if I only have two hours?", {"hours": 2}),
        ("I have to be done by 1:30 pm", {"finish_by": "1:30 pm"}),
        ("Leave at 10, 20 minutes in each", {"time": "10", "minutes_each": "20"}),
        ("Which of these is best for me?", {}),
        ("How far is it from the airport?", {}),
    ],
)
def test_reading_a_change(message, change):
    assert tour.read_change(message) == change


def test_a_change_is_planned_even_when_the_model_repeats_itself(buyer):
    before = ask(buyer, "Plan a tour of my saved homes")
    history = [
        {"role": "user", "content": "Plan a tour of my saved homes"},
        {"role": "assistant", "content": before.say},
    ]
    model = ScriptedModel(before.say)
    *_, (_, done) = Agent(model).turn(buyer, "Start from the Texas Capitol at 9 am", history)
    assert done.text.startswith("Leave Texas Capitol at 9:00 am") and len(done.blocks) == 1


def test_a_model_that_declines_is_sent_to_the_tool(buyer):
    done, model = turn(buyer, "Plan a tour of my saved homes", call("decline", topic="agent"), call("plan_tour"))
    assert "call plan_tour" in model.seen[1][-1]["content"] and done.blocks[-1]["type"] == "tour"


def test_booking_is_still_declined(buyer):
    done, _ = turn(buyer, "Book a tour of PL-110 for Saturday", call("decline", topic="agent"))
    assert done.text == guard.REPLIES["agent"]


def test_saving_comes_before_the_tour(buyer):
    plan = planner.spot("Save PL-102 and plan a tour of my saved homes")
    assert [s.tool for s in plan.steps] == ["save_home", "plan_tour"]
    assert [s.tool for s in plan.before("plan_tour")] == ["save_home"]


# The API
def test_the_api(tmp_path):
    client = TestClient(create_app(Settings(), ScriptedModel(), Store(tmp_path / "test.db")))
    me = {"Authorization": f"Bearer {client.post('/v1/visitors').json()['key']}"}
    body = {"homes": SAVED, "start": "Texas Capitol", "begin": 540, "each": 20, "minutes": 150}
    block = client.post("/v1/tour", json=body, headers=me).json()
    assert block["finish"] - 540 <= 150 and len(block["stops"]) + len(block["left_out"]) == len(SAVED)
    assert client.post("/v1/tour", json={"homes": ["PL-000"]}, headers=me).status_code == 404
    assert client.post("/v1/tour", json={"homes": []}, headers=me).status_code == 422
    assert client.post("/v1/tour", json=body | {"start": "Narnia"}, headers=me).status_code == 422
