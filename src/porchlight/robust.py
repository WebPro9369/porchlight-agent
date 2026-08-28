"""How far a ranking can be trusted.

The ranking rests on assumptions: the rate at closing, tax, insurance, upkeep, traffic, and what an hour is
really worth. This draws them again many times and counts how often each home still comes first. Some
assumptions move every home together, such as the rate. Others differ from home to home, such as repairs.
"""

import random
from dataclasses import dataclass, replace

from .decide import Priorities, Scored
from .money import Assumptions, housing_cost

DRAWS = 400

# Spread of each assumption. Shared ones hit every home alike in a draw; the rest are drawn for each home.
RATE_POINTS = 0.4  # standard deviation, percentage points
TAX_POINTS = 0.12
HOUR_SPREAD = 0.3  # standard deviations of logarithms from here on
TRAFFIC_SPREAD = 0.12
INSURANCE_SPREAD = 0.25
UPKEEP_SPREAD = 0.35
UTILITY_SPREAD = 0.2

LABELS = {"rate": "the mortgage rate", "hour": "what an hour is worth to you", "traffic": "traffic"}


@dataclass(frozen=True)
class Robustness:
    draws: int
    wins: dict[str, float]  # home id to the share of draws in which it came first
    hinges_on: str | None  # the shared assumption that moves the leader's share the most, if any does

    def as_dict(self) -> dict:
        return {"draws": self.draws, "wins": self.wins, "hinges_on": self.hinges_on}


def stress(ranked: list[Scored], want: Priorities, a: Assumptions, seed: int = 1) -> Robustness:
    homes = [s for s in ranked if not s.over_limit] or ranked
    rng = random.Random(seed)
    wins = dict.fromkeys((s.home.id for s in ranked), 0)
    history: list[tuple[dict[str, float], bool]] = []
    for _ in range(DRAWS):
        shared = {"rate": rng.gauss(0, 1), "hour": rng.gauss(0, 1), "traffic": rng.gauss(0, 1)}
        rate = max(0.5, a.rate + RATE_POINTS * shared["rate"])
        tax = max(0.0, a.property_tax + TAX_POINTS * rng.gauss(0, 1))
        hour = want.hour_value * _spread(HOUR_SPREAD, shared["hour"])
        slow = _spread(TRAFFIC_SPREAD, shared["traffic"])
        best, lowest = None, float("inf")
        for s in homes:
            upkeep = _spread(UPKEEP_SPREAD, rng.gauss(0, 1))
            drawn = replace(
                a,
                rate=rate,
                property_tax=tax,
                insurance=a.insurance * _spread(INSURANCE_SPREAD, rng.gauss(0, 1)),
                upkeep_house=a.upkeep_house * upkeep,
                upkeep_shared=a.upkeep_shared * upkeep,
                utilities_per_sqft=a.utilities_per_sqft * _spread(UTILITY_SPREAD, rng.gauss(0, 1)),
            )
            cost = sum(housing_cost(s.home, drawn).values()) + s.parts.get("Driving", 0)
            cost += s.hours * slow * hour + s.lacking
            if cost < lowest:
                best, lowest = s.home.id, cost
        wins[best] += 1
        history.append((shared, best == ranked[0].home.id))
    return Robustness(DRAWS, {home: round(count / DRAWS, 3) for home, count in wins.items()}, _hinge(history))


def _spread(deviation: float, z: float) -> float:
    """A factor around 1, never negative."""
    return 2.718281828 ** (deviation * z)


def _hinge(history: list[tuple[dict[str, float], bool]]) -> str | None:
    """Compare the leader's share when an assumption is in its top third and its bottom third."""
    third, swings = len(history) // 3, {}
    for name in LABELS:
        order = sorted(history, key=lambda entry: entry[0][name])
        low, high = order[:third], order[-third:]
        swings[name] = abs(sum(won for _, won in high) - sum(won for _, won in low)) / third
    name = max(swings, key=swings.get)
    return name if swings[name] >= 0.15 else None


def verdict(ranked: list[Scored], found: Robustness) -> str:
    leader = ranked[0]
    share = round(found.wins[leader.home.id] * 100)
    strength = "a clear winner" if share >= 80 else "a likely winner" if share >= 60 else "a close call"
    text = f"{leader.home.address} is {strength}: still best in {share} of 100 tests of the assumptions."
    rival = max((s for s in ranked[1:]), key=lambda s: found.wins[s.home.id], default=None)
    if rival and share < 80:
        text += f" {rival.home.address} is best in {round(found.wins[rival.home.id] * 100)}."
    if found.hinges_on:
        text += f" It depends most on {LABELS[found.hinges_on]}."
    return text
