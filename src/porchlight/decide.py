"""Rank homes by what they cost you in money and in time.

Each home gets one number, its life cost:

    monthly cost + travel hours x what an hour is worth to you + a charge for each missing wish

Because everything is in dollars a month, any difference between two homes can be explained, and the
point where the order flips can be worked out exactly.
"""

from dataclasses import asdict, dataclass, field

from .catalog import Home
from .geo import Maps, Spot
from .money import WEEKS_PER_MONTH, Assumptions, housing_cost

DEFAULT_HOUR = 20.0  # dollars an hour of travel is worth, until the user says or shows otherwise
DEFAULT_WISH = 75.0  # dollars a month one wish is worth


@dataclass(frozen=True)
class Place:
    """Somewhere the user goes regularly."""

    name: str
    lat: float
    lon: float
    trips: float = 5  # round trips a week

    @property
    def spot(self) -> Spot:
        return Spot(self.name, self.lat, self.lon)


@dataclass(frozen=True)
class Priorities:
    places: tuple[Place, ...] = ()
    hour_value: float = DEFAULT_HOUR
    wishes: tuple[str, ...] = ()
    wish_values: tuple[tuple[str, float], ...] = ()  # wishes worth something other than the default
    space_value: float = 0.0  # dollars a month for 100 sqft; 0 leaves space out
    monthly_limit: int | None = None

    def worth(self, wish: str) -> float:
        return dict(self.wish_values).get(wish, DEFAULT_WISH)


@dataclass
class Scored:
    home: Home
    parts: dict[str, int]
    travel: list[dict]
    hours: float
    missing: list[str]
    life_cost: int
    lacking: int = 0  # dollars charged for missing wishes and for having less space
    over_limit: int = 0
    badges: list[str] = field(default_factory=list)
    beaten_by: str | None = None

    @property
    def monthly(self) -> int:
        return sum(self.parts.values())

    def as_dict(self) -> dict:
        return asdict(self) | {"home": self.home.as_dict(), "monthly": self.monthly}


def travel_for(home: Home, places: tuple[Place, ...], maps: Maps) -> list[dict]:
    spot = Spot(home.address, home.lat, home.lon)
    rows = []
    for place in places:
        trip = maps.route(spot, place.spot)
        rows.append({
            "place": place.name, "lat": place.lat, "lon": place.lon, "trips": place.trips,
            "miles": trip.miles, "minutes": trip.minutes, "estimated": trip.estimated,
            "hours_month": round(2 * trip.minutes * place.trips * WEEKS_PER_MONTH / 60, 1),
            "path": [list(point) for point in trip.path],
        })  # fmt: skip
    return rows


def score(home: Home, want: Priorities, a: Assumptions, maps: Maps, roomiest: int = 0) -> Scored:
    travel = travel_for(home, want.places, maps)
    miles = sum(2 * t["miles"] * t["trips"] * WEEKS_PER_MONTH for t in travel)
    hours = round(sum(t["hours_month"] for t in travel), 1)
    parts = housing_cost(home, a)
    if miles:
        parts["Driving"] = round(miles * a.cost_per_mile)
    missing = [wish for wish in want.wishes if wish not in home.features]
    monthly = sum(parts.values())
    lacking = sum(want.worth(wish) for wish in missing) + max(0, roomiest - home.sqft) / 100 * want.space_value
    life = round(monthly + hours * want.hour_value + lacking)
    over = max(0, monthly - want.monthly_limit) if want.monthly_limit else 0
    return Scored(home, parts, travel, hours, missing, life, round(lacking), over)


def rank(homes: list[Home], want: Priorities, a: Assumptions, maps: Maps) -> list[Scored]:
    """Best first. Homes over the monthly limit go last, however good they are otherwise."""
    roomiest = max((home.sqft for home in homes), default=0)
    scored = [score(home, want, a, maps, roomiest) for home in homes]
    scored.sort(key=lambda s: (s.over_limit > 0, s.life_cost, s.home.id))
    if not scored:
        return []
    _badge(scored[0], "Best overall")
    _badge(min(scored, key=lambda s: s.monthly), "Lowest monthly cost")
    if want.places:
        _badge(min(scored, key=lambda s: s.hours), "Least travel")
    _badge(max(scored, key=lambda s: s.home.sqft), "Most space")
    for one in scored:
        one.beaten_by = next((other.home.id for other in scored if _beats(other, one)), None)
    return scored


def _badge(scored: Scored, text: str) -> None:
    scored.badges.append(text)


def _beats(a: Scored, b: Scored) -> bool:
    """True when a is at least as good as b on every count, and better on one."""
    pairs = [
        (a.monthly, b.monthly),
        (a.hours, b.hours),
        (len(a.missing), len(b.missing)),
        (-a.home.sqft, -b.home.sqft),
        (-a.home.beds, -b.home.beds),
    ]
    return all(x <= y for x, y in pairs) and any(x < y for x, y in pairs)


def tipping_point(first: Scored, second: Scored) -> dict | None:
    """The hourly value at which `second` overtakes `first`, if there is a sensible one."""
    if first.over_limit or second.over_limit:
        return None
    hours_saved = first.hours - second.hours
    if abs(hours_saved) < 0.5:
        return None
    value = (second.monthly - first.monthly + second.lacking - first.lacking) / hours_saved
    if not 0 < value <= 300:
        return None
    return {
        "home": second.home.id,
        "over": first.home.id,
        "hour_value": round(value),
        "direction": "above" if hours_saved > 0 else "below",
    }


def trade_off(first: Scored, second: Scored) -> str:
    """One sentence on what choosing `second` over `first` costs and gains."""
    gap = second.monthly - first.monthly
    money = f"costs ${abs(gap):,} {'more' if gap > 0 else 'less'} a month" if gap else "costs the same a month"
    hours = round(second.hours - first.hours, 1)
    time = f"{abs(hours):g} {'more' if hours > 0 else 'fewer'} hours of travel a month" if abs(hours) >= 0.5 else ""
    room = second.home.sqft - first.home.sqft
    space = f"{abs(room):,} sqft {'more' if room > 0 else 'less'} space" if abs(room) >= 100 else ""
    lacks = [w for w in second.missing if w not in first.missing]
    gains = [w for w in first.missing if w not in second.missing]
    wishes = [f"no {w}" for w in lacks] + [f"has {w}" for w in gains]
    extras = [part for part in (time, space, *wishes) if part]
    return f"{second.home.address} {money}" + (f", with {', '.join(extras)}" if extras else "") + "."


def moves(before: list[Scored], after: list[Scored]) -> dict[str, int]:
    """How many places each home rose (positive) or fell between two rankings."""
    old = {s.home.id: i for i, s in enumerate(before)}
    return {s.home.id: old[s.home.id] - i for i, s in enumerate(after) if s.home.id in old}
