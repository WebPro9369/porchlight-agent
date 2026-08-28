import pytest

from porchlight.horizon import YEARS, balance, compare
from porchlight.money import Assumptions, payment

A = Assumptions(rate=6)


def test_balance_starts_full_and_ends_at_zero():
    assert balance(300_000, 6, 30, 0) == pytest.approx(300_000)
    assert balance(300_000, 6, 30, 359) == pytest.approx(payment(300_000, 6, 30) / 1.005, rel=1e-6)
    assert balance(300_000, 6, 30, 360) == 0
    assert balance(300_000, 0, 30, 180) == 150_000


def test_faster_growth_breaks_even_sooner():
    found = compare(450_000, 0, 1.0, 2800, A)
    never = YEARS + 1
    even = [found.break_even[case] or never for case in ("flat", "slow", "steady")]
    assert even == sorted(even, reverse=True)
    assert even[2] < never


def test_cheap_rent_wins():
    assert set(compare(600_000, 0, 1.0, 900, A).break_even.values()) == {None}


def test_buying_loses_in_the_first_year():
    found = compare(450_000, 0, 1.0, 2800, A)
    assert found.buy["flat"][0] > found.rent[0]
