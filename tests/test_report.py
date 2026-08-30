import random
import re
from dataclasses import replace
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from conftest import CAPITOL, ScriptedModel, call
from porchlight import document, guard, offer, planner, report, tools
from porchlight.agent import Agent
from porchlight.api import create_app
from porchlight.catalog import FEATURES
from porchlight.config import Settings
from porchlight.decide import rank
from porchlight.shortlist import Member, SharedList
from porchlight.store import Partner, PlaceEntry, Profile, Store
from porchlight.tools import Desk

SAVED = ["PL-101", "PL-104", "PL-110", "PL-120", "PL-133"]
CLOSE = ["PL-101", "PL-104", "PL-110", "PL-120"]
DELL = PlaceEntry(name="Dell", lat=30.4868, lon=-97.6656, trips=4)


@pytest.fixture
def buyer(catalog, maps):
    return Desk(catalog, maps, Profile(places=[CAPITOL], wishes=["home office"]), list(SAVED))


def case_for(desk, ids=SAVED):
    homes = tuple(map(desk.catalog.find, ids))
    partner = [desk.partner_priorities()] if desk.profile.partner else []
    return report.Case(homes, (desk.priorities(), *partner), desk.assumptions(), desk.maps)


def make(desk, ids=SAVED, basis="your saved homes", about=None):
    return tools.build_report(desk, [desk.catalog.find(i) for i in ids], basis, about)


def words(pdf: bytes) -> tuple[int, str]:
    pages = PdfReader(BytesIO(pdf)).pages
    return len(pages), " ".join(pages[0].extract_text().split())


# What it finds
def test_the_order_is_the_order_of_the_ranking(buyer):
    order = [s.home.id for s in case_for(buyer).order()]
    ranked = rank([buyer.catalog.find(i) for i in SAVED], buyer.priorities(), buyer.assumptions(), buyer.maps)
    assert order == [s.home.id for s in ranked]
    block = make(buyer)
    assert block["best"] == order[0] and [h["home"]["id"] for h in block["homes"]] == order[:3]


def flips(desk, ids):
    case = case_for(desk, ids)
    order = case.order()
    return case, order, {c["kind"]: c["text"] for c in report.changes(case, order)}


def test_every_change_really_puts_that_home_first(catalog, maps):
    """Reads the figures back out of the sentences and ranks the homes with them."""
    rng, seen = random.Random(4), set()
    sale = [h.id for h in catalog.homes if h.deal == "sale"]
    for _ in range(120):
        ids = rng.sample(sale, 5)
        wishes = rng.sample(FEATURES, 2)
        desk = Desk(
            catalog,
            maps,
            Profile(
                places=[CAPITOL],
                wishes=wishes,
                hour_value=rng.choice([20, 70]),
                monthly_limit=rng.choice([None, 4500, 5000]),
            ),
            ids,
        )
        case, order, found = flips(desk, ids)
        for kind, text in found.items():
            named = [h for h in case.homes if h.address in text]
            number = [
                float(n.replace(",", ""))
                for n in re.findall(r"\$?(\d[\d,]*\.?\d*)%?", re.sub(r"\d+ [A-Z][\w ]+(?: #\d+)?", "", text))
            ]
            if kind == "hour":
                now = case.mine(hour_value=number[0])
            elif kind == "trips":
                trips = 0 if "no trips" in text else 1 if "one trip" in text else number[0]
                now = case.mine(places=tuple(replace(p, trips=trips) for p in case.wants[0].places))
            elif kind == "rate":
                now = replace(case, money=replace(case.money, rate=number[0]))
            elif kind == "wish":
                gone = next(w for w in wishes if f"without the {w}" in text)
                now = case.mine(wishes=tuple(w for w in wishes if w != gone))
            elif kind == "limit" and "Without" in text:
                now = case.mine(monthly_limit=None)
            else:
                continue
            seen.add(kind)
            assert now.order()[0].home in named and now.order()[0].home != order[0].home, text
    assert seen >= {"hour", "trips", "rate", "wish", "limit"}


def test_the_price_it_names_is_the_highest_that_wins(catalog, maps):
    desk = Desk(catalog, maps, Profile(places=[CAPITOL]), [])
    sale = [h.id for h in catalog.homes if h.deal == "sale"]
    checked = 0
    for start in range(0, 60, 4):
        case, order, found = flips(desk, sale[start : start + 4])
        if "price" not in found:
            continue
        home = next(s for s in order[1:] if found["price"].startswith(s.home.address))
        price = int(found["price"].split("$")[1].split(" ")[0].replace(",", ""))
        saved = offer.loan_cost(home.home.price, case.money) - offer.loan_cost(price, case.money)
        above = offer.loan_cost(home.home.price, case.money) - offer.loan_cost(price + offer.STEP, case.money)
        assert home.total - saved <= order[0].total < home.total - above
        checked += 1
    assert checked


def test_bedrooms_and_space_are_not_hidden(buyer):
    block = make(buyer)
    best = block["homes"][0]["home"]
    texts = {c["kind"]: c["text"] for c in block["changes"]}
    assert best["beds"] == 2 and texts["bedrooms"].startswith("If you need 3 bedrooms")
    assert "sqft more space" in texts["space"]


def test_a_home_over_the_limit_is_called_that(catalog, maps):
    desk = Desk(catalog, maps, Profile(places=[CAPITOL], monthly_limit=4500), list(SAVED))
    assert "over your $4,500 limit" in {c["kind"]: c["text"] for c in make(desk)["changes"]}["bedrooms"]
    desk.profile.monthly_limit = 1000
    assert (
        "Every home here is over your $1,000 monthly limit"
        in {c["kind"]: c["text"] for c in make(desk)["changes"]}["limit"]
    )


def test_when_nothing_moves_it_the_page_says_what_was_tried(buyer):
    twin = replace(buyer.catalog.find("PL-133"), id="PL-999", address="1 Same St", price=900000)
    block = tools.build_report(buyer, [buyer.catalog.find("PL-133"), twin], "your saved homes")
    assert block["changes"] == [] and block["tested"].startswith("Nothing tried puts another home first")


# Which homes go in
def test_rentals_and_homes_for_sale_are_not_mixed(buyer):
    rental = next(h.id for h in buyer.catalog.homes if h.deal == "rent")
    block = make(buyer, [*SAVED, rental])
    assert block["left_out"] == ["1 rental"] and block["considered"] == 5
    rentals = [h.id for h in buyer.catalog.homes if h.deal == "rent"][:4]
    block = make(buyer, rentals)
    assert all(h["worth"] is None for h in block["homes"]) and block["settings"]["rate"] is None
    assert words(document.one_page(block))[0] == 1


def test_one_home_is_not_a_comparison(buyer):
    with pytest.raises(tools.ToolError, match="at least two"):
        make(buyer, ["PL-101"])
    buyer.saved, buyer.said = [], "Make me a report"
    result = tools.run(buyer, "decision_report", {})
    assert result.block is None and result.say.startswith("A report compares homes")


def test_a_report_about_one_home_always_shows_it(buyer):
    last = case_for(buyer).order()[-1].home
    buyer.said = buyer.message = f"Write a report on {last.id}"
    block = tools.run(buyer, "decision_report", {"homes": ["PL-133"]}).block
    assert last.id in [h["home"]["id"] for h in block["homes"]] and block["about"] == last.id
    assert block["homes"][-1]["place"] == 5
    assert f"{last.address} comes fifth." in block["why"]
    assert words(document.one_page(block))[1].count(last.address) >= 2


def test_homes_the_model_made_up_are_ignored(buyer):
    buyer.said = buyer.message = "Can I get a one-page report?"
    block = tools.run(buyer, "decision_report", {"homes": ["PL-150", "PL-151"]}).block
    assert block["basis"] == "your saved homes" and set(block["asked"]) == set(SAVED)


@pytest.mark.parametrize(
    "text, wanted",
    [
        ("Make a report on the first two", ["PL-110", "PL-101"]),
        ("A report without the first one", ["PL-101", "PL-120"]),
        ("Make a report on these", ["PL-110", "PL-101", "PL-120"]),
        ("Report on PL-104 and PL-133", ["PL-104", "PL-133"]),
        ("Report on my saved homes except PL-104", ["PL-101", "PL-110", "PL-120", "PL-133"]),
    ],
)
def test_the_words_decide_which_homes(buyer, text, wanted):
    buyer.shown = ["PL-110", "PL-101", "PL-120"]
    if "without" in text:
        buyer.saved = []
    buyer.said = buyer.message = text
    assert set(tools.run(buyer, "decision_report", {"homes": ["PL-150"]}).block["asked"]) == set(wanted)


def test_conditions_search_again(buyer):
    buyer.said = buyer.message = "Report on 3 bed homes under $550k"
    block = tools.run(buyer, "decision_report", {"beds_min": 3, "price_max": 550000}).block
    assert block["considered"] > 3
    assert all(h["home"]["beds"] >= 3 and h["home"]["price"] <= 550000 for h in block["homes"])


def test_asking_what_would_change_it_gets_more_than_one_answer(buyer):
    buyer.said = buyer.message = "What would change the answer?"
    result = tools.run(buyer, "decision_report", {})
    assert guard.asks_report(buyer.message) and all(c["text"] in result.say for c in result.block["changes"][:3])


# Two people
def shared(votes):
    listed = SharedList(1, [Member(1, "Alex"), Member(2, "Sam")], [(h, 1) for h in votes])
    listed.votes = {(h, who): v for h, pair in votes.items() for who, v in enumerate(pair, 1) if v}
    return listed


def test_votes_are_on_the_page_and_hidden_ones_are_not(buyer):
    buyer.shared = shared({"PL-133": ("yes", "no"), "PL-101": ("yes", "yes"), "PL-110": (None, "no")})
    block = make(buyer)
    assert block["changes"][0]["text"].startswith(
        "Sam voted no on 6427 Cinder Creek Ln #316. Of the homes you both want"
    )
    row = {h["home"]["id"]: h["votes"] for h in block["homes"]}
    assert row["PL-133"] == {"mine": "yes", "theirs": "no"}
    assert row.get("PL-110") is None, "a vote stays hidden until both have voted"
    buyer.shared = shared({"PL-133": (None, "no")})
    block = make(buyer)
    assert "You haven't voted" in block["changes"][0]["text"] and "Sam voted no" not in str(block)


def test_a_home_you_voted_no_on_is_left_out(buyer):
    buyer.shared = shared({"PL-133": ("no", "yes")})
    block = make(buyer)
    assert block["best"] != "PL-133" and block["left_out"] == ["1 home you voted no on"]
    assert make(buyer, basis="the homes you named")["best"] == "PL-133", "unless it was asked for"


def test_both_people_count(catalog, maps):
    partner = Partner(name="Sam", places=[DELL], wishes=["pool"])
    desk = Desk(catalog, maps, Profile(places=[CAPITOL], partner=partner), list(SAVED))
    block = make(desk)
    assert block["names"] == ["You", "Sam"] and all(len(h["hours"]) == 2 for h in block["homes"])
    pages, text = words(document.one_page(block))
    assert pages == 1 and "Sam's travel" in text and "Dell 4" in text


# The PDF
def test_the_page_says_what_the_block_says(buyer):
    block = make(buyer)
    pages, text = words(document.one_page(block, sample=True))
    assert pages == 1
    for wanted in (
        block["headline"],
        *(c["text"] for c in block["changes"]),
        *(h["home"]["price_text"] for h in block["homes"]),
    ):
        assert " ".join(wanted.split()) in text
    assert "made-up samples" in text and "made-up samples" not in words(document.one_page(block))[1]


def test_the_longest_report_still_fits(catalog, maps):
    places = [PlaceEntry(name="W" * 60, lat=30.2 + i / 20, lon=-97.7, trips=5) for i in range(4)]
    partner = Partner(name="M" * 40, places=places, wishes=FEATURES[:10])
    desk = Desk(catalog, maps, Profile(places=places, wishes=FEATURES[-10:], monthly_limit=3000, partner=partner), [])
    desk.shared = shared({h: ("yes", "no") for h in SAVED})
    block = make(desk)
    drawn = document._Page(block, True, document.SIZES[-1])
    assert drawn.fits and words(document.one_page(block, True))[0] == 1


def test_letters_the_font_lacks_do_not_break_it(buyer):
    buyer.shared = shared({"PL-133": ("yes", "yes")})
    buyer.shared.members[1].name = "\u0410\u043d\u043d\u0430"
    buyer.profile = Profile(places=[CAPITOL.model_copy(update={"name": "\u5de5\u4f5c <b>**x**"})])
    pages, text = words(document.one_page(make(buyer)))
    assert pages == 1 and "Your partner yes" in text and "?? <b>**x**" in text


# In the chat
@pytest.mark.parametrize(
    "text",
    [
        "Make me a report",
        "Can I get that as a PDF?",
        "Put it on one page",
        "Give me a one-pager",
        "Something I can print",
    ],
)
def test_what_asks_for_a_report(text):
    assert guard.asks_report(text)


@pytest.mark.parametrize(
    "text",
    ["What is in an inspection report?", "Do I need a credit report?", "How do I report a scam?", "Show me one home"],
)
def test_what_does_not(text):
    assert not guard.asks_report(text)


def test_the_model_cannot_skip_it(buyer):
    model = ScriptedModel("Sure, here is your report.")
    turn = [v for k, v in Agent(model).turn(buyer, "Make me a report", []) if k == "done"][0]
    assert turn.blocks[0]["type"] == "report" and turn.text.startswith("6427 Cinder Creek Ln #316 comes out best of 5")
    assert len(buyer.shown) == 3


def test_it_does_not_claim_to_send_it(buyer):
    model = ScriptedModel(call("decision_report"))
    turn = [v for k, v in Agent(model).turn(buyer, "Make a report and email it to me", []) if k == "done"][0]
    assert turn.text.startswith("I can't send it")


def test_saving_comes_before_the_report():
    plan = planner.spot("Save PL-120, then make me a report on my saved homes")
    assert [s.tool for s in plan.steps] == ["save_home", "decision_report"]
    assert [s.tool for s in plan.before("decision_report")] == ["save_home"]


# Over the API
def test_the_api_draws_it(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "a.db")), ScriptedModel(), Store(str(tmp_path / "a.db")))
    client = TestClient(app)
    me = {"Authorization": f"Bearer {client.post('/v1/visitors').json()['key']}"}
    assert client.post("/v1/report", json={}, headers=me).status_code == 422
    for home in SAVED:
        client.put(f"/v1/saved/{home}", headers=me)
    block = client.post("/v1/report", json={}, headers=me).json()
    assert block["basis"] == "your saved homes" and block["considered"] == 5
    reply = client.post("/v1/report.pdf", json={"homes": block["asked"], "about": "PL-101"}, headers=me)
    assert reply.headers["content-type"] == "application/pdf" and "attachment" in reply.headers["content-disposition"]
    assert words(reply.content)[0] == 1 and "made-up samples" in words(reply.content)[1]
    assert "your saved homes" in " ".join(words(reply.content)[1].split())
    named = client.post("/v1/report", json={"homes": SAVED[:2]}, headers=me).json()
    assert named["basis"] == "the homes you named"
    assert client.post("/v1/report", json={"homes": ["PL-9999", "PL-101"]}, headers=me).status_code == 404
    assert client.post("/v1/report", json={"homes": SAVED[:2], "about": "PL-133"}, headers=me).status_code == 422
    assert client.post("/v1/report.pdf", json={}).status_code == 401
