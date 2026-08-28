from dataclasses import replace

import pytest

from porchlight import decide, robust
from porchlight.decide import Place, Priorities
from porchlight.money import Assumptions

WANT = Priorities(places=(Place("Work", 30.27469, -97.74052, 5),))
MONEY = Assumptions()


@pytest.fixture(scope="module")
def ranked(catalog, maps):
    homes = [h for h in catalog.homes if h.deal == "sale" and h.beds == 3 and h.price < 700_000]
    return decide.rank(homes, WANT, MONEY, maps)[:6]


def test_shares_add_up_and_repeat(ranked):
    found = robust.stress(ranked, WANT, MONEY)
    assert sum(found.wins.values()) == pytest.approx(1, abs=0.01)
    assert found == robust.stress(ranked, WANT, MONEY)


def test_a_home_that_is_far_cheaper_is_a_clear_winner(ranked):
    bargain = replace(ranked[0].home, id="PL-1", price=ranked[0].home.price // 2)
    pair = decide.rank([bargain, ranked[1].home], WANT, MONEY, _maps())
    found = robust.stress(pair, WANT, MONEY)
    assert found.wins["PL-1"] > 0.98
    assert "clear winner" in robust.verdict(pair, found)


def test_twins_are_a_close_call(ranked):
    twin = replace(ranked[0].home, id="PL-1")
    pair = decide.rank([ranked[0].home, twin], WANT, MONEY, _maps())
    found = robust.stress(pair, WANT, MONEY)
    assert 0.4 < found.wins["PL-1"] < 0.6
    assert "close call" in robust.verdict(pair, found)


def test_a_home_over_the_limit_never_wins(ranked):
    want = replace(WANT, monthly_limit=ranked[0].monthly + 1)
    again = decide.rank([s.home for s in ranked], want, MONEY, _maps())
    found = robust.stress(again, want, MONEY)
    assert all(found.wins[s.home.id] == 0 for s in again if s.over_limit)


def _maps():
    from porchlight.geo import Maps

    return Maps()
