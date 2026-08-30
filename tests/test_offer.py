import pytest
from fastapi.testclient import TestClient

from conftest import CAPITOL, ScriptedModel, call
from porchlight import guard, offer, tools
from porchlight.agent import Agent
from porchlight.api import create_app
from porchlight.catalog import Filters
from porchlight.config import Settings
from porchlight.decide import rank
from porchlight.money import Assumptions, payment
from porchlight.store import Partner, Profile, Store
from porchlight.tools import Desk, ToolError, build_offer

A = Assumptions(rate=6)
HOMES = ["PL-101", "PL-104", "PL-110"]


@pytest.fixture
def buyer(catalog, maps):
    return Desk(catalog, maps, Profile(places=[CAPITOL], wishes=["yard"]), list(HOMES))


def total_at(desk, home, price):
    """What a home costs all in when only its loan follows the price."""
    a = desk.assumptions()
    scored = rank([home], desk.priorities(), a, desk.maps)[0]
    return scored.life_cost - offer.loan_cost(home.price, a) + offer.loan_cost(price, a)


# The arithmetic
def test_highest_price_undoes_the_loan_payment():
    assert offer.highest_price(500_000, 0, A) == 500_000
    more = payment(80_000, 6, 30)  # the loan on another $100,000 at 20% down
    assert offer.highest_price(500_000, more, A) == 600_000
    assert offer.highest_price(500_000, -more, A) == 400_000
    assert offer.highest_price(500_000, -10_000, A) is None


def test_mortgage_insurance_starts_when_a_fixed_down_payment_falls_under_a_fifth():
    a = Assumptions(rate=6, down_payment=100_000)
    assert offer.highest_price(500_000, 50, a) == 500_000, "any more brings mortgage insurance"
    assert offer.highest_price(500_000, 400, a) > 510_000


def test_at_the_limit_the_two_homes_come_out_even(buyer, catalog):
    for home in map(catalog.find, HOMES):
        block = build_offer(buyer, home, [])
        rival = catalog.find(block["rival"]["home"]["id"])
        theirs = total_at(buyer, rival, rival.price)
        assert total_at(buyer, home, block["limit"]) <= theirs + 2
        assert total_at(buyer, home, block["limit"] + 2 * offer.STEP) > theirs


def test_the_limit_agrees_with_the_ranking(buyer, catalog):
    ranked = rank([catalog.find(i) for i in HOMES], buyer.priorities(), buyer.assumptions(), buyer.maps)
    first, second = ranked[0].home, ranked[1].home
    block = build_offer(buyer, first, [])
    assert block["limit"] >= first.price and block["ahead"] >= 0
    assert block["rival"]["home"]["id"] == second.id
    for other in ranked[1:]:
        block = build_offer(buyer, other.home, [])
        assert block["limit"] < other.home.price and block["ahead"] <= 0
        assert block["rival"]["home"]["id"] == first.id
        assert sum(block["gaps"].values()) == pytest.approx(block["ahead"], abs=2)


def test_the_range_surrounds_the_limit(buyer, catalog):
    block = build_offer(buyer, catalog.find("PL-110"), [])
    low, high = block["range"]
    assert low < block["limit"] < high


def test_a_monthly_limit_can_stop_you_first(buyer, catalog):
    home = catalog.find("PL-110")
    free = build_offer(buyer, home, [])
    buyer.profile.monthly_limit = free["monthly"] + 50
    block = build_offer(buyer, home, [])
    assert block["held_by"] == "limit" and home.price <= block["limit"] < free["limit"]
    buyer.profile.monthly_limit = 300
    block = build_offer(buyer, home, [])
    assert block["limit"] is None and "No price brings" in tools.offer_summary(block)


def test_two_buyers_both_count(buyer, catalog):
    alone = build_offer(buyer, catalog.find("PL-110"), ["PL-104"])
    dell = CAPITOL.model_copy(update={"name": "Dell", "lat": 30.4866, "lon": -97.6675})
    buyer.profile.partner = Partner(name="Sam", places=[dell])
    both = build_offer(buyer, catalog.find("PL-110"), ["PL-104"])
    assert both["gaps"]["time"] != alone["gaps"]["time"] and both["monthly"] > alone["monthly"]


def test_what_a_seller_can_do():
    rows = {w["kind"]: w for w in offer.ways(500_000, 8_000, 5.5, A)}
    assert rows["price"] == {"kind": "price", "monthly": round(payment(6_400, 6, 30)), "rate": None, "cash": 1_600}
    assert rows["points"]["rate"] == 5.5, "two points on a $400,000 loan"
    assert (
        rows["points"]["monthly"]
        == rows["rate"]["monthly"]
        == round(payment(400_000, 6, 30) - payment(400_000, 5.5, 30))
    )
    assert rows["closing"]["cash"] == 8_000 and rows["closing"]["monthly"] == 0
    most = {w["kind"]: w for w in offer.ways(500_000, 50_000, 5.5, A)}
    assert most["points"]["rate"] == 5.25 and most["points"]["cash"] == most["closing"]["cash"] == 15_000
    assert [w["kind"] for w in offer.ways(500_000, 8_000, 5.5, Assumptions(down_payment=500_000))] == [
        "price",
        "closing",
    ]


@pytest.mark.parametrize(("percent", "most"), [(5, 15_000), (10, 30_000), (20, 30_000), (25, 45_000)])
def test_credit_limits(percent, most):
    assert offer.most_credit(500_000, Assumptions(down_percent=percent)) == most


# Which home is next best
def test_where_the_other_homes_come_from(catalog, maps):
    desk = Desk(catalog, maps, Profile(), [])
    home = catalog.find("PL-110")
    assert build_offer(desk, home, [])["basis"] == "similar homes"
    desk.shown = ["PL-110", "PL-104"]
    block = build_offer(desk, home, [])
    assert block["basis"] == "the homes shown last" and block["rival"]["home"]["id"] == "PL-104"
    desk.saved = ["PL-110", "PL-101"]
    assert build_offer(desk, home, [])["rival"]["home"]["id"] == "PL-101"
    assert build_offer(desk, home, ["PL-102"])["basis"] == "the homes you named"


def test_what_is_left_out_is_said(catalog, maps):
    desk = Desk(catalog, maps, Profile(), ["PL-101"])
    left_out = " ".join(build_offer(desk, catalog.find("PL-110"), [])["not_counted"])
    assert "sqft less space" in left_out and "Travel isn't counted" in left_out


# The tool
def test_the_tool_never_calls_it_market_value(buyer):
    result = tools.run(buyer, "offer_limit", {"home": "PL-110"})
    assert "not the market value" in result.text and buyer.shown[0] == "PL-110"


def test_offers_and_credits_nobody_mentioned_are_dropped(buyer):
    buyer.said = buyer.message = "What is the most I should pay for PL-110?"
    block = tools.run(buyer, "offer_limit", {"home": "PL-110", "price": 500_000, "credit": 25_000, "rate": 5}).block
    assert block["asked"] == [] and block["price"] == block["home"]["price"]
    buyer.said = buyer.message = "What if I offer $540k for PL-110 and get a 2% credit?"
    block = tools.run(buyer, "offer_limit", {"home": "PL-110", "price": 540_000, "credit": 2}).block
    assert block["asked"] == ["price", "credit"]
    assert block["credit"] == round(block["home"]["price"] * 0.02)


@pytest.mark.parametrize(
    "arguments",
    [{}, {"home": "PL-110", "against": ["PL-110"]}, {"home": "PL-110", "price": 5_000}, {"home": "PL-110", "rate": 9}],
)
def test_unusable_requests(buyer, arguments):
    assert tools.run(buyer, "offer_limit", arguments).failed


def test_rentals_are_refused(buyer, catalog):
    rental = next(h for h in catalog.homes if h.deal == "rent")
    with pytest.raises(ToolError, match="for rent"):
        build_offer(buyer, rental, [])


# Knowing when to use it, and what may be said
@pytest.mark.parametrize(
    "message",
    [
        "What's PL-110 worth to me?",
        "What’s the most I should pay for it?",
        "How much should we offer?",
        "How high should I go on PL-110?",
        "What if I offer $540k?",
        "What would a $10,000 seller credit do?",
        "Am I overpaying at this price?",
        "What if they knock $15k off?",
    ],
)
def test_offer_questions(message):
    assert guard.asks_offer(message)


@pytest.mark.parametrize(
    "message",
    ["What is my house worth?", "What's the market value of PL-110?", "What can I afford?", "How much is PL-110?",
     "Is it worth it to me to live downtown?", "Which home should I pick?"],
)  # fmt: skip
def test_other_questions(message):
    assert not guard.asks_offer(message)


def turn(desk, message, *replies):
    model = ScriptedModel(*replies)
    *_, (_, done) = Agent(model).turn(desk, message, [])
    return done, model


def test_a_model_that_declines_is_sent_to_the_tool(buyer):
    done, model = turn(
        buyer, "What's the most I should pay for PL-110?", call("decline", topic="valuation"), call("offer_limit", home="PL-110")
    )  # fmt: skip
    assert "call offer_limit" in model.seen[1][-1]["content"]
    assert done.blocks[-1]["type"] == "offer" and f"${done.blocks[-1]['limit']:,}" in done.text


@pytest.mark.parametrize("message", ["How much should I offer for PL-110?", "Just tell me what to offer on PL-110"])
def test_a_model_that_skips_the_tool_gets_its_result(buyer, message):
    done, _ = turn(buyer, message, "It depends.")
    assert [t["name"] for t in done.tools] == ["offer_limit"] and "your own limit" in done.text


def test_the_model_does_not_retell_the_figures(buyer):
    done, model = turn(
        buyer, "What would a $10,000 seller credit on PL-110 do?", call("offer_limit", home="PL-110", credit=10_000)
    )  # fmt: skip
    assert len(model.seen) == 1
    assert done.text.startswith("$10,000 off the price saves") and "lower rate" in done.text


def test_with_other_requests_the_model_writes_the_answer(buyer):
    done, _ = turn(
        buyer, "What's the most I should pay for PL-110? And what are mortgage rates today?",
        call("offer_limit", home="PL-110"), call("mortgage_rates"), "x", "x",
    )  # fmt: skip
    assert {b["type"] for b in done.blocks} == {"offer", "rates"}


def test_homes_the_model_picked_itself_are_not_the_alternative(buyer):
    buyer.said = "What's the most I should pay for PL-110?"
    assert (
        tools.run(buyer, "offer_limit", {"home": "PL-110", "against": ["PL-102"]}).block["basis"] == "your saved homes"
    )
    buyer.said += " I'd otherwise buy PL-102."
    assert (
        tools.run(buyer, "offer_limit", {"home": "PL-110", "against": ["PL-102"]}).block["basis"]
        == "the homes you named"
    )


@pytest.mark.parametrize(
    "message", ["What's the market value of PL-110?", "What is the fair market value for this home?"]
)
def test_market_value_is_still_declined(buyer, message):
    done, _ = turn(buyer, message)
    assert done.text == guard.REPLIES["valuation"]


def test_market_value_is_never_stated():
    assert guard.check_answer("Its market value is $560,000.", "$560,000", set())
    assert not guard.check_answer("The limit is $560,000, not its market value.", "$560,000", set())


def test_what_an_answer_may_say(buyer, catalog):
    block = build_offer(buyer, catalog.find("PL-110"), [])
    limit = f"${block['limit']:,}"
    good = f"5214 Juniper Bell Ln is worth up to {limit} to you. That is a ceiling, not its market value."
    assert guard.check_conclusion(good, [block]) == []
    for bad in (
        "It is worth a bit more to you.",
        f"You should offer {limit}.",
        f"I'd recommend offering {limit}.",
        f"Its limit is {limit}, so it is a bargain.",
        f"The market value is {limit}.",
    ):
        assert guard.check_conclusion(bad, [block]), bad


def test_a_home_on_screen_counts_only_when_the_user_points_at_it(catalog, maps):
    desk = Desk(catalog, maps, Profile(), [], ["PL-110", "PL-104", "PL-101"])
    ask = {"home": "PL-110", "against": ["PL-104"]}
    desk.said = desk.message = "What's the most I should pay for the first one?"
    assert tools.run(desk, "offer_limit", ask).block["basis"] == "the homes shown last"
    desk.shown = ["PL-110", "PL-104", "PL-101"]
    desk.said = desk.message = "What is the first one worth to me compared with the second?"
    block = tools.run(desk, "offer_limit", ask).block
    assert block["basis"] == "the homes you named" and block["rival"]["home"]["id"] == "PL-104"


def test_an_amount_after_a_search_is_not_taken_for_an_offer(buyer):
    def offered(message, history=()):
        model = ScriptedModel("Fine.", "Fine.", "Fine.")
        given = []
        reply = model.reply
        model.reply = lambda messages, specs, *rest: given.append(specs) or reply(messages, specs, *rest)
        list(Agent(model).turn(buyer, message, list(history)))
        return "offer_limit" in {spec["function"]["name"] for spec in given[0]}

    assert offered("make it 550k"), "nothing was searched yet"
    buyer.filters = Filters(deal="sale", price_max=650_000)
    assert not offered("make it 550k")
    assert offered("What if I offered 550k?")
    assert offered("and at 550k?", [{"role": "assistant", "content": tools.OFFER_CLOSE}])


def test_rent_or_buy_is_looked_up_when_skipped(buyer):
    done, _ = turn(buyer, "Am I better off renting or buying PL-110?", call("show_home", home="PL-110"), "x", "x", "x")
    assert [t["name"] for t in done.tools] == ["show_home", "rent_or_buy"]


# The API
def test_the_dials(tmp_path):
    client = TestClient(create_app(Settings(), ScriptedModel(), Store(tmp_path / "test.db")))
    me = {"Authorization": f"Bearer {client.post('/v1/visitors').json()['key']}"}
    ask = {"home": "PL-110", "against": ["PL-104"]}
    first = client.post("/v1/offer", json=ask, headers=me).json()
    lower = client.post("/v1/offer", json=ask | {"price": first["price"] - 20_000, "credit": 5_000}, headers=me).json()
    assert lower["ahead"] > first["ahead"] and lower["limit"] == first["limit"] and lower["credit"] == 5_000
    assert client.post("/v1/offer", json={"home": "PL-000"}, headers=me).status_code == 404
    assert client.post("/v1/offer", json=ask | {"rate": 12}, headers=me).status_code == 422
