"""The tools the model can call.

Each tool is a pydantic model of its arguments plus a function. It returns a `Result`: text for the
model to read, and a block of plain data for whatever client is showing the chat. Blocks hold no
markup and no layout.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from . import decide, guard, horizon, money, offer, report, robust, shortlist, together, tour
from .catalog import FEATURES, KINDS, SORTS, Catalog, Filters, Home, load_json
from .geo import MAP_SOURCE, NEARBY_KINDS, Maps, Spot, crow_miles, estimate
from .learn import HOUR, SPACE, Choice, Learned, describe, learn
from .shortlist import SharedList
from .store import MAX_PLACES, Partner, PlaceEntry, Profile

SHOWN = 6  # homes in one block
WORTH_COUNTING = 40  # dollars a month: a learned feature joins the wishes when it is worth at least this


@dataclass
class Result:
    text: str
    block: dict | None = None
    sources: list[dict] = field(default_factory=list)
    final: bool = False  # the text is the whole answer; the model adds nothing
    failed: bool = False  # nothing was done; the text says why
    say: str = ""  # an answer that can go out as it is, for results that a small model tends to retell wrongly


class ToolError(Exception):
    """A problem to put to the model in plain words."""


def _places(entries: list[PlaceEntry]) -> tuple[decide.Place, ...]:
    return tuple(decide.Place(x.name, x.lat, x.lon, x.trips) for x in entries)


@dataclass
class Desk:
    """Everything a tool may read or change during one turn."""

    catalog: Catalog
    maps: Maps
    profile: Profile
    saved: list[str]
    shown: list[str] = field(default_factory=list)
    filters: Filters | None = None
    page_home: str | None = None
    said: str | None = None  # the user's own words in this chat; None skips the checks that need them
    message: str = ""  # the message being answered
    choices: list[Choice] = field(default_factory=list)
    shared: SharedList | None = None  # the list they vote on with someone else

    @property
    def partner_on_list(self) -> str:
        return self.shared.partner.name if self.shared and self.shared.partner else ""

    @property
    def learned(self) -> Learned:
        return learn(self.choices)

    def home(self, text: str) -> Home:
        """The home someone means: an id, an address, a position in the last list, or the open page."""
        text = str(text).strip()
        if found := self.catalog.find(text):
            return found
        words = text.lower()
        if self.page_home and re.fullmatch(r"(?:this|it|the|current|open|page|home|house|one|listing| )+", words):
            return self.catalog.find(self.page_home)
        order = ["first", "second", "third", "fourth", "fifth", "sixth"]
        spot = next((i for i, word in enumerate(order) if word in words), None)
        if spot is None and re.fullmatch(r"#?[1-6]", words):
            spot = int(words.strip("#")) - 1
        if spot is not None and spot < len(self.shown):
            return self.catalog.find(self.shown[spot])
        raise ToolError(f'No home matches "{text}". Use an id such as PL-101 from an earlier result.')

    def area(self, text: str) -> tuple[str, str | None]:
        """An area we have, and a note when the name given had to be mapped to the closest one."""
        if name := self.catalog.area(text):
            return name, None
        spot = self.maps.locate(text)
        if spot:
            closest = min(self.maps.areas, key=lambda a: crow_miles(a, spot))
            if crow_miles(closest, spot) < 6:
                return closest.name, f"{text} is closest to our {closest.name} area."
        raise ToolError(f'No homes in "{text}". Areas covered: {", ".join(self.catalog.area_names)}.')

    def spot(self, text: str) -> Spot:
        """A saved place, home, area or landmark."""
        for place in self.profile.places:
            if place.name.lower() == text.lower().removeprefix("my ").strip():
                return Spot(place.name, place.lat, place.lon)
        if spot := self.maps.locate(text):
            return spot
        try:
            home = self.home(text)
        except ToolError:
            raise ToolError(
                f'I can\'t place "{text}" on the map. Ask the user for a landmark or a neighborhood close to it.'
            ) from None
        return Spot(home.address, home.lat, home.lon)

    def priorities(self) -> decide.Priorities:
        """What the user said comes first, then what their choices show, then the defaults."""
        p = self.profile
        shown = {e.name: e for e in self.learned.sure()}
        hour = p.hour_value
        if hour is None:
            hour = round(shown[HOUR].value) if HOUR in shown else decide.DEFAULT_HOUR
        features = {name: e for name, e in shown.items() if name in FEATURES}
        wishes = [*p.wishes, *(n for n, e in features.items() if n not in p.wishes and e.low >= WORTH_COUNTING)]
        return decide.Priorities(
            places=_places(p.places),
            hour_value=hour,
            wishes=tuple(wishes),
            wish_values=tuple((n, features[n].value) for n in wishes if n in features),
            space_value=shown[SPACE].value if SPACE in shown else 0.0,
            monthly_limit=p.monthly_limit,
        )

    def partner_priorities(self) -> decide.Priorities:
        p = self.profile.partner
        hour = decide.DEFAULT_HOUR if p.hour_value is None else p.hour_value
        return decide.Priorities(_places(p.places), hour, tuple(p.wishes), monthly_limit=self.profile.monthly_limit)

    def assumptions(self, **changes) -> money.Assumptions:
        base = {"down_payment": self.profile.down_payment}
        return money.Assumptions(**(base | {k: v for k, v in changes.items() if v is not None}))


# Small local models write numbers and lists loosely, so arguments are cleaned before validation.
def _number(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.lower().replace(",", "").replace("$", "").strip()
    if text in ("", "null", "none", "any"):
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|m|million|%|percent)?\+?", text)
    if not match:
        return value
    return float(match[1]) * {"k": 1e3, "m": 1e6, "million": 1e6}.get(match[2] or "", 1)


def _whole(value: Any) -> Any:
    value = _number(value)
    return round(value) if isinstance(value, float) else value


def _listing(value: Any) -> Any:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r",|;| and ", value) if part.strip()]
    return [str(part) for part in value] if isinstance(value, list) else value


_FEATURE_WORDS = {
    "office": "home office", "study": "home office", "laundry": "in-unit laundry", "washer": "in-unit laundry",
    "washer/dryer": "in-unit laundry", "ev charging": "EV charger", "ev": "EV charger", "solar": "solar panels",
    "backyard": "yard", "fenced yard": "yard", "garden": "yard", "swimming pool": "pool", "parking": "garage",
    "wheelchair accessible": "step-free entry", "accessible": "step-free entry", "step free entry": "step-free entry",
    "no steps": "step-free entry", "pet friendly": "pets allowed", "pet-friendly": "pets allowed",
    "pets": "pets allowed", "dogs allowed": "pets allowed", "guest room": "guest suite",
    "renovated kitchen": "updated kitchen", "modern kitchen": "updated kitchen", "new kitchen": "updated kitchen",
    "bright": "natural light", "patio": "balcony",
}  # fmt: skip


def _features(value: Any) -> Any:
    known = {name.lower(): name for name in FEATURES}
    return [known.get(v.lower()) or _FEATURE_WORDS.get(v.lower(), v) for v in _listing(value) or []]


Whole = Annotated[int | None, BeforeValidator(_whole)]
Number = Annotated[float | None, BeforeValidator(_number)]
Words = Annotated[list[str], BeforeValidator(_listing)]
Features = Annotated[list[str], BeforeValidator(_features)]


class Args(BaseModel):
    model_config = ConfigDict(extra="ignore")


class FilterArgs(Args):
    deal: Literal["sale", "rent"] | None = Field(None, description="sale to buy, rent to rent")
    price_max: Whole = Field(None, description="highest price in dollars; per month for rentals")
    price_min: Whole = Field(None, description="lowest price in dollars")
    beds_min: Whole = Field(None, description="at least this many bedrooms")
    baths_min: Number = Field(None, description="at least this many bathrooms")
    sqft_min: Whole = Field(None, description="at least this many square feet")
    year_min: Whole = Field(None, description="built in this year or later")
    kinds: Words = Field(
        default_factory=list, description=f"only when the user names a type; any of: {', '.join(KINDS)}"
    )
    areas: Words = Field(default_factory=list, description="neighborhoods, towns or ZIP codes")
    features: Features = Field(default_factory=list, description=f"must have; any of: {', '.join(FEATURES)}")


class FindHomes(FilterArgs):
    near: str | None = Field(None, description="a place the homes should be close to")
    max_minutes: Whole = Field(None, description="longest drive to `near`, in minutes")
    sort: str | None = Field(None, description=f"one of: {', '.join(SORTS)}")


_NAMED_KINDS = [
    (re.compile(r"\bhouses\b|\b(?:a|bed|bedroom) house\b", re.I), ("house", "townhouse")),
    (re.compile(r"\bcondos?\b", re.I), ("condo",)),
    (re.compile(r"\btown ?houses?\b", re.I), ("townhouse",)),
    (re.compile(r"\bapartments?\b", re.I), ("apartment",)),
]


def named_kinds(message: str) -> list[str]:
    """Types of home the user named. Small models often leave them out of the search."""
    return [kind for pattern, kinds in _NAMED_KINDS if pattern.search(message) for kind in kinds]


_DESTINATION = re.compile(
    r"\b(?:works?|working|commutes?|study|studies|drives?|goes|go|job|office)\b (?:\w+ ){0,2}?(?:at|to|in|near)\b[^.?!;]*?(?=[.?!;]| and | but |$)",
    re.I,
)


def _only_a_destination(message: str, area: str) -> bool:
    """Whether the user named an area only as somewhere they go, not as somewhere to live."""
    word = area.lower()
    return word in message.lower() and word not in _DESTINATION.sub("", message).lower()


_UNASKED = {
    "beds_min": r"\bbed|\bbr\b|bedroom|\brooms?\b|\bkids?\b|child|family|people|habitaci|dormitori|rec[aá]mara",
    "baths_min": r"\bbath|\bba\b|baño",
    "sqft_min": r"sq|feet|foot|\bft\b|space|spacious|\bbig|large|roomy|metros",
    "year_min": r"built|\bnew|\byears?\b|\bold|modern|recent|\b(?:19|20)\d\d\b",
}
_WISHING = re.compile(
    r"\bwould (?:be nice|love|like)|\bI'd (?:like|love)|\bnice to have|\bdon't need|\bideally\b|\bbonus\b", re.I
)


def _filters(desk: Desk, args: FilterArgs, sort: str | None = None) -> tuple[Filters, list[str]]:
    notes, areas, kinds, features = [], [], [], []
    # "Austin" means everywhere here, even beside a neighborhood the model added.
    anywhere = any(
        re.fullmatch(r"(?:greater |metro )?austin(?:,? (?:tx|texas))?|any\w*|all", a.strip(), re.I) for a in args.areas
    )
    for text in [] if anywhere else args.areas:
        if _only_a_destination(desk.message, text):
            continue
        name, note = desk.area(text)
        areas.append(name)
        notes += [note] if note else []
    for kind in args.kinds:
        word = kind.lower().removesuffix("s")
        word = {"home": "", "flat": "apartment", "single-family": "house", "single family home": "house"}.get(
            word, word
        )
        if word in KINDS:
            kinds.append(word)
    for feature in args.features:
        if feature in FEATURES:
            features.append(feature)
        else:
            notes.append(f'"{feature}" is not something the listings record, so it was not used.')
    kinds = kinds or named_kinds(desk.message)
    for name, words in _UNASKED.items():
        if desk.said is not None and not re.search(words, desk.said, re.I):
            setattr(args, name, None)  # The model added a condition nobody mentioned.
    wished = {*desk.profile.wishes, *(desk.profile.partner.wishes if desk.profile.partner else [])}
    if _WISHING.search(desk.message):
        features = [f for f in features if f not in wished]  # Nice to have, so it ranks homes instead of removing them.
    deal = args.deal
    if deal is None:
        cheap = args.price_max is not None and args.price_max < 15_000
        deal = "rent" if cheap or kinds == ["apartment"] else desk.filters.deal if desk.filters else "sale"
    filters = Filters(
        deal=deal, price_min=args.price_min or None, price_max=args.price_max or None, beds_min=args.beds_min or None,
        baths_min=args.baths_min or None, sqft_min=args.sqft_min or None, year_min=args.year_min or None,
        kinds=tuple(dict.fromkeys(kinds)), areas=tuple(dict.fromkeys(areas)), features=tuple(dict.fromkeys(features)),
        sort=sort if sort in SORTS else "newest",
    )  # fmt: skip
    return filters, notes


def _homes_block(title: str, homes: list[Home], total: int | None = None, **extra) -> dict:
    return {
        "type": "homes",
        "title": title,
        "total": total or len(homes),
        "homes": [h.as_dict() for h in homes],
        **extra,
    }


def find_homes(desk: Desk, args: FindHomes) -> Result:
    filters, notes = _filters(desk, args, args.sort)
    hits = desk.catalog.search(filters)
    label, minutes = filters.describe(), {}
    if args.near:
        target = desk.spot(args.near)
        minutes = {h.id: estimate(Spot(h.address, h.lat, h.lon), target).minutes for h in hits}
        if args.max_minutes:
            hits = [h for h in hits if minutes[h.id] <= args.max_minutes]
            label += f", within {args.max_minutes} minutes of {target.name}"
        else:
            label += f", closest to {target.name}"
        hits.sort(key=lambda h: minutes[h.id])
    desk.filters = filters
    if not hits:
        ideas = desk.catalog.nearest_misses(filters)
        tips = "; ".join(f"{label}: {count} homes" for label, count in ideas)
        text = f"No homes match: {label}. " + (f"Changing one thing would help: {tips}." if tips else "")
        return Result("\n".join([text, *notes]), {"type": "empty", "title": label, "ideas": [t for t, _ in ideas]})
    top = hits[:SHOWN]
    desk.shown = [h.id for h in top]
    lines = [f"{h.line()}" + (f"; {minutes[h.id]} min drive" if minutes else "") for h in top]
    text = f"{len(hits)} homes match ({label}). Showing {len(top)}:\n" + "\n".join(lines)
    block = _homes_block(
        label, top, len(hits), filters=filters.as_dict(), minutes=minutes and {i: minutes[i] for i in desk.shown}
    )
    return Result("\n".join([text, *notes]), block)


class OneHome(Args):
    home: str = Field(description="home id such as PL-101, or its address")


def show_home(desk: Desk, args: OneHome) -> Result:
    home = desk.home(args.home)
    scored = decide.score(home, desk.priorities(), desk.assumptions(), desk.maps)
    parts = ", ".join(f"{name} ${value:,}" for name, value in scored.parts.items())
    text = f"{home.line()}; listed {home.days_listed} days ago"
    if home.previous_price:
        text += f"; price was ${home.previous_price:,}"
    text += f".\n{home.description}\nFull monthly cost ${scored.monthly:,}: {parts}."
    text += "".join(f"\n{t['minutes']} min drive to {t['place']}." for t in scored.travel)
    desk.shown = [home.id]
    return Result(
        text, {"type": "home", "home": home.as_dict(), "cost": _cost_dict(scored.parts), "travel": scored.travel}
    )


def similar_homes(desk: Desk, args: OneHome) -> Result:
    home = desk.home(args.home)
    found = desk.catalog.similar(home)
    desk.shown = [h.id for h in found]
    text = f"Most similar to {home.line()}:\n" + "\n".join(h.line() for h in found)
    return Result(text, _homes_block(f"Similar to {home.address}", found))


class CompareHomes(Args):
    homes: Words = Field(description="two to four home ids")


def compare_homes(desk: Desk, args: CompareHomes) -> Result:
    agreed = _agreed(desk)
    homes = agreed[0][:4] if agreed else list({h.id: h for h in map(desk.home, args.homes)}.values())
    if not 2 <= len(homes) <= 4:
        raise ToolError("Comparing needs two to four different homes.")
    want = desk.priorities()
    scored = decide.rank(homes, want, desk.assumptions(), desk.maps)
    desk.shown = [h.id for h in homes]
    lines = [f"{s.home.line()}; full cost ${s.monthly:,} a month" + (f", {s.hours:g} hours of travel a month" if want.places else "")
             for s in scored]  # fmt: skip
    trades = [decide.trade_off(scored[0], other) for other in scored[1:]]
    text = (
        f"Best first for this user, by cost and time:\n{chr(10).join(lines)}\nCompared with {scored[0].home.address}: "
        + " ".join(trades)
    )
    order = {h.id: i for i, h in enumerate(homes)}
    block = {
        "type": "comparison",
        "best": scored[0].home.id,
        "homes": [s.as_dict() for s in sorted(scored, key=lambda s: order[s.home.id])],
        "trade_offs": trades,
    }
    return Result(text, block)


class RankHomes(FilterArgs):
    homes: Words = Field(default_factory=list, description="ids to rank; leave empty to rank every match")
    hour_value: Number = Field(None, description="what if: dollars an hour of the user's time is worth")
    down_payment: Whole = Field(None, description="what if: down payment in dollars")
    rate: Number = Field(None, description="what if: mortgage rate in percent")
    trips: Number = Field(None, description="what if: round trips a week to every saved place, such as office days")


def rank_homes(desk: Desk, args: RankHomes) -> Result:
    notes: list[str] = []
    everyone = [*desk.profile.places, *(desk.profile.partner.places if desk.profile.partner else [])]
    if args.trips is not None and all(p.trips == args.trips for p in everyone):
        args.trips = None  # Small models repeat what is already saved. That isn't a what-if.
    if agreed := _agreed(desk):
        pool, label = agreed
    elif args.homes:
        pool, label = list({h.id: h for h in map(desk.home, args.homes)}.values()), "the homes chosen"
    else:
        given = args.model_dump(exclude={"homes", "hour_value", "down_payment", "rate", "trips"}, exclude_defaults=True)
        changing = any(v is not None for v in (args.hour_value, args.down_payment, args.rate, args.trips))
        if not given and changing and desk.shown:
            pool, label = [desk.catalog.find(i) for i in desk.shown], "the homes shown last"
        elif not given and desk.filters:
            pool, label = desk.catalog.search(desk.filters), desk.filters.describe()
        else:
            filters, notes = _filters(desk, args)
            pool, label, desk.filters = desk.catalog.search(filters), filters.describe(), filters
    if not pool:
        raise ToolError(f"No homes match: {label}. Loosen a condition.")
    if desk.profile.partner:
        return _rank_for_two(desk, pool, label, notes, args)
    ranking = build_ranking(desk, pool, args.hour_value, args.down_payment, args.rate, args.trips)
    top = ranking["scored"]
    desk.shown = [s.home.id for s in top]
    lines = []
    for i, s in enumerate(top, 1):
        line = (
            f"{i}. {s.home.id} {s.home.address}, {s.home.area}, {s.home.price_text}: full cost ${s.monthly:,} a month"
        )
        if s.travel:
            line += f", {s.hours:g} hours of travel a month"
        line += f"; missing {', '.join(s.missing)}" if s.missing else ""
        line += f"; ${s.over_limit:,} over the monthly limit" if s.over_limit else ""
        line += f" [{', '.join(s.badges)}]" if s.badges else ""
        lines.append(line)
    text = f"Ranked {len(pool)} homes ({label}) by monthly cost plus the value of travel time. Best first:\n"
    text += "\n".join(lines)
    if len(top) > 1:
        text += "\nCompared with number 1: " + " ".join(ranking["block"]["trade_offs"][:3])
    if tip := ranking["block"]["tipping_point"]:
        text += f"\nNumber 2 becomes best if an hour is worth {'more' if tip['direction'] == 'above' else 'less'} than ${tip['hour_value']}."
    if verdict := ranking["block"]["verdict"]:
        text += "\n" + verdict
    if learned := ranking["block"]["settings"]["learned"]:
        text += "\nFrom the user's own choices: " + "; ".join(learned) + "."
    if ranking["block"]["changes"]:
        text += "\n" + ranking["block"]["changes"]
    if not desk.profile.places:
        notes.append("No regular places saved, so travel is not counted. Ask where the user goes most weeks.")
    return Result("\n".join([text, *notes]), ranking["block"], [_rate_source()] if top[0].home.deal == "sale" else [])


def _learned_hour(desk: Desk) -> bool:
    return any(e.name == HOUR for e in desk.learned.sure())


def _rank_for_two(desk: Desk, pool: list[Home], label: str, notes: list[str], what_if: RankHomes) -> Result:
    names = ("You", desk.profile.partner.name)
    mine, theirs = desk.priorities(), desk.partner_priorities()
    if what_if.hour_value is not None:
        mine = replace(mine, hour_value=what_if.hour_value)
    if what_if.trips is not None:
        mine, theirs = (
            replace(w, places=tuple(replace(p, trips=what_if.trips) for p in w.places)) for w in (mine, theirs)
        )
    wants = (mine, theirs)
    assumed = desk.assumptions(down_payment=what_if.down_payment, rate=what_if.rate)
    rows = together.rank_together(pool, wants, assumed, Maps(live=False) if desk.maps.live else desk.maps)
    fair = together.fairest(rows)
    top = rows[: SHOWN - 1] if fair in rows[: SHOWN - 1] else [*rows[: SHOWN - 2], fair]
    desk.shown = [r.home.id for r in top]
    lines = [
        f"{i}. {r.home.id} {r.home.address}, {r.home.area}, {r.home.price_text}: ${r.monthly:,} a month;"
        f" travel a month {r.hours[0]:g} hours for the user, {r.hours[1]:g} for {names[1]}"
        for i, r in enumerate(top, 1)
    ]
    about = {r.home.id: together.explain(r, ("the user", names[1])) for r in top}
    text = f"Ranked {len(pool)} homes ({label}) for two people. Lowest combined cost first:\n" + "\n".join(lines)
    text += f"\nLowest combined cost: {about[top[0].home.id]}\nFairest: {about[fair.home.id]}"
    block = {
        "type": "together",
        "considered": len(pool),
        "names": list(names),
        "homes": [r.as_dict() for r in top],
        "fairest": fair.home.id,
        "places": [
            {"name": p.name if who == "You" else f"{who}: {p.name}", "lat": p.lat, "lon": p.lon}
            for who, want in zip(names, wants, strict=True)
            for p in want.places
        ],
        "about": {r.home.id: together.explain(r, ("you", names[1])) for r in top},
        "notes": assumed.notes(top[0].home.deal),
    }  # fmt: skip
    return Result("\n".join([text, *notes]), block, [_rate_source()] if top[0].home.deal == "sale" else [])


class PreferHome(Args):
    chosen: str = Field(description="id of the home the user prefers")
    over: str = Field(description="id of the home they like less")


def prefer_home(desk: Desk, args: PreferHome) -> Result:
    chosen, over = desk.home(args.chosen), desk.home(args.over)
    choice = make_choice(desk, chosen, over)
    desk.choices.append(choice)
    found = desk.learned
    sure = [describe(e) for e in found.sure()]
    text = f"Noted: {chosen.address} over {over.address}. {found.choices} {'choice' if found.choices == 1 else 'choices'} so far. "
    text += (
        f"What they show: {'; '.join(sure)}. Rankings now use this." if sure else "Too few to be sure of anything yet."
    )
    return Result(text, {"type": "learning", **learning(desk)})


def make_choice(desk: Desk, chosen: Home, over: Home) -> Choice:
    if chosen.id == over.id:
        raise ToolError("A choice needs two different homes.")
    if chosen.deal != over.deal:
        raise ToolError("Those are one home for sale and one for rent, which can't be compared this way.")
    a, b = (decide.score(h, desk.priorities(), desk.assumptions(), desk.maps) for h in (chosen, over))
    return Choice.between(a, b)


def learning(desk: Desk) -> dict:
    found = desk.learned
    return {**found.as_dict(), "says": [describe(e) for e in found.sure()]}


class RentOrBuy(Args):
    home: str | None = Field(None, description="home id; leave out when a price is given")
    price: Whole = Field(None, description="price in dollars, when there is no specific home")
    rent: Whole = Field(None, description="monthly rent to compare with, if the user gave one")


def rent_or_buy(desk: Desk, args: RentOrBuy) -> Result:
    if not args.home and not args.price and desk.page_home:
        args.home = desk.page_home
    home = desk.home(args.home) if args.home else None
    if home and home.deal == "rent":
        raise ToolError("That home is for rent. Ask which home for sale, or what price, to compare it with.")
    if home is None and not args.price:
        raise ToolError("Ask which home or what price to compare with renting.")
    price, assumed = home.price if home else args.price, desk.assumptions()
    rent, basis = args.rent, "the rent you gave"
    if not rent:
        rent, basis = _typical_rent(desk, home)
    upkeep = assumed.upkeep_shared if home and home.kind == "condo" else assumed.upkeep_house
    found = horizon.compare(price, home.hoa if home else 0, upkeep, rent, assumed)
    title = home.address if home else f"A ${price:,} home"
    when = {k: f"from year {y}" if y else f"not within {horizon.YEARS} years" for k, y in found.break_even.items()}
    growth = {k: f"{v:.0%}" for k, v in horizon.PRICE_GROWTH.items()}
    text = f"{title} at ${price:,} against renting at ${rent:,} a month ({basis}). Buying costs less in total: "
    text += "; ".join(f"with {growth[k]} yearly price growth, {when[k]}" for k in when)
    text += ". Examples, not forecasts. It assumes the home is sold at the end."
    block = {"type": "horizon", "title": title, "price": price, "rent_month": rent, "rent_basis": basis, **found.as_dict(),
             "notes": [*horizon.notes(), *assumed.notes()]}  # fmt: skip
    return Result(text, block, [_rate_source()])


class OfferLimit(Args):
    home: str | None = Field(None, description="id of the home for sale")
    against: Words = Field(
        default_factory=list, description="ids of the other homes the user would consider, if they named any"
    )
    price: Whole = Field(None, description="price the user is thinking of offering, if they gave one")
    credit: Number = Field(
        None, description="seller credit or price cut in dollars, if they gave one; a percentage when 10 or less"
    )
    rate: Number = Field(None, description="lower mortgage rate in percent, if they gave one")


OFFER_CLOSE = "That is your own limit, not its market value or advice on what to offer."


def offer_limit(desk: Desk, args: OfferLimit) -> Result:
    if not args.home and not desk.page_home:
        raise ToolError("Ask which home for sale they mean.")
    home = desk.home(args.home or desk.page_home)
    credit = args.credit
    if credit is not None and credit <= 10:
        credit = home.price * credit / 100
    if desk.said is not None:  # Small models fill in offers and credits that nobody mentioned.
        said = guard.numbers(desk.said)
        if not (credit and (_was_said(credit, desk.said) or any(abs(credit - home.price * n / 100) < 1 for n in said))):
            credit = None
        args.price = args.price if args.price and _was_said(args.price, desk.said) else None
        args.rate = args.rate if args.rate and args.rate in said else None
        args.against = [ref for ref in args.against if _was_named(desk, ref)]
    block = build_offer(desk, home, args.against, args.price, credit and round(credit), args.rate)
    rival = block["rival"]["home"]
    desk.shown = [home.id, rival["id"]]
    return Result(_offer_text(home, block), block, [_rate_source()], say=offer_answer(block))


def _was_named(desk: Desk, ref: str) -> bool:
    """Whether the user chose this home to compare with, rather than the model."""
    home, said = desk.home(ref), desk.said.lower()
    pointed = home.id in desk.shown and re.search(
        r"\b(?:compared?|against|versus|vs|instead|rather|than|over)\b", desk.message, re.I
    )
    return bool(pointed) or home.id.lower() in said or home.address.lower() in said


def _alternatives(desk: Desk, home: Home) -> tuple[list[Home], str]:
    """The homes this buyer would otherwise choose from, and where that list came from."""

    def others(ids: list[str]) -> list[Home]:
        return [h for h in map(desk.catalog.find, ids) if h and h.deal == "sale" and h.id != home.id]

    if pool := others(desk.saved):
        return pool, "your saved homes"
    if pool := others(desk.shown):
        return pool, "the homes shown last"
    if (
        desk.filters
        and desk.filters.deal == "sale"
        and (pool := others([h.id for h in desk.catalog.search(desk.filters)]))
    ):
        return pool, "your last search"
    alike = desk.catalog.similar(home, limit=12)
    roomy = [h for h in alike if h.beds >= home.beds and h.sqft >= 0.9 * home.sqft]
    return (roomy or alike)[:4], "similar homes"


def _not_counted(home: Home, rival: Home, wants: tuple[decide.Priorities, ...]) -> list[str]:
    """Differences between two homes that no figure includes, so that nobody reads the limit as the whole story."""
    left_out = []
    space = home.sqft - rival.sqft
    if abs(space) >= 100 and not any(want.space_value for want in wants):
        left_out.append(
            f"{home.address} has {abs(space):,} sqft {'more' if space > 0 else 'less'} space, which isn't counted."
        )
    if not any(want.places for want in wants):
        left_out.append("Travel isn't counted, because no regular places are saved.")
    return left_out


def build_offer(
    desk: Desk,
    home: Home,
    against: list[str],
    price: int | None = None,
    credit: int | None = None,
    rate: float | None = None,
) -> dict:
    """The figures behind both the tool and the API's dials."""
    if home.deal != "sale":
        raise ToolError(f"{home.address} is for rent, and this only works for homes for sale.")
    if price is not None and not home.price / 4 <= price <= home.price * 3:
        raise ToolError(
            f"${price:,} is too far from the asking price of ${home.price:,} to work with. Check the amount."
        )
    if against:
        pool = [h for h in map(desk.home, against) if h.id != home.id]
        basis = "the homes you named"
        if not pool or any(h.deal != "sale" for h in pool):
            raise ToolError("Compare it with at least one other home for sale.")
    else:
        pool, basis = _alternatives(desk, home)
    assumed = desk.assumptions()
    wants = (desk.priorities(), *([desk.partner_priorities()] if desk.profile.partner else []))
    limit = desk.profile.monthly_limit
    roomiest = max(h.sqft for h in [home, *pool])
    quick = Maps(live=False) if desk.maps.live else desk.maps
    sides = [offer.side(h, wants, assumed, quick, roomiest) for h in pool]
    best = min(sides, key=lambda s: (bool(limit) and s.monthly > limit, s.total, s.home.id)).home
    mine, rival = (offer.side(h, wants, assumed, desk.maps, roomiest) for h in (home, best))
    top = offer.ceiling(mine, rival, assumed, limit)
    at = price or home.price
    saved = round(offer.loan_cost(home.price, assumed) - offer.loan_cost(at, assumed))
    asked = [name for name, value in (("price", price), ("credit", credit), ("rate", rate)) if value]
    credit = credit or round(at * offer.USUAL_CREDIT / 1000) * 1000 or 1000
    lower = rate if rate is not None else round(assumed.rate - offer.USUAL_CUT, 2)
    if lower >= assumed.rate:
        raise ToolError(f"{lower:g}% is not lower than the {assumed.rate:g}% used here, so it would save nothing.")
    ahead = round(rival.total - mine.total + saved)
    return {
        "type": "offer",
        "home": home.as_dict(),
        "rival": {
            "home": best.as_dict(),
            "monthly": rival.monthly,
            "over_limit": bool(limit) and rival.monthly > limit,
        },
        "basis": basis,
        "limit": top.price,
        "held_by": top.held_by,
        "monthly_limit": limit,
        "range": [top.low, top.high],
        "price": at,
        "down_payment": round(money.down_payment(at, assumed)),
        "monthly": mine.monthly - saved,
        "ahead": ahead,  # dollars a month, all in, by which the home beats the rival at this price
        "gaps": {
            "money": rival.monthly - mine.monthly + saved,
            "time": round(rival.time - mine.time),
            "wishes": round(rival.lacking - mine.lacking),
        },
        "not_counted": _not_counted(home, best, wants),
        "credit": credit,
        "credit_most": offer.most_credit(at, assumed),
        "rate": assumed.rate,
        "ways": [w | {"ahead": ahead + w["monthly"]} for w in offer.ways(at, credit, lower, assumed)],
        "asked": asked,  # what the user named; the rest are examples
        "notes": [*offer.notes(assumed), *assumed.notes()],
    }


def _offer_text(home: Home, block: dict) -> str:
    rival = block["rival"]["home"]["address"]
    lines = [offer_summary(block)]
    low, high = block["range"]
    if block["limit"] and low and high:
        lines.append(f"In 8 of 10 tests of the assumptions the limit fell between ${low:,} and ${high:,}.")
    gaps = [
        f"{label} {'favors ' + (home.address if value > 0 else rival)} by ${abs(value):,} a month"
        for label, value in zip(
            ("full monthly cost", "travel time", "wishes and space"), block["gaps"].values(), strict=True
        )
        if value
    ]
    if gaps:
        lines.append(f"At ${block['price']:,}: " + "; ".join(gaps) + ".")
    lines += block["not_counted"]
    if block["basis"] == "similar homes":
        lines.append(
            "The user hasn't said which other homes they would consider. Saving some makes this more accurate."
        )
    for way in block["ways"]:
        lines.append(way_text(way, block["credit"]))
    if block["credit"] > block["credit_most"]:
        lines.append(
            f"That credit is above the ${block['credit_most']:,} most loans allow with this down payment. A price cut has no such limit."
        )
    lines.append("This is a ceiling for this user. It is not the market value, and not advice on what to offer.")
    return "\n".join(lines)


def offer_summary(block: dict) -> str:
    """The main finding, in words fit for the user."""
    home, rival, limit = block["home"], block["rival"]["home"], block["limit"]
    against = f"your best other option, {rival['address']} (from {block['basis']})"
    if block["held_by"] == "limit":
        text = (
            f"{home['address']} fits your ${block['monthly_limit']:,} monthly limit up to a price of ${limit:,}."
            if limit
            else f"No price brings {home['address']} within your ${block['monthly_limit']:,} monthly limit."
        )
    elif limit is None:
        text = f"No price makes {home['address']} better for you than {against}."
    elif limit >= home["price"]:
        text = f"{home['address']} is worth up to ${limit:,} to you, against {against}. The asking price is ${home['price']:,}."
    else:
        text = f"{home['address']} would have to cost ${limit:,} or less to beat {against}. The asking price is ${home['price']:,}."
    return text


def offer_answer(block: dict) -> str:
    """The whole answer: what was asked first, then the limit it sits under."""
    home, rival = block["home"]["address"], block["rival"]["home"]["address"]
    ways = {way["kind"]: way for way in block["ways"]}
    lines = []
    if "credit" in block["asked"]:
        lines += [way_text(ways[kind], block["credit"]) for kind in ("price", "points") if kind in ways]
        if block["credit"] > block["credit_most"]:
            lines.append(f"Most loans allow at most ${block['credit_most']:,} of seller credit with your down payment.")
    if "rate" in block["asked"] and "rate" in ways:
        lines.append(way_text(ways["rate"], block["credit"]))
    if "price" in block["asked"]:
        ahead = block["ahead"]
        lines.append(
            f"At ${block['price']:,}, {home} would be ${abs(ahead):,} a month {'better' if ahead >= 0 else 'worse'} for you"
            f" than {rival}, all in."
        )
    lines.append(offer_summary(block))
    if not block["asked"] and block["held_by"] == "rival":
        lines += block["not_counted"]
    lines.append(OFFER_CLOSE)
    return " ".join(lines)


def way_text(way: dict, credit: int) -> str:
    match way["kind"]:
        case "price":
            down = f" and takes ${way['cash']:,} less down" if way["cash"] else ""
            return f"${credit:,} off the price saves ${way['monthly']:,} a month{down}."
        case "points":
            left = f", with ${way['cash']:,} left for closing costs" if way["cash"] else ""
            return f"Seller credit of ${credit:,} spent on a lower rate, about {way['rate']:g}%, saves ${way['monthly']:,} a month{left}."
        case "closing":
            return f"The same credit spent on closing costs saves ${way['cash']:,} in cash and nothing each month."
        case _:
            return f"A rate of {way['rate']:g}% would save ${way['monthly']:,} a month."


def _typical_rent(desk: Desk, home: Home | None) -> tuple[int, str]:
    rentals = [h for h in desk.catalog.homes if h.deal == "rent"]
    if home:
        beds = min({h.beds for h in rentals}, key=lambda n: abs(n - home.beds))
        rentals = [h for h in rentals if h.beds == beds]
        basis = f"the middle rent of {beds}-bed rentals here"
    else:
        basis = "the middle rent of rentals here"
    rents = sorted(h.price for h in rentals)
    return rents[len(rents) // 2], basis


def build_ranking(desk: Desk, pool: list[Home], hour_value=None, down_payment=None, rate=None, trips=None) -> dict:
    """The ranking behind both the tool and the API's sliders."""
    base, base_money = desk.priorities(), desk.assumptions()
    want = base if hour_value is None else replace(base, hour_value=hour_value)
    if trips is not None:
        want = replace(want, places=tuple(replace(p, trips=trips) for p in want.places))
    assumed = desk.assumptions(down_payment=down_payment, rate=rate)
    quick = desk.maps if not desk.maps.live else Maps(live=False)
    ranked = decide.rank(pool, want, assumed, quick)
    if desk.maps.live:  # Real routes only for the homes that will be shown.
        ranked = decide.rank([s.home for s in ranked[:SHOWN]], want, assumed, desk.maps)
    top = decide.rank([s.home for s in ranked[:SHOWN]], want, assumed, desk.maps)
    changes, moved = "", {}
    if (want, assumed) != (base, base_money):
        before = decide.rank([s.home for s in top], base, base_money, desk.maps)
        moved = decide.moves(before, top)
        changes = (
            f"With this change the best home is still {top[0].home.address}."
            if before[0].home.id == top[0].home.id
            else f"With this change {top[0].home.address} overtakes {before[0].home.address}."
        )
    tested = robust.stress(top, want, assumed) if len(top) > 1 else None
    said = base.hour_value if desk.profile.hour_value is not None else None
    block = {
        "type": "ranking",
        "robustness": tested.as_dict() if tested else None,
        "verdict": robust.verdict(top, tested) if tested else "",
        "considered": len(pool),
        "homes": [s.as_dict() for s in top],
        "moved": moved,
        "changes": changes,
        "trade_offs": [decide.trade_off(top[0], s) for s in top[1:]],
        "tipping_point": decide.tipping_point(top[0], top[1]) if len(top) > 1 else None,
        "settings": {
            "hour_value": want.hour_value,
            "hour_from": "you"
            if said is not None or hour_value is not None
            else "choices"
            if _learned_hour(desk)
            else "default",
            "learned": [describe(e) for e in desk.learned.sure()],
            "wishes": list(want.wishes),
            "monthly_limit": want.monthly_limit,
            "places": [{"name": p.name, "trips": p.trips} for p in want.places],
            "rate": assumed.rate,
            "down_payment": assumed.down_payment,
            "down_percent": assumed.down_percent,
        },
        "notes": assumed.notes(top[0].home.deal) if top else [],
    }
    return {"scored": top, "block": block}


class MonthlyCost(Args):
    home: str | None = Field(None, description="home id; leave out when a price is given")
    price: Whole = Field(None, description="price in dollars, when there is no specific home")
    down_payment: Number = Field(None, description="dollars, or a percentage when 100 or less")
    rate: Number = Field(None, description="mortgage rate in percent; leave out for today's average")
    years: Whole = Field(None, description="30 or 15")


def _cost_dict(parts: dict[str, int]) -> dict:
    return {"total": sum(parts.values()), "parts": [{"name": k, "amount": v} for k, v in parts.items()]}


def _rate_source() -> dict:
    rates = money.current_rates()
    return {"label": f"{rates['source']}, {rates['as_of']}", "url": rates["url"]}


def monthly_cost(desk: Desk, args: MonthlyCost) -> Result:
    home = desk.home(args.home) if args.home else None
    if home is None and not args.price:
        if not desk.page_home:
            raise ToolError("Ask which home or what price.")
        home = desk.catalog.find(desk.page_home)
    years = args.years if args.years in (10, 15, 20, 30) else 30
    price = home.price if home else args.price
    rate = args.rate if args.rate else money.current_rates()["rates"]["15" if years <= 15 else "30"]
    down = args.down_payment
    if down is not None and down <= 100:
        down = price * down / 100
    assumed = desk.assumptions(rate=rate, years=years, down_payment=None if down is None else round(down))
    if home:
        parts, title = money.housing_cost(home, assumed), home.address
        desk.shown = [home.id]
    else:
        parts = {k: round(v) for k, v in money.ownership_cost(price, assumed, assumed.upkeep_house).items()}
        title = f"A ${price:,} home"
    total = sum(parts.values())
    block = {"type": "cost", "title": title, "home": home.id if home else None, "cost": _cost_dict(parts)}
    listed = ", ".join(f"{k} ${v:,}" for k, v in parts.items())
    if home and home.deal == "rent":
        return Result(f"{title}: ${total:,} a month in all: {listed}.", block | {"notes": assumed.notes("rent")})
    paid = round(money.down_payment(price, assumed))
    block |= {
        "price": price,
        "down_payment": paid,
        "loan": price - paid,
        "rate": rate,
        "years": years,
        "notes": assumed.notes(),
    }
    text = (
        f"{title}, price ${price:,}: ${total:,} a month in all: {listed}. That assumes ${paid:,} down"
        f" ({paid / price:.0%}), a ${price - paid:,} loan at {rate:g}% for {years} years."
        " Tax, insurance, upkeep and utilities are estimates."
    )
    return Result(text, block, [_rate_source()])


class Affordability(Args):
    income: Whole = Field(None, description="yearly household income before tax, in dollars")
    monthly_debts: Whole = Field(None, description="monthly debt payments in dollars; 0 if none")
    savings: Whole = Field(None, description="cash for down payment and closing, in dollars")


def _was_said(value: float, said: str) -> bool:
    """Whether the user gave this number. Models fill in missing finances with invented ones."""
    if value == 0:
        return bool(re.search(r"\b(?:no|zero|0|any|without|none|debt[- ]free)\b", said, re.I))
    return any(abs(value - known * scale) <= 0.01 * value for known in guard.numbers(said) for scale in (1, 12, 1000))


def affordability(desk: Desk, args: Affordability) -> Result:
    if desk.said is not None:
        invented = {
            name: None
            for name, value in args.model_dump().items()
            if value is not None and not _was_said(value, desk.said)
        }
        args = args.model_copy(update=invented)
    values = {name: getattr(args, name) if getattr(args, name) is not None else getattr(desk.profile, name)
              for name in ("income", "monthly_debts", "savings")}  # fmt: skip
    asks = {
        "income": "yearly income before tax",
        "monthly_debts": "monthly debt payments",
        "savings": "savings for the purchase",
    }
    if missing := [asks[name] for name, value in values.items() if value is None]:
        raise ToolError(f"Ask the user for: {', '.join(missing)}. Do not guess.")
    found = money.affordability(values["income"], values["monthly_debts"], values["savings"], desk.assumptions())
    block = {"type": "affordability", **values, **vars(found), "notes": desk.assumptions().notes()}
    if not found.comfortable_price:
        return Result(
            "With these figures no purchase fits common lending guidelines. Renting may fit better for now.", block
        )
    text = (
        f"Comfortable price up to ${found.comfortable_price:,}, about ${found.comfortable_payment:,} a month for the loan,"
        f" property tax and insurance (28% of income, 36% with debts). Upper limit ${found.stretch_price:,}, about"
        f" ${found.stretch_payment:,} a month (31% and 43%). At the comfortable price, cash needed is ${found.cash_needed:,}:"
        f" ${found.down_payment:,} down plus 3% closing costs. The main limit is {found.limit}."
        " This is a guideline, not a loan offer."
    )
    return Result(text, block, [_rate_source()])


class NoArgs(Args):
    pass


def mortgage_rates(desk: Desk, args: NoArgs) -> Result:
    data = money.current_rates()
    now, before = data["rates"], data["year_ago"]
    text = (
        f"National averages for the week of {data['as_of']}: {now['30']}% for 30 years fixed, {now['15']}% for 15 years"
        f" fixed. A year earlier: {before['30']}% and {before['15']}%. A lender's offer depends on credit, down payment and points."
    )
    return Result(text, {"type": "rates", **{k: data[k] for k in ("as_of", "rates", "year_ago")}}, [_rate_source()])


class TravelTimes(Args):
    homes: Words = Field(default_factory=list, description="home ids")
    to: str | None = Field(None, description="destination; leave out to use the user's saved places")


def travel_times(desk: Desk, args: TravelTimes) -> Result:
    refs = args.homes or ([desk.page_home] if desk.page_home else desk.shown)
    homes = list({h.id: h for h in map(desk.home, refs[:SHOWN])}.values())
    if not homes:
        raise ToolError("Ask which home to measure from.")
    if args.to:
        spot = desk.spot(args.to)
        known = {p.name: p.trips for p in desk.profile.places}
        places = (decide.Place(spot.name, spot.lat, spot.lon, known.get(spot.name, 5)),)
    else:
        places = desk.priorities().places
    if not places:
        raise ToolError("Ask where the user wants to travel to.")
    rows = [{"home": h.as_dict(), "travel": decide.travel_for(h, places, desk.maps)} for h in homes]
    desk.shown = [h.id for h in homes]
    lines = [f"{r['home']['address']} ({r['home']['id']}) to {t['place']}: {t['minutes']} min, {t['miles']} miles"
             for r in rows for t in r["travel"]]  # fmt: skip
    kind = "Estimated" if any(t["estimated"] for r in rows for t in r["travel"]) else "Typical"
    text = f"{kind} weekday drive, one way:\n" + "\n".join(lines)
    return Result(text, {"type": "travel", "rows": rows}, [MAP_SOURCE])


class Nearby(Args):
    around: str = Field(description="home id, area or landmark")
    kind: str = Field(description=f"one of: {', '.join(NEARBY_KINDS)}")


def nearby(desk: Desk, args: Nearby) -> Result:
    words = args.kind.lower().strip()
    kind = next((k for k in NEARBY_KINDS if words in (k, k + "s")), None)
    kind = kind or {"groceries": "grocery", "supermarket": "grocery", "grocery store": "grocery", "grocery stores": "grocery",
                    "coffee": "cafe", "coffee shop": "cafe", "coffee shops": "cafe", "train": "transit", "station": "transit",
                    "daycare": "childcare", "libraries": "library", "pharmacies": "pharmacy", "dog": "dog park"}.get(words)  # fmt: skip
    if kind is None:
        raise ToolError(f'"{args.kind}" is not covered. Kinds available: {", ".join(NEARBY_KINDS)}.')
    try:
        home = desk.home(args.around)
        spot = Spot(home.address, home.lat, home.lon)
        desk.shown = [home.id]
    except ToolError:
        spot = desk.spot(args.around)
    found = desk.maps.nearby(spot, kind)
    text = f"Closest for {kind} to {spot.name}, straight-line miles: " + "; ".join(f"{p.name} {m}" for p, m in found)
    block = {
        "type": "nearby", "kind": kind, "around": vars(spot),
        "places": [{"name": p.name, "lat": p.lat, "lon": p.lon, "miles": m} for p, m in found],
    }  # fmt: skip
    return Result(text, block, [MAP_SOURCE])


class AreaFacts(Args):
    areas: Words = Field(default_factory=list, description="one to four areas; leave empty for metro Austin only")


def area_facts(desk: Desk, args: AreaFacts) -> Result:
    data = load_json("areas.json")
    figures = {a["name"]: a for a in data["areas"]}
    names = [desk.area(t)[0] for t in args.areas if t.lower() not in ("austin", "metro austin", "austin, tx")][:4]
    rows = []
    for name in dict.fromkeys(names):
        homes = [h.price for h in desk.catalog.homes if h.area == name and h.deal == "sale"]
        figure = figures[name]
        rows.append({
            "name": name, "zip": figure["zip"], "median_home_value": int(figure["median_home_value"]),
            "median_rent": int(figure["median_rent"]), "median_year_built": int(figure["median_year_built"]),
            "homes_for_sale": len(homes),
        })  # fmt: skip
    points = data["price_index"]["points"]
    latest, year_ago, five_ago = points[-1], points[-5], points[-21]
    change = {
        "year": round((latest[1] / year_ago[1] - 1) * 100, 1),
        "five_years": round((latest[1] / five_ago[1] - 1) * 100, 1),
    }
    lines = [f"{r['name']} ({r['zip']}): median home value ${r['median_home_value']:,}, median rent ${r['median_rent']:,},"
             f" median year built {r['median_year_built']}, {r['homes_for_sale']} homes for sale here" for r in rows]  # fmt: skip
    lines.append(
        f"Metro Austin house prices, quarter starting {latest[0]}: {_change(change['year'])} on a year earlier,"
        f" {_change(change['five_years'])} on five years earlier. Past figures, not a forecast."
    )
    sources = [{"label": data["price_index"]["source"], "url": data["price_index"]["url"]}]
    if rows:
        sources.insert(0, {"label": data["source"], "url": data["url"]})
    return Result(
        "\n".join(lines), {"type": "area", "areas": rows, "price_index": points[-24:], "change": change}, sources
    )


def _change(percent: float) -> str:
    return f"{'up' if percent >= 0 else 'down'} {abs(percent)}%"


class AddPlace(Args):
    name: str = Field(description="short name, such as Work or Gym")
    where: str = Field(description="the landmark, area or address")
    trips: Number = Field(None, description="round trips a week; 5 for a full-time job")
    who: Literal["user", "partner"] = Field("user", description="partner when it is the other person's place")
    partner_name: str | None = Field(None, description="the partner's name, if given")


def add_place(desk: Desk, args: AddPlace) -> Result:
    spot = desk.spot(args.where)
    trips = 5 if args.trips is None else max(0, min(21, args.trips))
    entry = PlaceEntry(
        name=args.name.strip()[:60] or spot.name, where=spot.name, lat=spot.lat, lon=spot.lon, trips=trips
    )
    owner = _owner(desk, whose_place(desk.message, args.where) or args.who, args.partner_name)
    others = [p for p in owner.places if p.name.lower() != entry.name.lower()]
    if len(others) >= MAX_PLACES:
        raise ToolError(
            f"There are already {MAX_PLACES} places: {', '.join(p.name for p in others)}. Ask which to remove."
        )
    owner.places = [*others, entry]
    whose = f" for {owner.name}" if isinstance(owner, Partner) else ""
    text = f"Added {entry.name} at {spot.name}{whose}, {trips:g} round trips a week. Rankings now count it."
    return Result(text, _profile_block(desk))


_THEM = r"\b[Mm]y (?:wife|husband|partner|girlfriend|boyfriend|spouse|fianc[eé]e?)\b(?:,? [A-Z][a-z]+)?|\b(?:[Hh]e|[Ss]he|[Tt]hey)\b"
_ME = r"\bI(?:'m)?\b|\b[Mm]y (?:work|job|office|commute|gym|school)\b"


def whose_place(message: str, where: str) -> str | None:
    """Who the user said goes to a place: whoever was named last before it. Small models mix this up."""
    words = [w for w in re.findall(r"\w+", where) if len(w) > 3]
    at = min((i for w in words if (i := message.lower().find(w.lower())) >= 0), default=-1)
    if at < 0 or not re.search(_THEM, message):
        return None
    before = message[:at].replace("\u2019", "'")
    them = max((m.start() for m in re.finditer(_THEM, before)), default=-1)
    me = max((m.start() for m in re.finditer(_ME, before)), default=-1)
    return None if them == me else "partner" if them > me else "user"


def _owner(desk: Desk, who: str, name: str | None) -> Profile | Partner:
    """Whose priorities to change. The partner is added when first mentioned."""
    if who == "user":
        return desk.profile
    if desk.profile.partner is None:
        desk.profile.partner = Partner()
    # Small models often leave the name out, even when the user gave it.
    given = re.search(
        r"\bmy (?:wife|husband|partner|girlfriend|boyfriend|spouse|fianc[eé]e?),? ([A-Z][a-z]+)", desk.message
    )
    if name := (name or "").strip()[:40] or (given and given[1]):
        desk.profile.partner.name = name
    return desk.profile.partner


class RemovePlace(Args):
    name: str = Field(description="name of the saved place")


def remove_place(desk: Desk, args: RemovePlace) -> Result:
    left = [p for p in desk.profile.places if p.name.lower() != args.name.lower()]
    if len(left) == len(desk.profile.places):
        raise ToolError(f"No saved place called {args.name}. Saved: {', '.join(p.name for p in left) or 'none'}.")
    desk.profile.places = left
    return Result(f"Removed {args.name}.", _profile_block(desk))


class SetPriorities(Args):
    hour_value: Number = Field(None, description="dollars an hour of travel is worth to the user")
    wishes: Features | None = Field(None, description=f"nice to have, not required; any of: {', '.join(FEATURES)}")
    monthly_limit: Whole = Field(None, description="most the user wants to spend a month, all in")
    down_payment: Whole = Field(None, description="planned down payment in dollars")
    who: Literal["user", "partner"] = Field("user", description="partner when these are the other person's")
    partner_name: str | None = Field(None, description="the partner's name, if given")


def set_priorities(desk: Desk, args: SetPriorities) -> Result:
    limit = args.monthly_limit
    if guard.is_home_price(limit, desk.message):
        raise ToolError(
            f"${limit:,} is a price for a home, not a monthly amount, so nothing was saved. Call find_homes with"
            f" price_max {limit} and the user's other conditions, or rank_homes if they asked which is best."
        )
    changes = {k: v for k, v in args.model_dump(exclude={"who", "partner_name"}).items() if v is not None}
    unknown = []
    if wishes := changes.get("wishes"):
        unknown = [w for w in wishes if w not in FEATURES]
        changes["wishes"] = [w for w in dict.fromkeys(wishes) if w in FEATURES]
    if not any(v or v == 0 for v in changes.values()):
        raise ToolError("Nothing to change. " + (f"Not recorded in listings: {', '.join(unknown)}." if unknown else ""))
    if wishes := changes.get("wishes"):
        # "Sam would love a yard, I'd like an office": each wish goes to whoever was named last before it.
        theirs = [w for w in wishes if (whose_place(desk.message, w.split()[-1]) or args.who) == "partner"]
        mine = [w for w in wishes if w not in theirs]
        if theirs and mine:
            _owner(desk, "partner", args.partner_name).wishes = theirs
            changes["wishes"] = mine
            args.who = "user"
        elif theirs:
            args.who = "partner"
        else:
            args.who = "user"
    own = {k: changes.pop(k) for k in ("hour_value", "wishes") if k in changes} if args.who == "partner" else {}
    for key, value in own.items():
        setattr(_owner(desk, "partner", args.partner_name), key, value)
    desk.profile = Profile(**(desk.profile.model_dump() | changes))
    changes |= own
    text = "Updated: " + "; ".join(f"{k.replace('_', ' ')} {', '.join(v) if isinstance(v, list) else f'{v:,g}' if v < 1000 else f'${v:,}'}"
                                   for k, v in changes.items())  # fmt: skip
    return Result(text + ". Rankings now use this.", _profile_block(desk))


def _profile_block(desk: Desk) -> dict:
    return {"type": "profile", "profile": desk.profile.model_dump()}


class SaveHome(Args):
    home: str = Field(description="home id")
    saved: bool = Field(True, description="false to take it off the saved list")


def save_home(desk: Desk, args: SaveHome) -> Result:
    home = desk.home(args.home)
    if args.saved and home.id not in desk.saved:
        desk.saved.append(home.id)
    elif not args.saved and home.id in desk.saved:
        desk.saved.remove(home.id)
    text = f"{'Saved' if args.saved else 'Removed from saved homes:'} {home.address} ({home.id}). Saved homes now: {len(desk.saved)}."
    return Result(text, {"type": "saved", "home": home.as_dict(), "saved": args.saved})


def list_saved(desk: Desk, args: NoArgs) -> Result:
    homes = [h for h in map(desk.catalog.find, desk.saved) if h]
    if not homes:
        return Result("No homes saved yet.")
    desk.shown = [h.id for h in homes]
    return Result("Saved homes:\n" + "\n".join(h.line() for h in homes), _homes_block("Saved homes", homes))


class SharedListArgs(Args):
    home: str | None = Field(None, description="id or address, only when they ask about the votes on one home")


NO_LIST = (
    "You aren't sharing a list with anyone yet. Start one on the shared list page, then send the link to the person"
    " you're looking with. You can both vote and comment on each home."
)


def shared_list(desk: Desk, args: SharedListArgs) -> Result:
    if desk.shared is None:
        return Result(NO_LIST, say=NO_LIST)
    message = desk.message
    together = guard.names_agreed_homes(message)
    both = desk.shared.in_state("both")
    # Small models open the list when the question is about the homes on it.
    if together and len(both) > 1 and re.search(r"\bcompare\b", message, re.I):
        return compare_homes(desk, CompareHomes(homes=both[:4]))
    if together and both and re.search(r"\bbest\b", message, re.I):
        return rank_homes(desk, RankHomes(homes=both))

    block = build_shortlist(desk)
    home = _home_on_list(desk, args.home) if block["partner"] else None
    row = home and next((r for r in block["homes"] if r["home"]["id"] == home.id), None)
    if home:
        text = shortlist.about_home(block, row) if row else f"{home.address} isn't on your shared list."
        desk.shown = [home.id]
    elif together and block["partner"]:
        text = shortlist.agreed(block)
        desk.shown = both or desk.shared.in_state("maybe") or desk.shown
    else:
        text = shortlist.answer(block)
        desk.shown = [r["home"]["id"] for r in block["homes"] if r["state"] != "out"][:SHOWN] or desk.shown

    if guard.wants_to_change_list(message, desk.partner_on_list):
        text = "I can't vote, comment or change the shared list for you. You can do that on its page." + (
            f" {text}" if home else ""
        )
    elif guard.guesses_for(message, desk.partner_on_list):
        text = f"I only know how {desk.partner_on_list} voted, not what {desk.partner_on_list} would choose. {text}"
    elif re.search(r"\b(?:comment\w*|sa(?:y|id))\b", message, re.I):
        text = f"Comments stay between the two of you, so I can't read them. They're on the shared list. {text}"
    return Result(text, block, say=text)


def _home_on_list(desk: Desk, given: str | None) -> Home | None:
    """The one home a question is about. Small models name one even when the question is about them all, or leave it out."""
    message = desk.message.lower()
    pointed = re.search(
        r"\b(?:first|second|third|fourth|fifth|sixth)(?= (?:one|home|house|place)\b)|\b(?:this|that) (?:one|home|house|place)\b|\bit\b",
        message,
    )
    wanted = [m for m in re.findall(r"\bpl-\d+\b", message)] or [
        h.address for h in desk.catalog.homes if h.address.lower() in message
    ]
    if not wanted and pointed:
        # "It" is the open page, or the only home talked about last.
        alone = desk.page_home or (desk.shown[0] if len(desk.shown) == 1 else None)
        wanted = (
            [pointed[0]] if pointed[0] in ("first", "second", "third", "fourth", "fifth", "sixth") else [alone or given]
        )
    if desk.said is None and not message:
        wanted = [given]
    try:
        return desk.home(wanted[0]) if wanted and wanted[0] else None
    except ToolError:
        return None


def build_shortlist(desk: Desk) -> dict:
    """The shared list as this visitor sees it. Comments are counted here, not quoted: this block is stored with the chat."""
    homes = [h for h in (desk.catalog.find(i) for i, _ in desk.shared.homes) if h]
    quick = Maps(live=False) if desk.maps.live else desk.maps
    want, assumed = desk.priorities(), desk.assumptions()
    return shortlist.build(
        desk.shared, desk.catalog, {h.id: decide.score(h, want, assumed, quick).monthly for h in homes}
    )


class PlanTour(Args):
    homes: Words = Field(
        default_factory=list,
        description="ids of the homes to visit, only if the user said which; leave out for their saved homes",
    )
    start: str | None = Field(None, description="where they set off from, if they said")
    time: str | None = Field(None, description="when they start, such as 9:30 am, if they said")
    finish_by: str | None = Field(None, description="when they must be done, such as 1 pm, if they said")
    hours: Number = Field(None, description="how many hours they have, if they said")
    minutes_each: Whole = Field(None, description="minutes to spend in each home, if they said")


_COUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "half": 0.5}
_POINTS = re.compile(
    r"\b(?:these|those|them|both|all|first|second|third|fourth|fifth|last|top|two|three|four|five|this|it|that|[2-6])\b",
    re.I,
)


def _agreed(desk: Desk) -> tuple[list[Home], str] | None:
    """The homes both people want, when the message is about their shared list. Small models pass others too."""
    if not desk.shared or not guard.names_shared_homes(desk.message):
        return None
    for state, basis in (("both", "the homes you both want"), ("maybe", "the homes neither of you ruled out")):
        if homes := [h for h in map(desk.catalog.find, desk.shared.in_state(state)) if h]:
            return homes, basis
    raise ToolError(
        "No home on the shared list has a vote from both people without a no. Say that, and suggest voting first."
    )


def _to_visit(desk: Desk, refs: list[str]) -> tuple[list[Home], str]:
    """The homes to choose from, and where that list came from."""
    said = (desk.said or "").lower()
    if agreed := _agreed(desk):
        return agreed
    if not re.search(r"\bsaved\b", desk.message, re.I):
        pointed = desk.said is None or bool(_POINTS.search(desk.message)) or not guard.asks_tour(desk.message)
        picked = [
            h for h in map(desk.home, refs)
            if h.id.lower() in said or h.address.lower() in said or (pointed and h.id in {*desk.shown, desk.page_home}) or desk.said is None
        ]  # fmt: skip
        if picked:
            return list(dict.fromkeys(picked)), "the homes you named"
        if desk.page_home and re.search(r"\b(?:this|it|here)\b", desk.message, re.I):
            return [desk.home(desk.page_home)], "the homes you named"
    for ids, basis in ((desk.saved, "your saved homes"), (desk.shown, "the homes shown last")):
        if homes := [h for h in map(desk.catalog.find, ids) if h]:
            return homes, basis
    if desk.page_home:
        return [desk.home(desk.page_home)], "the home you have open"
    raise ToolError("There are no homes to visit yet. Ask which homes, or suggest saving some first.")


def plan_tour(desk: Desk, args: PlanTour) -> Result:
    said = (desk.said or "").lower()
    if args.start and re.match(r"\s*\d{1,2}(?::\d\d)?\s*(?:[ap]\.?m\.?)?\s*$", args.start, re.I):
        args.time, args.start = args.start, None  # "Start at 9" is a time, not a place.
    begin, until = (tour.read_time(t) if t else None for t in (args.time, args.finish_by))
    hours, each, start = args.hours, args.minutes_each, args.start
    if desk.said is not None:  # Small models fill in times and starting points that nobody mentioned.
        figures = {*guard.numbers(said), *(n for word, n in _COUNTS.items() if re.search(rf"\b{word}\b", said))}

        def was_said(minute: int | None) -> bool:
            if minute is None:
                return False
            words = {13 * 60: "afternoon", 12 * 60: "noon|midday", 9 * 60: "morning"}.get(minute)
            return bool({minute // 60, (minute // 60 - 1) % 12 + 1} & figures or (words and re.search(words, said)))

        begin, until = (minute if was_said(minute) else None for minute in (begin, until))
        hours = hours if hours in figures and "hour" in said else None
        each = each if each in figures and "min" in said else None
        words = [w for w in re.findall(r"\w{3,}", (start or "").lower()) if w not in ("the", "from", "home", "austin")]
        start = start if any(w in said for w in words) else None
    homes, basis = _to_visit(desk, args.homes)
    begin = tour.START if begin is None else begin
    minutes = until - begin if until and until > begin else round(hours * 60) if hours else None
    block = build_tour(desk, homes, basis, desk.spot(start) if start else None, begin, each or tour.EACH, minutes)
    desk.shown = [s["home"]["id"] for s in block["stops"]]
    return Result(_tour_text(block), block, [MAP_SOURCE], say=tour_answer(block))


def build_tour(
    desk: Desk, homes: list[Home], basis: str, start: Spot | None, begin: int, each: int, minutes: int | None = None
) -> dict:
    """The figures behind both the tool and the API."""
    if not 10 <= each <= 180:
        raise ToolError("Plan between 10 minutes and 3 hours in each home.")
    assumed, limit = desk.assumptions(), desk.profile.monthly_limit
    quick = Maps(live=False) if desk.maps.live else desk.maps
    mine = {s.home.id: s for s in decide.rank(homes, desk.priorities(), assumed, quick)}
    partner = desk.profile.partner
    if partner:
        rows = together.rank_together(homes, (desk.priorities(), desk.partner_priorities()), assumed, quick)
        rows.sort(key=lambda r: bool(limit) and r.monthly > limit)
        ranked, monthly = [r.home for r in rows], {r.home.id: r.monthly for r in rows}
        missing = {r.home.id: list(dict.fromkeys([*r.missing[0], *r.missing[1]])) for r in rows}
    else:
        ranked, monthly = [s.home for s in mine.values()], {i: s.monthly for i, s in mine.items()}
        missing = {i: s.missing for i, s in mine.items()}

    left_out = []
    affordable = [h for h in ranked if not limit or monthly[h.id] <= limit]
    if basis != "the homes you named" and affordable:
        left_out = [{"home": h.as_dict(), "why": f"${monthly[h.id]:,} a month is over your limit of ${limit:,}"}
                    for h in ranked if h not in affordable]  # fmt: skip
        ranked = affordable
    stops, dropped = tour.fit(ranked, start, begin, each, minutes, desk.maps)
    for home in dropped:
        better = None if partner else mine[home.id].beaten_by
        why = (
            f"{desk.home(better).address} is at least as good on every count"
            if better
            else "it ranks below the others for you"
        )
        reason = "no time for it" if minutes else f"{tour.MOST_STOPS} stops is the most for one day"
        left_out.append({"home": home.as_dict(), "why": f"{reason}, and {why}"})

    visited = [s.home for s in stops]
    best = next(h for h in ranked if h in visited)
    driving = sum(s.drive.minutes for s in stops if s.drive)
    listed = [h for h in homes if h in visited]
    rows = []
    for stop in stops:
        home = stop.home
        trips = [(f"{t['place']}", t["minutes"]) for t in decide.travel_for(home, desk.priorities().places, desk.maps)]
        if partner:
            theirs = decide.travel_for(home, desk.partner_priorities().places, desk.maps)
            trips += [(f"{t['place']} ({partner.name})", t["minutes"]) for t in theirs]
        rows.append({
            "home": home.as_dict(), "arrive": stop.arrive, "leave": stop.leave, "monthly": monthly[home.id],
            "drive": stop.drive and {"minutes": stop.drive.minutes, "miles": stop.drive.miles,
                                     "path": [list(p) for p in stop.drive.path], "estimated": stop.drive.estimated},
            "favorite": home is best and len(stops) > 1,
            "against": None if home is best else _against(home, best, monthly),
            "checks": tour.checks(home, missing[home.id], trips),
        })  # fmt: skip
    return {
        "type": "tour",
        "stops": rows,
        "start": start and {"name": start.name, "lat": start.lat, "lon": start.lon},
        "begin": begin,
        "finish": stops[-1].leave,
        "each": each,
        "minutes": minutes,
        "late": max(0, stops[-1].leave - begin - minutes) if minutes else 0,
        "driving": driving,
        "less_driving": max(0, tour.driving(listed, start) - tour.driving(visited, start)),
        "basis": basis,
        "left_out": left_out,
        "notes": [
            "Drive times are for weekday traffic, so a weekend can be quicker. Times are rounded up to five minutes.",
            "Nothing is booked. Agree each time with whoever lists the home.",
            "The checks come from the listing and what you said matters. They don't replace an inspection.",
        ],
    }


def _against(home: Home, best: Home, monthly: dict[str, int]) -> str:
    """How a home differs from the favorite, to keep in mind while standing in it."""
    gap, room = monthly[home.id] - monthly[best.id], home.sqft - best.sqft
    parts = [f"${abs(gap):,} {'more' if gap > 0 else 'less'} a month" if gap else "The same monthly cost"]
    if abs(room) >= 100:
        parts.append(f"{abs(room):,} sqft {'more' if room > 0 else 'less'} space")
    return f"{' and '.join(parts)} than {best.address}."


TOUR_CLOSE = "Nothing is booked, so agree the times with whoever lists each home."


def tour_answer(block: dict) -> str:
    stops = block["stops"]
    first = stops[0]
    if len(stops) == 1:
        lines = [f"At {first['home']['address']}, start with these. {' '.join(c['text'] for c in first['checks'][:3])}"]
    else:
        names = [f"{s['home']['address']} at {tour.clock(s['arrive'])}" for s in stops]
        leave = f"Leave {block['start']['name']} at {tour.clock(block['begin'])}. " if block["start"] else ""
        lines = [
            f"{leave}Visit {', '.join(names[:-1])} and {names[-1]}.",
            f"You'd finish at {tour.clock(block['finish'])}, with {tour.length(block['driving'])} of driving.",
        ]
        if block["basis"] != "the homes you named":
            lines.append(f"These come from {block['basis']}.")
    for out in block["left_out"][:2]:
        lines.append(f"I left out {out['home']['address']}: {out['why']}.")
    if (more := len(block["left_out"]) - 2) > 0:
        lines.append(f"The card shows {more} more that I left out.")
    if block["late"]:
        lines.append(f"Even one home runs {tour.length(block['late'])} over the time you have.")
    if len(stops) > 1:
        lines.append(f"The card lists what to check at each one. {TOUR_CLOSE}")
    return " ".join(lines)


def _tour_text(block: dict) -> str:
    lines = [tour_answer(block)]
    for i, stop in enumerate(block["stops"], 1):
        drive = f"{stop['drive']['minutes']} min drive, " if stop["drive"] else ""
        lines.append(f"{i}. {stop['home']['address']}: {drive}{tour.clock(stop['arrive'])} to {tour.clock(stop['leave'])}."
                     f" Check: {' '.join(c['text'] for c in stop['checks'][:3])}")  # fmt: skip
    return "\n".join(lines)


class DecisionReport(FilterArgs):
    homes: Words = Field(
        default_factory=list, description="ids to put in the report, only if they said which; leave out for saved homes"
    )


REPORT_POOL = 12  # homes that are ranked again for every change that is tried


def decision_report(desk: Desk, args: DecisionReport) -> Result:
    try:
        homes, basis, about = _to_report(desk, args)
        block = build_report(desk, homes, basis, about)
    except ToolError as error:
        if str(error) != TOO_FEW:
            raise
        return Result(TOO_FEW, say=TOO_FEW)
    desk.shown = [row["home"]["id"] for row in block["homes"]]
    text = report.answer(block, 3 if guard.asks_what_changes(desk.message) else 1)
    if re.search(r"\b(?:e-?mail|send|text)\b", desk.message, re.I):
        text = f"I can't send it for you. {text}"
    sale = block["homes"][0]["home"]["deal"] == "sale"
    return Result(text, block, [_rate_source()] if sale else [], say=text)


_CONDITION = re.compile(
    r"\b(?:under|below|over|less than|up to|at most|max)\b.{0,6}\d|\b\d[- ]?(?:\+ ?)?(?:beds?|bedrooms?|br)\b", re.I
)
_EXCEPT = re.compile(r"\b(?:leave out|leaving out|without|except|exclude|excluding|remove|drop|skip|not)\b(.*)", re.I)
_ORDER = ("first", "second", "third", "fourth", "fifth", "sixth")


def _mentioned(desk: Desk, text: str) -> list[Home]:
    """The homes these words name: ids, addresses, or places in what was shown last."""
    text, shown = text.lower(), [h for h in map(desk.catalog.find, desk.shown) if h]
    found = [h for h in desk.catalog.homes if re.search(rf"\b{h.id.lower()}\b", text) or h.address.lower() in text]
    if several := re.search(rf"\b(?:first|top|best) ({'|'.join(_COUNTS)}|[2-6])\b", text):
        word = several[1]
        return [*found, *shown[: int(_COUNTS.get(word) or word)]]
    found += [shown[i] for i, word in enumerate(_ORDER) if i < len(shown) and re.search(rf"\b{word}\b", text)]
    if shown and re.search(r"\blast (?:one|home|house)\b", text):
        found.append(shown[-1])
    if re.search(r"\b(?:these|those|them|both|all of)\b", text):
        found += shown
    if desk.page_home and re.search(r"\bthis (?:one|home|house|place|listing)\b", text):
        found.append(desk.home(desk.page_home))
    return list(dict.fromkeys(found))


def _to_report(desk: Desk, args: DecisionReport) -> tuple[list[Home], str, Home | None]:
    """The homes to compare, where that list came from, and the one home it is about, if it is about one."""
    if agreed := _agreed(desk):
        return *agreed, None
    if desk.said is None:  # No words to go by, so the arguments are all there is.
        named, out = [desk.home(ref) for ref in args.homes], []
    else:
        parts = _EXCEPT.split(desk.message, maxsplit=1)
        named, out = _mentioned(desk, parts[0]), _mentioned(desk, parts[1]) if len(parts) > 1 else []
        if re.search(r"\bsaved\b", parts[0], re.I):
            named = []
    if len(named) > 1:
        return [h for h in named if h not in out], "the homes you named", None
    if named and named[0].deal == "sale":
        others, basis = _alternatives(desk, named[0])
        return [named[0], *(h for h in others if h not in out)], f"{named[0].address} and {basis}", named[0]
    if _CONDITION.search(desk.message):
        filters, _ = _filters(desk, args)
        return desk.catalog.search(filters), filters.describe(), None
    found = desk.catalog.search(desk.filters) if desk.filters else []
    for ids, basis in (
        (desk.saved, "your saved homes"),
        (desk.shown, "the homes shown last"),
        ([h.id for h in found], "your last search"),
    ):
        homes = [h for h in map(desk.catalog.find, ids) if h]
        if len(homes) > 1:
            return [h for h in homes if h not in out], basis, None
    raise ToolError(TOO_FEW)


TOO_FEW = "A report compares homes, so it needs at least two. Save the ones you're thinking about first."


def build_report(desk: Desk, homes: list[Home], basis: str, about: Home | None = None) -> dict:
    """The page as data, for both the tool and the API. `about` always gets a place on it."""
    left_out = []
    homes = list(dict.fromkeys(homes))
    if basis != "the homes you named" and desk.shared:
        ruled_out = {h for h in homes if desk.shared.vote(h.id, desk.shared.me) == "no" and h != about}
        if ruled_out and len(homes) - len(ruled_out) > 1:
            homes = [h for h in homes if h not in ruled_out]
            left_out.append(f"{_count(len(ruled_out), 'home')} you voted no on")
    # A rent and a mortgage payment buy different things, so one page holds one kind.
    deals = [h.deal for h in homes]
    deal = about.deal if about else max(("sale", "rent"), key=deals.count)
    if other := len(homes) - deals.count(deal):
        homes = [h for h in homes if h.deal == deal]
        left_out.append(_count(other, "rental" if deal == "sale" else "home") + (" for sale" if deal == "rent" else ""))
    if len(homes) < 2:
        raise ToolError(TOO_FEW)

    assumed, partner = desk.assumptions(), desk.profile.partner
    wants = (desk.priorities(), *([desk.partner_priorities()] if partner else []))
    quick = Maps(live=False) if desk.maps.live else desk.maps
    considered = len(homes)
    first = [s.home for s in report.Case(tuple(homes), wants, assumed, quick).order()]
    kept = first[:REPORT_POOL]
    if about and about not in kept:
        kept[-1] = about
    case = report.Case(tuple(kept), wants, assumed, desk.maps)
    order = case.order()
    best = order[0].home
    shown = order[: report.SHOWN]
    if about and about not in [s.home for s in shown]:
        shown = [*shown[:-1], next(s for s in order if s.home == about)]

    votes = desk.shared if desk.shared and desk.shared.partner else None
    rows, wins, why = [], {}, ""
    scored = {s.home.id: s for s in decide.rank(kept, wants[0], assumed, desk.maps)}
    if partner:
        people = together.rank_together(kept, wants, assumed, desk.maps)
        why = together.explain(next(r for r in people if r.home == best), ("you", partner.name))
        fair = together.fairest(people).home
        if fair != best:
            why += f" {fair.address} is the fairest: the one who gives up more gives up the least there."
    else:
        ranked = [scored[s.home.id] for s in order]
        tested = robust.stress(ranked[:SHOWN], wants[0], assumed)
        wins, why = tested.wins, robust.verdict(ranked[:SHOWN], tested)
    why = re.sub(rf"^{re.escape(best.address)}\b", "It", why)  # The headline has just named it.
    if about and about != best:
        spot = next(i for i, s in enumerate(order) if s.home == about)
        why += f" {about.address} comes {_ORDER[spot] if spot < len(_ORDER) else f'number {spot + 1}'}."
    for one in shown:
        home, mine = one.home, scored[one.home.id]
        rival = next(s for s in order if s.home != best) if home == best else order[0]
        worth = offer.ceiling(one, rival, assumed, case.limit).price if deal == "sale" else None
        seen = votes and any(h == home.id for h, _ in votes.homes) and votes.vote(home.id, votes.me)
        theirs = [score.hours for score in (decide.score(home, w, assumed, desk.maps) for w in wants[1:])]
        rows.append({
            "home": home.as_dict(),
            "place": order.index(one) + 1,
            "monthly": one.monthly,
            "over_limit": max(0, one.monthly - case.limit) if case.limit else 0,
            "hours": [mine.hours, *theirs],
            "missing": list(dict.fromkeys(w for want in wants for w in want.wishes if w not in home.features)),
            "wins": wins.get(home.id),
            "worth": worth,
            "votes": {"mine": seen, "theirs": votes.vote(home.id, votes.partner)} if seen else None,
            "against": None if home == best else report.gaps(home, best, case, partner.name if partner else ""),
        })  # fmt: skip
    changes = report.changes(case, order)
    if votes and (text := _votes_text(votes, best, order)):
        changes.insert(0, {"kind": "votes", "text": text})
    trips = [(t["place"], t["minutes"]) for t in scored[best.id].travel]
    if partner:
        theirs = decide.travel_for(best, wants[1].places, desk.maps)
        trips += [(f"{t['place']} ({partner.name})", t["minutes"]) for t in theirs]
    visits = build_tour(desk, [s.home for s in shown], "the homes you named", None, tour.START, tour.EACH)
    return {
        "type": "report",
        "date": datetime.now(ZoneInfo("America/Chicago")).date().isoformat(),
        "best": best.id,
        "headline": f"{best.address} comes out best of {_count(considered, 'home')}.",
        "why": why,
        "basis": basis,
        "asked": [h.id for h in homes][:MOST_REPORTED],
        "about": about.id if about else None,
        "considered": considered,
        "left_out": left_out,
        "names": ["You", partner.name] if partner else ["You"],
        "voter": votes.partner.name if votes else None,
        "homes": rows,
        "changes": changes[: report.MOST_CHANGES],
        "tested": "" if changes else report.tested(case),
        "checks": [c["text"] for c in tour.checks(best, rows[0]["missing"], trips)[:4]],
        "visits": {
            "stops": [{"address": s["home"]["address"], "arrive": s["arrive"]} for s in visits["stops"]],
            "finish": visits["finish"],
            "driving": visits["driving"],
        },
        "settings": {
            "places": [{"name": p.name, "trips": p.trips} for p in wants[0].places],
            "hour_value": wants[0].hour_value,
            "wishes": list(wants[0].wishes),
            "monthly_limit": case.limit,
            "down_payment": assumed.down_payment,
            "down_percent": assumed.down_percent,
            "rate": assumed.rate if deal == "sale" else None,
            "partner_places": [{"name": p.name, "trips": p.trips} for w in wants[1:] for p in w.places],
        },
        "notes": [
            *assumed.notes(deal),
            *(
                ["Travel isn't counted, because no regular places are saved."]
                if not any(w.places for w in wants)
                else []
            ),
            *([f"The changes were tried on the best {REPORT_POOL} homes."] if considered > REPORT_POOL else []),
            *(
                [
                    "What a home is worth to you is measured against the best other home here. It is not its market value."
                ]
                if deal == "sale"
                else []
            ),
        ],
    }


MOST_REPORTED = 50


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'s' * (number != 1)}"


def _votes_text(votes: SharedList, best: Home, order: list[offer.Side]) -> str:
    """What the two votes say about the home that came first. A vote that is still hidden stays hidden."""
    name, state = votes.partner.name, votes.state(best.id)
    if state in ("split", "out") and votes.vote(best.id, votes.partner) == "no":
        agreed = next((s.home for s in order if votes.state(s.home.id) == "both"), None)
        rest = f" Of the homes you both want, {agreed.address} comes first." if agreed else ""
        return f"{name} voted no on {best.address}.{rest}"
    if state == "you" and any(h == best.id for h, _ in votes.homes):
        return f"You haven't voted on {best.address} on the list you share with {name}."
    if state == "them":
        return f"{name} hasn't voted on {best.address} yet."
    return ""


class Decline(Args):
    topic: Literal[tuple(guard.REPLIES)] = Field(description="why it can't be answered")


def decline(desk: Desk, args: Decline) -> Result:
    if args.topic in ("valuation", "investment", "legal") and guard.asks_offer(desk.message):
        raise ToolError(
            "This can be answered: call offer_limit for the home they mean. It gives their own limit, not market value."
        )
    if args.topic == "agent" and guard.asks_tour(desk.message):
        raise ToolError("Nothing has to be booked: call plan_tour. It orders the visits and lists what to check.")
    return Result(guard.REPLIES[args.topic], final=True)


@dataclass(frozen=True)
class Tool:
    run: Callable[[Desk, Any], Result]
    args: type[Args]
    about: str
    doing: str  # shown while it runs


TOOLS = {
    "find_homes": Tool(find_homes, FindHomes, "Search homes for sale or rent by price, size, area, features or closeness to a place.", "Searching homes"),
    "show_home": Tool(show_home, OneHome, "Everything about one home, with its full monthly cost.", "Opening the home"),
    "similar_homes": Tool(similar_homes, OneHome, "Homes most like a given one.", "Looking for similar homes"),
    "compare_homes": Tool(compare_homes, CompareHomes, "Compare two to four specific homes side by side.", "Comparing homes"),
    "rank_homes": Tool(rank_homes, RankHomes, "Rank homes from best to worst for this user, or for a couple when a partner is known, by full monthly cost and travel time. Use it for best, which should I pick, trade-offs, worth it, and what-if questions.", "Weighing cost against time"),
    "prefer_home": Tool(prefer_home, PreferHome, "Record that the user likes one home more than another, to learn what they value.", "Learning from your choice"),
    "rent_or_buy": Tool(rent_or_buy, RentOrBuy, "Compare the total cost of buying a home with renting, year by year.", "Comparing buying with renting"),
    "offer_limit": Tool(offer_limit, OfferLimit, "The most a home for sale is worth to this user against their next-best option, and what a price cut, seller credit or lower rate would save. Use it for how much to offer, the most they should pay, what a home is worth to them, seller credits and points.", "Working out your limit"),
    "monthly_cost": Tool(monthly_cost, MonthlyCost, "Monthly cost or mortgage payment of a home or a price.", "Working out the monthly cost"),
    "affordability": Tool(affordability, Affordability, "How much home someone can afford, from income, debts and savings.", "Working out what fits"),
    "mortgage_rates": Tool(mortgage_rates, NoArgs, "Current average mortgage rates.", "Checking rates"),
    "travel_times": Tool(travel_times, TravelTimes, "Drive time from homes to a place, or to the user's saved places.", "Measuring drive times"),
    "nearby": Tool(nearby, Nearby, "Closest shops, parks, schools and other places to a home or area.", "Looking around the area"),
    "area_facts": Tool(area_facts, AreaFacts, "Home values, rents and price trends for areas or metro Austin.", "Reading area figures"),
    "add_place": Tool(add_place, AddPlace, "Remember somewhere the user goes regularly, such as work, so rankings count the trip.", "Adding your place"),
    "remove_place": Tool(remove_place, RemovePlace, "Forget a saved place.", "Removing the place"),
    "set_priorities": Tool(set_priorities, SetPriorities, "Remember nice-to-haves, a monthly limit, the down payment or what an hour is worth.", "Updating your priorities"),
    "save_home": Tool(save_home, SaveHome, "Save a home to the user's list, or take it off.", "Updating saved homes"),
    "plan_tour": Tool(plan_tour, PlanTour, "Plan a day of visiting homes: which saved homes to see, in what order, at what times, and what to check or ask at each. Also for what to look for at one home. It books nothing.", "Planning the visits"),
    "decision_report": Tool(decision_report, DecisionReport, "Put the decision on one page they can download as a PDF: the top homes, their trade-offs and what would change the answer. Only when they ask for a report, a page, a PDF or something to print.", "Writing the report"),
    "list_saved": Tool(list_saved, NoArgs, "The homes the user saved.", "Opening saved homes"),
    "shared_list": Tool(shared_list, SharedListArgs, "The list this user votes on with someone else: which homes both want, where they disagree, and who still has to vote. It can't vote, comment or invite.", "Comparing your votes"),
    "decline": Tool(decline, Decline, "Use instead of answering when a message is about legal, tax or investment advice, a home's market value, school ratings, safety, who lives in an area, contacting an agent, selling a home, places outside the Austin area, or anything that isn't about finding a home.", "Thinking"),
}  # fmt: skip


def _schema(args: type[Args]) -> dict:
    """A compact JSON schema: small models do better without nulls, defaults and titles."""
    properties = {}
    raw = args.model_json_schema()
    for name, spec in raw.get("properties", {}).items():
        core = next((o for o in spec.get("anyOf", []) if o.get("type") != "null"), spec)
        clean = {k: core[k] for k in ("type", "enum", "items") if k in core}
        properties[name] = clean | {"description": spec.get("description", "")}
    return {"type": "object", "properties": properties, "required": raw.get("required", [])}


def specs(without: tuple[str, ...] = ()) -> list[dict]:
    return [{"type": "function", "function": {"name": name, "description": tool.about, "parameters": _schema(tool.args)}}
            for name, tool in TOOLS.items() if name not in without]  # fmt: skip


def run(desk: Desk, name: str, arguments: dict) -> Result:
    """Run one call. Mistakes come back as text the model can act on."""
    tool = TOOLS.get(name)
    if tool is None:
        return Result(f"There is no tool called {name}.", failed=True)
    try:
        return tool.run(desk, tool.args(**arguments))
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors())
        return Result(f"The arguments were not usable: {problems}.", failed=True)
    except ToolError as error:
        return Result(str(error), failed=True)
