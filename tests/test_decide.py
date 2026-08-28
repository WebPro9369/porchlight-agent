from dataclasses import replace

from porchlight import decide
from porchlight.decide import Place, Priorities
from porchlight.money import Assumptions

WORK = Place("Work", 30.27469, -97.74052, 5)
MONEY = Assumptions()


def pool(catalog, count=30):
    return [h for h in catalog.homes if h.deal == "sale"][:count]


def test_best_home_has_the_lowest_life_cost(catalog, maps):
    ranked = decide.rank(pool(catalog), Priorities(places=(WORK,)), MONEY, maps)
    assert ranked[0].life_cost == min(s.life_cost for s in ranked)
    assert "Best overall" in ranked[0].badges


def test_life_cost_adds_up(catalog, maps):
    want = Priorities(
        places=(WORK,), hour_value=30, wishes=("pool", "garage"), wish_values=(("pool", 100), ("garage", 60))
    )
    for s in decide.rank(pool(catalog), want, MONEY, maps):
        assert s.life_cost == round(
            s.monthly + s.hours * 30 + 100 * ("pool" in s.missing) + 60 * ("garage" in s.missing)
        )


def test_dearer_time_never_lengthens_the_winning_commute(catalog, maps):
    hours = [
        decide.rank(pool(catalog), Priorities(places=(WORK,), hour_value=v), MONEY, maps)[0].hours
        for v in (0, 20, 60, 150, 300)
    ]
    assert hours == sorted(hours, reverse=True)


def test_tipping_point_really_flips_the_order(catalog, maps):
    want, flips = Priorities(places=(WORK,), hour_value=20), 0
    ranked = decide.rank(pool(catalog), want, MONEY, maps)
    for other in ranked[1:]:
        tip = decide.tipping_point(ranked[0], other)
        if not tip:
            continue
        step = 2 if tip["direction"] == "above" else -2
        pair = [ranked[0].home, other.home]
        if tip["hour_value"] + step < 0:
            continue
        past = decide.rank(pair, replace(want, hour_value=tip["hour_value"] + step), MONEY, maps)
        assert past[0].home.id == other.home.id
        flips += 1
    assert flips


def test_homes_over_the_limit_go_last(catalog, maps):
    ranked = decide.rank(pool(catalog), Priorities(monthly_limit=4000), MONEY, maps)
    over = [s.over_limit > 0 for s in ranked]
    assert True in over and False in over
    assert over == sorted(over)


def test_beaten_by_is_worse_on_nothing(catalog, maps):
    ranked = {s.home.id: s for s in decide.rank(pool(catalog, 80), Priorities(places=(WORK,)), MONEY, maps)}
    beaten = [s for s in ranked.values() if s.beaten_by]
    assert beaten
    for s in beaten:
        winner = ranked[s.beaten_by]
        assert winner.monthly <= s.monthly and winner.hours <= s.hours and winner.home.sqft >= s.home.sqft


def test_nothing_to_rank(maps):
    assert decide.rank([], Priorities(), MONEY, maps) == []
