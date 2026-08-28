import pytest

from porchlight import tools


def test_loose_arguments_are_understood(desk):
    result = tools.run(
        desk,
        "find_homes",
        {"price_max": "$650k", "beds_min": "3+", "features": "backyard, garage", "kinds": ["houses"], "areas": []},
    )
    assert result.block["type"] == "homes"
    assert result.block["filters"] == {"deal": "sale", "price_max": 650_000, "beds_min": 3, "kinds": ["house"], "features": ["yard", "garage"], "sort": "newest"}  # fmt: skip


def test_a_small_budget_means_rent(desk):
    tools.run(desk, "find_homes", {"price_max": 2000})
    assert desk.filters.deal == "rent"


def test_near_filters_by_drive(desk):
    result = tools.run(desk, "find_homes", {"near": "UT", "max_minutes": 15})
    minutes = list(result.block["minutes"].values())
    assert minutes == sorted(minutes) and max(minutes) <= 15


def test_unknown_area_lists_what_is_covered(desk):
    assert "Areas covered" in tools.run(desk, "find_homes", {"areas": ["Dallas"]}).text


def test_a_landmark_maps_to_the_closest_area(desk):
    result = tools.run(desk, "find_homes", {"areas": ["Zilker Park"]})
    assert "South Lamar" in result.text


def test_no_match_suggests_changes(desk):
    result = tools.run(desk, "find_homes", {"price_max": 250_000, "beds_min": 5, "features": ["pool"], "deal": "sale"})
    assert result.block["type"] == "empty"


@pytest.mark.parametrize("reference", ["first", "1", "the first one"])
def test_positions_refer_to_the_last_list(desk, reference):
    tools.run(desk, "find_homes", {})
    first = desk.shown[0]
    assert desk.home(reference).id == first


def test_this_home_is_the_open_page(desk):
    desk.page_home = "PL-120"
    assert tools.run(desk, "show_home", {"home": "this home"}).block["home"]["id"] == "PL-120"


def test_compare_needs_two(desk):
    assert "two to four" in tools.run(desk, "compare_homes", {"homes": ["PL-101", "PL-101"]}).text
    block = tools.run(desk, "compare_homes", {"homes": "PL-101, PL-102"}).block
    assert [h["home"]["id"] for h in block["homes"]] == ["PL-101", "PL-102"]


def test_ranking_what_if_leaves_the_profile_alone(commuter):
    tools.run(commuter, "rank_homes", {"beds_min": 3, "price_max": 700_000})
    shown = list(commuter.shown)
    result = tools.run(commuter, "rank_homes", {"trips": 1})
    assert set(commuter.shown) == set(shown)
    assert result.block["settings"]["places"] == [{"name": "Work", "trips": 1}]
    assert result.block["changes"]
    assert commuter.profile.places[0].trips == 5


def test_affordability_asks_instead_of_guessing(desk):
    text = tools.run(desk, "affordability", {"income": "120k"}).text
    assert "monthly debt payments" in text and "savings" in text


def test_places_are_capped_and_replaced(desk):
    for i in range(5):
        tools.run(desk, "add_place", {"name": f"Spot {i}", "where": "UT"})
    assert "already 5" in tools.run(desk, "add_place", {"name": "Sixth", "where": "UT"}).text
    tools.run(desk, "add_place", {"name": "spot 0", "where": "Mueller", "trips": 2})
    assert len(desk.profile.places) == 5 and desk.profile.places[-1].trips == 2


def test_wishes_use_known_words(desk):
    tools.run(desk, "set_priorities", {"wishes": ["office", "backyard", "moat"], "hour_value": 45})
    assert desk.profile.wishes == ["home office", "yard"] and desk.profile.hour_value == 45


def test_save_and_unsave(desk):
    tools.run(desk, "save_home", {"home": "PL-101"})
    assert desk.saved == ["PL-101"]
    tools.run(desk, "save_home", {"home": "PL-101", "saved": False})
    assert desk.saved == []


@pytest.mark.parametrize("name", [n for n in tools.TOOLS if n != "decline"])
def test_no_tool_crashes_on_empty_arguments(desk, name):
    assert tools.run(desk, name, {}).text


def test_unknown_tool_and_bad_arguments(desk):
    assert "no tool" in tools.run(desk, "fly", {}).text
    assert "not usable" in tools.run(desk, "find_homes", {"price_max": "cheap"}).text


def test_area_figures_leave_people_out(desk):
    block = tools.run(desk, "area_facts", {"areas": ["Mueller"]}).block
    assert set(block["areas"][0]) == {"name", "zip", "median_home_value", "median_rent", "median_year_built", "homes_for_sale"}  # fmt: skip


def test_invented_finances_are_not_used(desk):
    desk.said = "How much house can I afford?"
    text = tools.run(desk, "affordability", {"income": 80_000, "monthly_debts": 1000, "savings": 20_000}).text
    assert "Ask the user for" in text


@pytest.mark.parametrize(
    "said", ["120k a year, no debts, 80k in savings", "I make $10,000 a month with zero debt and $80,000 saved"]
)
def test_stated_finances_are_used(desk, said):
    desk.said = said
    result = tools.run(desk, "affordability", {"income": 120_000, "monthly_debts": 0, "savings": 80_000})
    assert result.block["type"] == "affordability"


@pytest.mark.parametrize(
    ("message", "kinds"),
    [
        ("3 bed houses under $600k", {"house", "townhouse"}),
        ("condos downtown", {"condo"}),
        ("how much house can I afford", set()),
    ],
)
def test_types_the_user_named_are_kept(message, kinds):
    assert set(tools.named_kinds(message)) == kinds


def test_what_the_user_says_beats_what_they_show(commuter):
    homes = [h.id for h in commuter.catalog.homes if h.deal == "sale"]
    for a, b in zip(homes[::2], homes[1:40:2], strict=False):
        first, second = (commuter.catalog.find(i) for i in (a, b))
        near, far = sorted((first, second), key=lambda h: abs(h.lat - 30.27469) + abs(h.lon + 97.74052))
        tools.run(commuter, "prefer_home", {"chosen": near.id, "over": far.id})
    learned = commuter.priorities().hour_value
    assert learned > 20
    commuter.profile.hour_value = 12
    assert commuter.priorities().hour_value == 12


def test_partner_makes_the_ranking_for_two(commuter):
    tools.run(
        commuter,
        "add_place",
        {"name": "Office", "where": "Dell Technologies, Round Rock", "who": "partner", "partner_name": "Sam"},
    )
    tools.run(commuter, "set_priorities", {"wishes": ["yard"], "who": "partner"})
    assert commuter.profile.partner.wishes == ["yard"] and commuter.profile.wishes == []
    block = tools.run(commuter, "rank_homes", {"beds_min": 3}).block
    assert block["type"] == "together" and block["names"] == ["You", "Sam"]
    assert block["fairest"] in [h["home"]["id"] for h in block["homes"]]


def test_ranking_says_how_solid_it_is(commuter):
    block = tools.run(commuter, "rank_homes", {"beds_min": 3}).block
    assert "of 100 tests" in block["verdict"] and sum(block["robustness"]["wins"].values()) == pytest.approx(
        1, abs=0.01
    )


def test_rent_or_buy(desk):
    block = tools.run(desk, "rent_or_buy", {"home": "PL-101"}).block
    assert block["rent_basis"].startswith("the middle rent") and len(block["rent"]) == block["years"]
    rental = next(h.id for h in desk.catalog.homes if h.deal == "rent")
    assert "for rent" in tools.run(desk, "rent_or_buy", {"home": rental}).text


@pytest.mark.parametrize(
    ("message", "where", "who"),
    [
        ("I work downtown and my partner Sam works at Dell in Round Rock.", "Dell, Round Rock", "partner"),
        ("I work downtown and my partner Sam works at Dell in Round Rock.", "downtown", "user"),
        ("My husband commutes to the airport and I go to the Domain.", "The Domain", "user"),
        ("my wife is at UT Austin, I'm at the Capitol", "UT Austin", "partner"),
        ("I work at the Texas Capitol", "Texas Capitol", None),
    ],
)
def test_whose_place(message, where, who):
    assert tools.whose_place(message, where) == who


def test_a_mixed_up_owner_is_corrected(desk):
    desk.message = "I work downtown and my partner Sam works at Dell in Round Rock."
    tools.run(desk, "add_place", {"name": "Work", "where": "downtown", "who": "partner"})
    tools.run(desk, "add_place", {"name": "Work", "where": "Dell Technologies, Round Rock", "who": "user"})
    assert desk.profile.places[0].where == "Downtown"
    assert desk.profile.partner.name == "Sam" and len(desk.profile.partner.places) == 1


def test_a_workplace_is_not_a_place_to_live(desk):
    desk.message = "I work downtown and my partner Sam works at Dell in Round Rock. Which home suits us both?"
    block = tools.run(desk, "find_homes", {"areas": ["Round Rock"]}).block
    assert not block["filters"].get("areas")
    desk.message = "I work at Dell. Show me homes in Round Rock."
    assert tools.run(desk, "find_homes", {"areas": ["Round Rock"]}).block["filters"]["areas"] == ["Round Rock"]
    assert tools.run(desk, "find_homes", {"areas": ["Austin", "Round Rock"]}).block["filters"].get("areas") is None


def test_two_people_can_ask_what_if(commuter):
    tools.run(commuter, "add_place", {"name": "Work", "where": "Dell Technologies, Round Rock", "who": "partner"})
    same = tools.run(commuter, "rank_homes", {"beds_min": 3, "trips": 5}).block
    less = tools.run(commuter, "rank_homes", {"beds_min": 3, "trips": 1}).block
    assert same["type"] == less["type"] == "together"
    assert less["homes"][0]["hours"][1] < same["homes"][0]["hours"][1]


def test_wishes_go_to_whoever_has_them(desk):
    desk.message = desk.said = "My partner Sam would love a yard, I'd like a home office. Best homes for us?"
    tools.run(desk, "set_priorities", {"wishes": ["yard", "home office"], "who": "partner"})
    assert (desk.profile.wishes, desk.profile.partner.wishes) == (["home office"], ["yard"])
    pool = tools.run(desk, "find_homes", {"features": ["yard", "home office"], "baths_min": 2, "beds_min": 3}).block
    assert not {"features", "baths_min", "beds_min"} & {k for k, v in pool["filters"].items() if v}


def test_a_price_is_not_a_monthly_limit(desk):
    desk.message = desk.said = "We can spend up to 550 thousand on a place with at least three bedrooms"
    result = tools.run(desk, "set_priorities", {"monthly_limit": 550000})
    assert result.failed and "find_homes" in result.text
    assert desk.profile.monthly_limit is None
    desk.message = desk.said = "We can spend up to $16,000 a month"
    assert not tools.run(desk, "set_priorities", {"monthly_limit": 16000}).failed
    assert desk.profile.monthly_limit == 16000


def test_a_husbands_commute_is_his(desk):
    desk.message = "My husband commutes to the airport and I go to the Domain. Find the best place to buy for both of us under 650k."
    tools.run(desk, "add_place", {"where": "Domain", "who": "user", "name": "Work"})
    tools.run(
        desk, "add_place", {"where": "Austin-Bergstrom International Airport", "who": "user", "name": "Husband's Work"}
    )
    assert [p.where for p in desk.profile.places] == ["The Domain"]
    assert [p.where for p in desk.profile.partner.places] == ["Austin-Bergstrom Airport"]
