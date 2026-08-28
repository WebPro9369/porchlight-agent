"""The homes on offer, and how to search them.

`Catalog` is the only thing that knows where listings come from. To use a licensed feed later,
build a `Catalog` from its homes; nothing else has to change.
"""

import json
import re
from dataclasses import asdict, dataclass, replace
from functools import cache
from pathlib import Path

from .screen import clean

DATA = Path(__file__).parent / "data"

FEATURES = (
    "garage", "yard", "pool", "home office", "step-free entry", "EV charger", "solar panels",
    "in-unit laundry", "updated kitchen", "fireplace", "balcony", "natural light", "guest suite",
    "high ceilings", "pets allowed",
)  # fmt: skip
KINDS = ("house", "townhouse", "condo", "apartment")
SORTS = ("newest", "price_low", "price_high", "largest")


@dataclass(frozen=True)
class Home:
    id: str
    deal: str
    kind: str
    address: str
    area: str
    city: str
    zip: str
    lat: float
    lon: float
    price: int
    previous_price: int | None
    beds: int
    baths: float
    sqft: int
    year_built: int
    hoa: int
    features: tuple[str, ...]
    days_listed: int
    description: str

    @property
    def price_text(self) -> str:
        return f"${self.price:,}" + ("/month" if self.deal == "rent" else "")

    def line(self) -> str:
        """One line for the model to read."""
        parts = [
            f"{self.id}: {self.address}, {self.area}",
            self.price_text,
            f"{self.beds} bed, {self.baths:g} bath {self.kind}, {self.sqft:,} sqft, built {self.year_built}",
        ]
        if self.features:
            parts.append("has " + ", ".join(self.features))
        return "; ".join(parts)

    def stored(self) -> dict:
        return asdict(self) | {"features": list(self.features)}

    def as_dict(self) -> dict:
        return asdict(self) | {"features": list(self.features), "price_text": self.price_text}


@dataclass(frozen=True)
class Filters:
    deal: str = "sale"
    price_min: int | None = None
    price_max: int | None = None
    beds_min: int | None = None
    baths_min: float | None = None
    sqft_min: int | None = None
    year_min: int | None = None
    kinds: tuple[str, ...] = ()
    areas: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    sort: str = "newest"

    def matches(self, home: Home) -> bool:
        return (
            home.deal == self.deal
            and (self.price_min is None or home.price >= self.price_min)
            and (self.price_max is None or home.price <= self.price_max)
            and (self.beds_min is None or home.beds >= self.beds_min)
            and (self.baths_min is None or home.baths >= self.baths_min)
            and (self.sqft_min is None or home.sqft >= self.sqft_min)
            and (self.year_min is None or home.year_built >= self.year_min)
            and (not self.kinds or home.kind in self.kinds)
            and (not self.areas or home.area in self.areas)
            and set(self.features) <= set(home.features)
        )

    def describe(self) -> str:
        parts = ["for rent" if self.deal == "rent" else "for sale"]
        if self.beds_min:
            parts.append(f"{self.beds_min}+ beds")
        if self.baths_min:
            parts.append(f"{self.baths_min:g}+ baths")
        if self.kinds:
            parts.append(" or ".join(self.kinds))
        if self.areas:
            parts.append("in " + " or ".join(self.areas))
        if self.price_min:
            parts.append(f"from ${self.price_min:,}")
        if self.price_max:
            parts.append(f"up to ${self.price_max:,}")
        if self.sqft_min:
            parts.append(f"{self.sqft_min:,}+ sqft")
        if self.year_min:
            parts.append(f"built {self.year_min} or later")
        if self.features:
            parts.append("with " + ", ".join(self.features))
        return ", ".join(parts)

    def as_dict(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items() if v not in (None, ())}


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


class Catalog:
    def __init__(self, homes: list[Home]):
        self.homes = homes
        self._by_id = {home.id.lower(): home for home in homes}
        self.area_names = sorted({home.area for home in homes})
        self._area_words = {_words(name): name for name in self.area_names}
        self._area_words |= {zip_code: name for name, zip_code in {(h.area, h.zip) for h in homes}}

    @classmethod
    def load(cls, path: str | Path = "") -> "Catalog":
        """The made-up homes, or those in a file written by `porchlight import`."""
        rows = json.loads(Path(path or DATA / "listings.json").read_text())
        # Descriptions are cleaned here too, so a file from elsewhere can't skip the importer's screening.
        homes = [
            Home(**{**r, "features": tuple(r["features"]), "description": clean(r["description"])[0]}) for r in rows
        ]
        return cls(homes)

    def area(self, text: str) -> str | None:
        """The area a name or ZIP refers to, or None."""
        return self._area_words.get(_words(text))

    def find(self, text: str) -> Home | None:
        """A home by id, or by enough of its address to be the only match."""
        text = text.strip()
        if match := re.search(r"\bpl[- ]?(\d+)\b", text, re.I):
            return self._by_id.get(f"pl-{match[1]}")
        wanted = _words(text)
        if len(wanted) < 5:
            return None
        hits = [h for h in self.homes if _words(h.address) in wanted or wanted in _words(h.address)]
        return hits[0] if len(hits) == 1 else None

    def search(self, filters: Filters) -> list[Home]:
        hits = [home for home in self.homes if filters.matches(home)]
        order = {
            "newest": lambda h: h.days_listed,
            "price_low": lambda h: h.price,
            "price_high": lambda h: -h.price,
            "largest": lambda h: -h.sqft,
        }
        return sorted(hits, key=lambda h: (order.get(filters.sort, order["newest"])(h), h.id))

    def nearest_misses(self, filters: Filters) -> list[tuple[str, int]]:
        """When nothing matches: which single condition to drop, and how many homes that gives."""
        options = []
        for feature in filters.features:
            rest = tuple(f for f in filters.features if f != feature)
            options.append((f"without needing {feature}", replace(filters, features=rest)))
        if filters.price_max:
            higher = int(filters.price_max * 1.15)
            options.append((f"with a limit of ${higher:,}", replace(filters, price_max=higher)))
        if filters.beds_min and filters.beds_min > 1:
            fewer = filters.beds_min - 1
            options.append((f"with {fewer}+ beds", replace(filters, beds_min=fewer)))
        if filters.areas:
            options.append(("in every area", replace(filters, areas=())))
        if filters.kinds:
            options.append(("for any type of home", replace(filters, kinds=())))
        counted = [(label, len(self.search(option))) for label, option in options]
        return sorted([c for c in counted if c[1]], key=lambda c: -c[1])[:3]

    def similar(self, home: Home, limit: int = 4) -> list[Home]:
        """Homes of the same deal closest in price, size, layout, features and location."""

        def distance(other: Home) -> float:
            shared = set(home.features) & set(other.features)
            either = set(home.features) | set(other.features)
            return (
                3.0 * abs(other.price - home.price) / home.price
                + 1.5 * abs(other.sqft - home.sqft) / home.sqft
                + 0.4 * abs(other.beds - home.beds)
                + 0.5 * (other.kind != home.kind)
                + 0.6 * (1 - len(shared) / len(either) if either else 0)
                + 4.0 * (abs(other.lat - home.lat) + abs(other.lon - home.lon))
            )

        others = [h for h in self.homes if h.deal == home.deal and h.id != home.id]
        return sorted(others, key=distance)[:limit]


@cache
def load_json(name: str) -> dict:
    return json.loads((DATA / name).read_text())
