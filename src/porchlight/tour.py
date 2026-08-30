"""A day of visiting homes: which ones, in what order, and what to check at each.

The order is the one with the least driving. When there isn't time for every home, the lowest-ranked go first. What to check
comes from the listing and from what the buyer said matters, so it differs from home to home.
"""

import re
from dataclasses import dataclass
from datetime import date
from itertools import pairwise, permutations

from .catalog import Home
from .geo import Maps, Spot, estimate

MOST_STOPS = 6
MOST_CHECKS = 5
START = 10 * 60  # minutes after midnight
EACH = 30  # minutes in a home
LONG_DRIVE = 20  # minutes: a regular trip this long is worth trying out
LONG_LISTED = 60  # days
AGING = 12  # years: roofs, cooling and water heaters are worth asking about from about here
LEAD_PAINT = 1978  # US homes older than this need a lead-paint disclosure


@dataclass(frozen=True)
class Leg:
    minutes: int
    miles: float
    path: tuple[tuple[float, float], ...]
    estimated: bool


@dataclass(frozen=True)
class Stop:
    home: Home
    arrive: int  # minutes after midnight
    leave: int
    drive: Leg | None  # from the stop before, or from the start


def at(home: Home) -> Spot:
    return Spot(home.address, home.lat, home.lon)


def _minutes(spots: list[Spot]) -> int:
    return sum(estimate(a, b).minutes for a, b in pairwise(spots))


def driving(homes: list[Home], start: Spot | None) -> int:
    """Estimated minutes on the road when homes are visited in this order."""
    return _minutes([*([start] if start else []), *map(at, homes)])


def order(homes: list[Home], start: Spot | None) -> list[Home]:
    """The order with the least driving. `homes` comes best first, which settles ties. Fine for up to MOST_STOPS homes."""
    return list(min(permutations(homes), key=lambda way: driving(list(way), start)))  # min keeps the first of equals


def _to_five(minute: int) -> int:
    return -(-minute // 5) * 5


def schedule(homes: list[Home], start: Spot | None, begin: int, each: int, maps: Maps) -> list[Stop]:
    """Times for each stop, rounded up to five minutes. Without a start, the first visit begins at `begin`."""
    stops, clock, here = [], begin, start
    for home in homes:
        drive = None
        if here:
            trip = maps.route(here, at(home))
            drive = Leg(trip.minutes, trip.miles, trip.path, trip.estimated)
            clock = _to_five(clock + trip.minutes)
        stops.append(Stop(home, clock, clock + each, drive))
        clock, here = clock + each, at(home)
    return stops


def fit(ranked: list[Home], start: Spot | None, begin: int, each: int, minutes: int | None, maps: Maps):
    """Stops that fit in the time, and the homes that don't. `ranked` is best first, and at least one home stays."""
    chosen, dropped = ranked[:MOST_STOPS], ranked[MOST_STOPS:]
    while True:
        stops = schedule(order(chosen, start), start, begin, each, maps)
        if minutes is None or len(chosen) == 1 or stops[-1].leave - begin <= minutes:
            return stops, dropped
        dropped = [chosen[-1], *dropped]
        chosen = chosen[:-1]


def checks(home: Home, missing: list[str], trips: list[tuple[str, int]], today: date | None = None) -> list[dict]:
    """What to look at and ask in this home, most useful first. `trips` are regular drives, with minutes."""
    found: list[tuple[str, str]] = []
    has, buying = set(home.features), home.deal == "sale"
    age = (today or date.today()).year - home.year_built

    for wish in missing:
        found.append(("look", f"{_question(wish)} You'd like one, and the listing doesn't mention it."))
    if trips and (longest := max(trips, key=lambda t: t[1]))[1] >= LONG_DRIVE:
        found.append(
            ("try", f"Drive to {longest[0]} at the hour you'd really go. The estimate is {longest[1]} minutes.")
        )
    if home.year_built < LEAD_PAINT:
        who = "seller" if buying else "landlord"
        found.append(
            (
                "ask",
                f"Ask the {who} for the lead-paint disclosure. It was built in {home.year_built}, before {LEAD_PAINT}.",
            )
        )
    if buying and home.hoa:
        found.append(
            (
                "ask",
                f"Ask for the HOA's rules, its savings and any planned extra charges. The fee is ${home.hoa:,} a month.",
            )
        )
    if buying and age >= AGING:
        shared = " Which of them does the HOA look after?" if home.kind == "condo" else ""
        found.append(
            ("ask", f"How old are the roof, the cooling and the water heater? The home is {age} years old.{shared}")
        )
    if "solar panels" in has:
        found.append(("ask", "Are the solar panels owned or leased, and does a lease pass to you?" if buying
                      else "Who gets the savings from the solar panels?"))  # fmt: skip
    if home.previous_price and home.previous_price > home.price:
        found.append(("ask", f"Why did the price come down from ${home.previous_price:,}?"))
    elif home.days_listed >= LONG_LISTED:
        found.append(("ask", f"Why is it still available after {home.days_listed} days?"))
    if buying and home.kind != "condo":
        found.append(
            ("look", "Look for diagonal cracks near doors and windows, and doors that stick. Austin's clay soil moves.")
        )
    if buying and "pool" in has:
        found.append(("ask", "How old are the pool pump and surface, and what does upkeep cost?"))
    if not buying:
        found.append(("ask", "Which utilities, parking and fees come on top of the rent?"))
        if "pets allowed" in has:
            found.append(("ask", "What are the pet limits, deposit and monthly fee?"))
    if "garage" in has:
        found.append(("look", "Does your car fit in the garage with the doors open?"))
    if "updated kitchen" in has and buying:
        found.append(("ask", "What was redone in the kitchen, when, and with permits?"))
    if home.kind in ("condo", "apartment"):
        found.append(("look", "Stand still for a minute. Can you hear the neighbors, the elevator or the road?"))
    found.append(("look", "Run the taps and the shower, and check your phone signal."))
    return [{"kind": kind, "text": text} for kind, text in found[:MOST_CHECKS]]


_WISHES = {
    "natural light": "Is there good natural light?",
    "solar panels": "Could the roof take solar panels?",
    "pets allowed": "Are pets allowed?",
    "home office": "Is there room for a home office?",
    "EV charger": "Is there a place for an EV charger?",
    "in-unit laundry": "Is there laundry in the home?",
    "step-free entry": "Can you get in without steps?",
    "high ceilings": "Are the ceilings high enough for you?",
    "updated kitchen": "Is the kitchen in good shape?",
}


def _question(wish: str) -> str:
    return _WISHES.get(wish) or f"Is there a {wish}?"


_HOUR = r"\d{1,2}(?::\d\d)?(?:\s*[ap]\.?m\b\.?)?"
_CHANGES = {
    "start": re.compile(
        r"\b(?:start|leav|set|begin|com)\w*\b[^.?!]*?\bfrom (?:the )?([A-Za-z][^,.?!]*?)(?= at \d| by \d| and |[,.?!]|$)",
        re.I,
    ),
    "time": re.compile(rf"\b(?:at|start(?:ing)?|leave|begin)(?: at)? ({_HOUR})(?!\s*(?:h|m)\w)", re.I),
    "finish_by": re.compile(rf"\b(?:by|before|until) ({_HOUR})", re.I),
    "hours": re.compile(r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six) hours?\b", re.I),
    "minutes_each": re.compile(r"\b(\d+) ?min\w*\b", re.I),
}
_NUMBERS = {word: n for n, word in enumerate(("one", "two", "three", "four", "five", "six"), 1)}


def read_change(message: str) -> dict:
    """What a short message such as "start from the Capitol at 9" changes about the tour just planned."""
    found = {name: m[1].strip() for name, pattern in _CHANGES.items() if (m := pattern.search(message))}
    if "hours" in found:
        found["hours"] = _NUMBERS.get(found["hours"].lower(), found["hours"])
    return found


def clock(minute: int) -> str:
    hour, rest = divmod(minute % (24 * 60), 60)
    return f"{(hour - 1) % 12 + 1}:{rest:02d} {'am' if hour < 12 else 'pm'}"


def length(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    parts = [f"{hours} h" if hours else "", f"{rest} min" if rest or not hours else ""]
    return " ".join(p for p in parts if p)


def read_time(text: str) -> int | None:
    """Minutes after midnight for "9", "9:30 am", "2pm", "14:00" or "afternoon"."""
    text = text.lower().strip()
    for word, minute in (("afternoon", 13 * 60), ("noon", 12 * 60), ("midday", 12 * 60), ("morning", 9 * 60)):
        if word in text and not re.search(r"\d", text):
            return minute
    match = re.search(r"\b(\d{1,2})(?::(\d\d))?(?::\d\d)?\s*(a\.?m|p\.?m)?", text)
    if not match or int(match[1]) > 23 or int(match[2] or 0) > 59:
        return None
    hour, rest = int(match[1]), int(match[2] or 0)
    if match[3]:
        hour = hour % 12 + (12 if match[3].startswith("p") else 0)
    elif hour < 7:
        hour += 12  # Nobody tours homes at 2 in the morning.
    return hour * 60 + rest
