"""Rank homes for two people who don't want the same things.

They share the money. Time and wishes are each person's own. For each person, regret is how much worse a home
is, in dollars a month by their own values, than the home that would suit them best.
"""

from dataclasses import asdict, dataclass

from .catalog import Home
from .decide import Priorities, Scored, rank
from .geo import Maps
from .money import Assumptions


@dataclass(frozen=True)
class Shared:
    home: Home
    monthly: int  # shared cost, with both people's driving
    total: int  # monthly cost plus both people's time and missing wishes
    regret: tuple[int, int]
    hours: tuple[float, float]
    missing: tuple[tuple[str, ...], tuple[str, ...]]

    def as_dict(self) -> dict:
        return asdict(self) | {"home": self.home.as_dict()}


def rank_together(homes: list[Home], wants: tuple[Priorities, Priorities], a: Assumptions, maps: Maps) -> list[Shared]:
    """Lowest total first."""
    if not homes:
        return []
    views = [{s.home.id: s for s in rank(homes, want, a, maps)} for want in wants]
    best = [min(s.life_cost for s in view.values()) for view in views]
    rows = []
    for home in homes:
        mine, theirs = views[0][home.id], views[1][home.id]
        monthly = mine.monthly + theirs.parts.get("Driving", 0)
        own = _own(mine, wants[0]) + _own(theirs, wants[1])
        rows.append(
            Shared(
                home,
                monthly,
                round(monthly + own),
                (mine.life_cost - best[0], theirs.life_cost - best[1]),
                (mine.hours, theirs.hours),
                (tuple(mine.missing), tuple(theirs.missing)),
            )
        )
    return sorted(rows, key=lambda r: (r.total, r.home.id))


def _own(scored: Scored, want: Priorities) -> float:
    return scored.hours * want.hour_value + scored.lacking


def fairest(rows: list[Shared]) -> Shared:
    """The home whose worse-off person gives up the least."""
    return min(rows, key=lambda r: (max(r.regret), r.total))


def explain(row: Shared, names: tuple[str, str]) -> str:
    """Who gives up what at this home. A name of "you" gets matching grammar."""
    if max(row.regret) < 50:
        return f"{row.home.address} suits you both about as well as anything here."
    worse, better = (0, 1) if row.regret[0] >= row.regret[1] else (1, 0)
    verb, own = ("give", "your") if names[worse] == "you" else ("gives", "their")
    text = f"At {row.home.address}, {names[worse]} {verb} up about ${row.regret[worse]:,} a month against {own} own favorite"
    if row.regret[better] < 50:
        return f"{text}, and it is close to ideal for {names[better]}."
    return f"{text}, and {names[better]} about ${row.regret[better]:,}."
