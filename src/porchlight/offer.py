"""The most a home is worth to one buyer, and what a seller could do instead of cutting the price.

This is not market value. It is the price at which the home stops being better, for this buyer, than the best other home
they could have. Both homes are measured the way the ranking measures them: monthly cost, travel time and missing wishes.

Only the loan follows the price you agree on. Tax, insurance and upkeep stay at what they are for the asking price, because
the tax office values a home itself, and a discount doesn't make a roof cheaper to insure or repair.
"""

import random
from dataclasses import dataclass, replace

from .catalog import Home
from .decide import Priorities, score
from .geo import Maps
from .money import CLOSING_COSTS, Assumptions, down_payment, housing_cost, ownership_cost
from .robust import (
    DRAWS,
    HOUR_SPREAD,
    INSURANCE_SPREAD,
    RATE_POINTS,
    TAX_POINTS,
    TRAFFIC_SPREAD,
    UPKEEP_SPREAD,
    UTILITY_SPREAD,
    spread,
)

POINT_COST = 0.01  # of the loan
POINT_CUT = 0.25  # percentage points off the rate for each point: a common example, and lenders differ
MOST_POINTS = 3
USUAL_CREDIT = 0.02  # of the price, for the example when no credit was named
USUAL_CUT = 0.5  # percentage points, for the example when no rate was named
STEP = 1000  # prices are rounded down to this


@dataclass(frozen=True)
class Side:
    """One home as the buyers see it, in dollars a month."""

    home: Home
    monthly: int
    driving: int
    time: float  # travel hours times what they are worth, for everyone buying
    lacking: float

    @property
    def total(self) -> float:
        return self.monthly + self.time + self.lacking


def side(home: Home, wants: tuple[Priorities, ...], a: Assumptions, maps: Maps, roomiest: int) -> Side:
    views = [score(home, want, a, maps, roomiest) for want in wants]
    driving = sum(v.parts.get("Driving", 0) for v in views)
    time = sum(v.hours * want.hour_value for v, want in zip(views, wants, strict=True))
    monthly = sum(housing_cost(home, a).values()) + driving
    return Side(home, monthly, driving, time, sum(v.lacking for v in views))


def loan_cost(price: float, a: Assumptions) -> float:
    parts = ownership_cost(price, a)
    return parts["Loan payment"] + parts.get("Mortgage insurance", 0)


def highest_price(asking: float, room: float, a: Assumptions) -> int | None:
    """The highest price whose loan costs at most `room` dollars a month more than at the asking price."""
    target = loan_cost(asking, a) + room
    if target < 0:
        return None
    low, high = 0.0, asking * 3
    for _ in range(40):
        middle = (low + high) / 2
        low, high = (middle, high) if loan_cost(middle, a) <= target else (low, middle)
    return int((low + 0.01) // STEP * STEP) or None


@dataclass(frozen=True)
class Ceiling:
    price: int | None  # None when no price would do
    held_by: str  # "rival", or "limit" when the monthly limit stops them sooner
    low: int | None  # eight in ten tests of the assumptions fall between these two
    high: int | None


def ceiling(home: Side, rival: Side, a: Assumptions, monthly_limit: int | None) -> Ceiling:
    def solve(ours: float, theirs: float, our_month: float, their_month: float, drawn: Assumptions):
        rooms = {"rival": theirs - ours}
        if monthly_limit:
            rooms["limit"] = monthly_limit - our_month
            if their_month > monthly_limit:  # A home they can't pay for is no alternative.
                del rooms["rival"]
        held_by = min(rooms, key=rooms.get)
        found = highest_price(home.home.price, rooms[held_by], drawn)
        # Rounding down must not turn a home that wins at the asking price into one that doesn't.
        return (max(found or 0, home.home.price) if rooms[held_by] >= 0 else found), held_by

    price, held_by = solve(home.total, rival.total, home.monthly, rival.monthly, a)
    rng, found = random.Random(1), []
    for _ in range(DRAWS):
        rate = max(0.5, a.rate + RATE_POINTS * rng.gauss(0, 1))
        tax = max(0.0, a.property_tax + TAX_POINTS * rng.gauss(0, 1))
        hours = spread(HOUR_SPREAD, rng.gauss(0, 1)) * spread(TRAFFIC_SPREAD, rng.gauss(0, 1))
        totals, months = [], []
        for s in (home, rival):
            upkeep = spread(UPKEEP_SPREAD, rng.gauss(0, 1))
            drawn = replace(
                a, rate=rate, property_tax=tax, insurance=a.insurance * spread(INSURANCE_SPREAD, rng.gauss(0, 1)),
                upkeep_house=a.upkeep_house * upkeep, upkeep_shared=a.upkeep_shared * upkeep,
                utilities_per_sqft=a.utilities_per_sqft * spread(UTILITY_SPREAD, rng.gauss(0, 1)),
            )  # fmt: skip
            months.append(sum(housing_cost(s.home, drawn).values()) + s.driving)
            totals.append(months[-1] + s.time * hours + s.lacking)
        found.append(solve(*totals, *months, drawn)[0] or 0)
    found.sort()
    low, high = found[DRAWS // 10], found[-DRAWS // 10]
    return Ceiling(price, held_by, low or None, high or None)


def most_credit(price: float, a: Assumptions) -> int:
    """The largest seller credit that loans sold to Fannie Mae allow on a home to live in."""
    borrowed = 1 - down_payment(price, a) / price
    return round(price * (0.03 if borrowed > 0.9 else 0.06 if borrowed > 0.75 else 0.09))


def ways(price: float, credit: int, rate: float, a: Assumptions) -> list[dict]:
    """What the same money from the seller does in each form, and what a lower rate alone would do."""
    before, loan = loan_cost(price, a), price - down_payment(price, a)
    cut = max(0, price - credit)
    rows = [{
        "kind": "price", "monthly": round(before - loan_cost(cut, a)), "rate": None,
        "cash": round(down_payment(price, a) - down_payment(cut, a)),
    }]  # fmt: skip
    if loan > 0:
        points = min(MOST_POINTS, credit / (loan * POINT_COST))
        lower = max(0.0, round(a.rate - points * POINT_CUT, 2))
        rows.append({
            "kind": "points", "monthly": round(before - loan_cost(price, replace(a, rate=lower))), "rate": lower,
            "cash": round(max(0, min(credit - points * loan * POINT_COST, price * CLOSING_COSTS))),
        })  # fmt: skip
    rows.append({"kind": "closing", "monthly": 0, "rate": None, "cash": round(min(credit, price * CLOSING_COSTS))})
    if loan > 0:
        saved = round(before - loan_cost(price, replace(a, rate=rate)))
        rows.append({"kind": "rate", "monthly": saved, "rate": rate, "cash": 0})
    return rows


def notes(a: Assumptions) -> list[str]:
    down = "Your down payment stays the same." if a.down_payment is not None else (
        f"The down payment stays at {a.down_percent:g}% of the price, so a higher price also takes more cash."
    )  # fmt: skip
    return [
        "This is what the home is worth to you against your next-best option. It is not a market value or an appraisal.",
        f"Only the loan changes with the price. Tax, insurance and upkeep stay as they are at the asking price. {down}",
        f"One point costs {POINT_COST:.0%} of the loan and is taken to lower the rate by {POINT_CUT:g}, at most {MOST_POINTS} points."
        " Lenders differ, so ask for a quote. Points only pay off if you keep the loan long enough.",
        "A credit can only pay for closing costs and points, so anything above those is lost.",
        "The credit limit is Fannie Mae's for a home you live in: 3%, 6% or 9% of the price, depending on the down payment."
        " Other loans have their own.",
    ]
