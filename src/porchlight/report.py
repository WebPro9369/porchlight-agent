"""What goes on the one-page report: the homes that came first, and what would change that.

The second part is found by trying. Each thing that could change is moved in small steps, the homes are ranked again, and the
first step that puts another home on top is reported. So every line is a fact about the ranking, not a guess about the buyer.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from . import offer
from .catalog import Home
from .decide import Priorities, score
from .geo import Maps
from .money import Assumptions

SHOWN = 3
MOST_CHANGES = 5
MOST_CUT = 0.2  # a home that needs a deeper price cut than this to win isn't worth a line
RATE_REACH = 2.0  # percentage points either way
HOUR_REACH = 150
TRIPS_REACH = 7


@dataclass(frozen=True)
class Case:
    """Everything the order of the homes depends on. `wants` holds one or two people, the user first."""

    homes: tuple[Home, ...]
    wants: tuple[Priorities, ...]
    money: Assumptions
    maps: Maps

    @property
    def limit(self) -> int | None:
        return self.wants[0].monthly_limit

    @property
    def roomiest(self) -> int:
        return max(h.sqft for h in self.homes)

    def order(self) -> list[offer.Side]:
        """Best first. Homes over the monthly limit go last, as in every ranking."""
        sides = [offer.side(h, self.wants, self.money, self.maps, self.roomiest) for h in self.homes]
        return sorted(sides, key=lambda s: (bool(self.limit) and s.monthly > self.limit, round(s.total), s.home.id))

    def mine(self, **changes) -> "Case":
        return replace(self, wants=(replace(self.wants[0], **changes), *self.wants[1:]))


def _first_flip(values: Iterable[float], case: Callable[[float], Case], best: str) -> tuple[float, Home] | None:
    for value in values:
        if (leader := case(value).order()[0].home).id != best:
            return value, leader
    return None


def _nearest(now: float, *found: tuple[float, Home] | None) -> tuple[float, Home] | None:
    return min((f for f in found if f), key=lambda f: abs(f[0] - now), default=None)


def changes(case: Case, order: list[offer.Side]) -> list[dict]:
    """The smallest change of each kind that would put another home first, likeliest to matter first."""
    best = order[0].home
    finders = (_limit, _bedrooms, _space, _price, _hour, _trips, _rate, _wish)
    return [{"kind": f.__name__[1:], "text": text} for f in finders if (text := f(case, order, best))]


def _price(case: Case, order: list[offer.Side], best: Home) -> str | None:
    nearest = None
    for one in order[1:]:
        if one.home.deal != "sale":
            continue
        rooms = [order[0].total - one.total] + ([case.limit - one.monthly] if case.limit else [])
        price = offer.highest_price(one.home.price, min(rooms), case.money)
        if price and price < one.home.price and price >= one.home.price * (1 - MOST_CUT):
            cut = one.home.price - price
            nearest = min(nearest or (cut, one.home, price), (cut, one.home, price), key=lambda x: x[0])
    if nearest is None:
        return None
    cut, home, price = nearest
    return f"{home.address} would come first at ${price:,} or less. That is ${cut:,} below the asking price."


def _limit(case: Case, order: list[offer.Side], best: Home) -> str | None:
    if not case.limit:
        return None
    if order[0].monthly > case.limit:
        return f"Every home here is over your ${case.limit:,} monthly limit. {best.address} is over by ${order[0].monthly - case.limit:,}."
    leader = case.mine(monthly_limit=None).order()[0]
    if leader.home.id == best.id:
        return None
    return f"Without your ${case.limit:,} monthly limit, {leader.home.address} would come first, at ${leader.monthly:,} a month."


def _bedrooms(case: Case, order: list[offer.Side], best: Home) -> str | None:
    """Rankings don't count bedrooms, so a page that leaves them out would hide the most common reason to choose otherwise."""
    if not (more := [h.beds for h in case.homes if h.beds > best.beds]):
        return None
    need = min(more)
    leader = next(s for s in order if s.home.beds >= need)
    over = f", which is over your ${case.limit:,} limit" if case.limit and leader.monthly > case.limit else ""
    return f"If you need {need} bedrooms, {leader.home.address} comes first, at ${leader.monthly:,} a month{over}. {best.address} has {best.beds}."


def _space(case: Case, order: list[offer.Side], best: Home) -> str | None:
    roomier = [s for s in order[1:] if s.home.sqft - best.sqft >= 100 and not (case.limit and s.monthly > case.limit)]
    if not roomier or (case.limit and order[0].monthly > case.limit):
        return None
    one = min(roomier, key=lambda s: s.total)
    more = " more than now" if any(w.space_value for w in case.wants) else ""
    return (
        f"{one.home.address} has {one.home.sqft - best.sqft:,} sqft more space. It would come first if that were worth"
        f" ${round(one.total - order[0].total):,} a month{more} to you."
    )


def _hour(case: Case, order: list[offer.Side], best: Home) -> str | None:
    now = case.wants[0].hour_value
    if not case.wants[0].places:
        return None

    def at(value: float) -> Case:
        return case.mine(hour_value=value)

    up = _first_flip(range(int(now) + 1, HOUR_REACH + 1), at, best.id)
    down = _first_flip(range(int(-(-now // 1)) - 1, -1, -1), at, best.id)
    if not (found := _nearest(now, up, down)):
        return None
    return (
        f"If an hour of your time were worth ${found[0]:g}, instead of ${now:g}, {found[1].address} would come first."
    )


def _trips(case: Case, order: list[offer.Side], best: Home) -> str | None:
    places, options = case.wants[0].places, []
    for i, place in enumerate(places):

        def at(trips: float, i: int = i) -> Case:
            return case.mine(places=tuple(replace(p, trips=trips) if i == j else p for j, p in enumerate(places)))

        up = _first_flip([n for n in range(TRIPS_REACH + 1) if n > place.trips], at, best.id)
        down = _first_flip([n for n in range(TRIPS_REACH, -1, -1) if n < place.trips], at, best.id)
        if found := _nearest(place.trips, up, down):
            options.append((abs(found[0] - place.trips), place, *found))
    if not options:
        return None
    _, place, trips, home = min(options, key=lambda o: o[0])
    made = "no trips" if not trips else "one trip" if trips == 1 else f"{trips:g} trips"
    return f"With {made} a week to {place.name}, instead of {place.trips:g}, {home.address} would come first."


def _rate(case: Case, order: list[offer.Side], best: Home) -> str | None:
    if all(s.home.deal == "rent" for s in order):
        return None
    now = case.money.rate

    def at(rate: float) -> Case:
        return replace(case, money=replace(case.money, rate=rate))

    steps = [round(n * 0.05, 2) for n in range(1, round(RATE_REACH / 0.05) + 1)]
    up = _first_flip([round(now + s, 2) for s in steps], at, best.id)
    down = _first_flip([round(now - s, 2) for s in steps if now - s >= 0.5], at, best.id)
    if not (found := _nearest(now, up, down)):
        return None
    rate, home = found
    over = (
        case.limit
        and next(s for s in at(rate).order() if s.home.id == best.id).monthly > case.limit >= order[0].monthly
    )
    why = f", because {best.address} would pass your monthly limit" if over else ""
    return f"At a mortgage rate of {rate:g}%, instead of {now:g}%, {home.address} would come first{why}."


def _wish(case: Case, order: list[offer.Side], best: Home) -> str | None:
    wishes = case.wants[0].wishes
    for wish in wishes:
        leader = case.mine(wishes=tuple(w for w in wishes if w != wish)).order()[0].home
        if leader.id != best.id:
            return f"If you can do without the {wish}, {leader.address} would come first."
    return None


def tested(case: Case) -> str:
    """What was tried, for when nothing moved the result."""
    parts = []
    if case.wants[0].places:
        parts += [f"an hour of your time from $0 to ${HOUR_REACH}", f"0 to {TRIPS_REACH} trips a week to each place"]
    if any(h.deal == "sale" for h in case.homes):
        parts += [f"mortgage rates {RATE_REACH:g} points up and down", f"price cuts up to {MOST_CUT:.0%} on the others"]
    if case.wants[0].wishes:
        parts.append("each wish left out")
    if not parts:
        return "Save the places you go each week. Travel time can change which home comes first."
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"Nothing tried puts another home first. That includes {listed}."


def answer(block: dict, most: int = 1) -> str:
    """The report in a few sentences, for the chat."""
    lines = [block["headline"], block["why"], *(c["text"] for c in block["changes"][:most])]
    lines.append(block["tested"])
    lines.append("You can download the full page as a PDF.")
    return " ".join(line for line in lines if line)


def gaps(home: Home, best: Home, case: Case, partner: str = "") -> str:
    """One sentence on what choosing this home over the best one costs and gains, counting everyone who is buying."""
    names = ("your", f"{partner}'s") if len(case.wants) > 1 else ("",)
    a, b = (offer.side(h, case.wants, case.money, case.maps, case.roomiest) for h in (home, best))
    gap = a.monthly - b.monthly
    parts = []
    for who, want in zip(names, case.wants, strict=True):
        ours, other = (score(h, want, case.money, case.maps).hours for h in (home, best))
        if abs(hours := round(ours - other, 1)) >= 0.5:
            travel = f"of {who} travel" if who else "of travel"
            parts.append(f"{abs(hours):g} {'more' if hours > 0 else 'fewer'} hours {travel} a month")
    if abs(room := home.sqft - best.sqft) >= 100:
        parts.append(f"{abs(room):,} sqft {'more' if room > 0 else 'less'} space")
    wishes = list(dict.fromkeys(w for want in case.wants for w in want.wishes))
    lacks = [w for w in wishes if w in best.features and w not in home.features]
    gains = [w for w in wishes if w in home.features and w not in best.features]
    cost = f"costs ${abs(gap):,} {'more' if gap > 0 else 'less'} a month" if gap else "costs the same a month"
    listed = _and(parts)
    text = f"{home.address} {cost}" + (f", with {listed}" if parts else "") + "."
    text += f" It lists {_and(gains)}, and the first home doesn't." if gains else ""
    return text + (f" It doesn't list {_and(lacks, 'or')}, and the first home does." if lacks else "")


def _and(words: list[str], last: str = "and") -> str:
    return f" {last} ".join(filter(None, [", ".join(words[:-1]), *words[-1:]]))
