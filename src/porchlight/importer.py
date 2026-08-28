"""Turn a listings file into homes the agent can use.

Reads CSV, or JSON as a list or an OData reply with a "value" list, with field names from the RESO Data Dictionary, which
most U.S. listing services publish: https://dd.reso.org. Rows that can't be used are reported with the reason.

Only import listings you are licensed to use.
"""

import csv
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import Home, load_json
from .geo import Spot, crow_miles
from .screen import clean

FARTHEST = 8  # miles from the closest covered area

_SALE = {"residential"}
_RENT = {"residential lease"}
_KINDS = [
    ("townhouse", ("townhouse", "townhome", "row house")),
    ("condo", ("condominium", "condo", "stock cooperative")),
    ("apartment", ("apartment",)),
    ("house", ("single family", "house", "cabin", "duplex", "manufactured", "farm")),
]
_PER_YEAR = {
    "monthly": 12,
    "quarterly": 4,
    "annually": 1,
    "semi-annually": 2,
    "semi-monthly": 24,
    "weekly": 52,
    "bi-monthly": 6,
}


class Unusable(Exception):
    """Why a row was left out."""


@dataclass
class Report:
    homes: list[Home] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # listing key, reason
    screened: list[tuple[str, list[str]]] = field(default_factory=list)  # listing key, sentences removed


def _number(row: dict, name: str, required: bool = False) -> float | None:
    value = row.get(name)
    text = re.sub(r"[$,\s]", "", str(value)) if value not in (None, "") else ""
    try:
        number = float(text) if text else None
    except ValueError:
        raise Unusable(f"{name} is not a number: {value!r}") from None
    if required and not number:
        raise Unusable(f"{name} is missing")
    return number


def _text(row: dict, name: str) -> str:
    value = row.get(name)
    if isinstance(value, list):
        value = ", ".join(map(str, value))
    return str(value or "").strip()


def _yes(row: dict, name: str) -> bool:
    return _text(row, name).lower() in ("true", "yes", "y", "1")


def _has(name: str, *words: str) -> Callable[[dict], bool]:
    return lambda row: any(word in _text(row, name).lower() for word in words)


_FEATURES: list[tuple[str, Callable[[dict], bool]]] = [
    ("garage", lambda r: _yes(r, "GarageYN") or bool(_number(r, "GarageSpaces"))),
    ("yard", lambda r: _has("LotFeatures", "yard")(r) or _text(r, "Fencing").lower() not in ("", "none")),
    ("pool", lambda r: _yes(r, "PoolPrivateYN")),
    ("home office", lambda r: _has("RoomType", "office")(r) or _has("InteriorFeatures", "office")(r)),
    ("step-free entry", _has("AccessibilityFeatures", "accessible entrance", "no stairs", "ramp", "level entry")),
    ("EV charger", lambda r: _has("ParkingFeatures", "electric vehicle")(r) or _has("Electric", "ev charg")(r)),
    ("solar panels", lambda r: _has("GreenEnergyGeneration", "solar")(r) or _has("Electric", "photovoltaic")(r)),
    ("in-unit laundry", _has("LaundryFeatures", "in unit", "inside", "laundry room", "in hall", "in kitchen")),
    ("fireplace", lambda r: _yes(r, "FireplaceYN")),
    ("balcony", _has("PatioAndPorchFeatures", "balcony", "deck", "patio", "terrace")),
    ("high ceilings", _has("InteriorFeatures", "high ceilings", "vaulted", "cathedral")),
    ("pets allowed", lambda r: _text(r, "PetsAllowed").lower() not in ("", "no")),
]


def _kind(row: dict) -> str:
    words = f"{_text(row, 'PropertySubType')} {_text(row, 'StructureType')}".lower()
    for kind, names in _KINDS:
        if any(name in words for name in names):
            return kind
    raise Unusable(f"PropertySubType is not a home we handle: {_text(row, 'PropertySubType') or 'empty'}")


def _id(key: str, taken: set[int]) -> str:
    """A short id that stays the same each time the same listing is imported."""
    number = 100_000 + int(hashlib.sha256(key.encode()).hexdigest(), 16) % 900_000
    while number in taken:
        number += 1
    taken.add(number)
    return f"PL-{number}"


def to_home(row: dict, taken: set[int]) -> tuple[Home, list[str]]:
    key = _text(row, "ListingKey") or _text(row, "ListingId")
    if not key:
        raise Unusable("ListingKey is missing")
    status = _text(row, "StandardStatus").lower()
    if status and status not in ("active", "coming soon"):
        raise Unusable(f"status is {status}")
    offered = _text(row, "PropertyType").lower()
    if offered not in _SALE | _RENT:
        raise Unusable(f"PropertyType is not handled: {offered or 'empty'}")
    lat, lon = _number(row, "Latitude", True), _number(row, "Longitude", True)
    areas = load_json("areas.json")["areas"]
    spot = Spot("", lat, lon)
    area = min(areas, key=lambda a: crow_miles(spot, Spot("", a["lat"], a["lon"])))
    if crow_miles(spot, Spot("", area["lat"], area["lon"])) > FARTHEST:
        raise Unusable("outside the area covered by the map data")
    address, _ = clean(_text(row, "UnparsedAddress"))
    if not address:
        raise Unusable("UnparsedAddress is missing")
    baths = _number(row, "BathroomsTotalDecimal")
    if baths is None and _number(row, "BathroomsFull") is not None:
        baths = _number(row, "BathroomsFull") + 0.5 * (_number(row, "BathroomsHalf") or 0)
    if baths is None:
        baths = _number(row, "BathroomsTotalInteger", True)
    fee = _number(row, "AssociationFee") or 0
    often = _text(row, "AssociationFeeFrequency").lower() or "monthly"
    if fee and often not in _PER_YEAR:
        raise Unusable(f"AssociationFeeFrequency is not handled: {often}")
    remarks, dropped = clean(_text(row, "PublicRemarks"))
    previous = _number(row, "PreviousListPrice")
    price = round(_number(row, "ListPrice", True))
    home = Home(
        id=_id(key, taken),
        deal="rent" if offered in _RENT else "sale",
        kind=_kind(row),
        address=address,
        area=area["name"],
        city=clean(_text(row, "City"))[0] or area["city"],
        zip=_text(row, "PostalCode")[:5] or area["zip"],
        lat=lat,
        lon=lon,
        price=price,
        previous_price=round(previous) if previous and previous > price else None,
        beds=int(_number(row, "BedroomsTotal") or 0),
        baths=baths,
        sqft=round(_number(row, "LivingArea", True)),
        year_built=int(_number(row, "YearBuilt", True)),
        hoa=round(fee * _PER_YEAR.get(often, 12) / 12),
        features=tuple(name for name, test in _FEATURES if test(row)),
        days_listed=int(_number(row, "DaysOnMarket") or 0),
        description=remarks,
    )
    return home, dropped


def read_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as file:
            return list(csv.DictReader(file))
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["value"] if isinstance(data, dict) else data


def import_listings(path: Path) -> Report:
    report, taken = Report(), set()
    seen: set[str] = set()
    for number, row in enumerate(read_rows(path), 1):
        key = _text(row, "ListingKey") or _text(row, "ListingId") or f"row {number}"
        try:
            if key in seen:
                raise Unusable("the same listing appears twice")
            home, dropped = to_home(row, taken)
        except Unusable as problem:
            report.skipped.append((key, str(problem)))
            continue
        seen.add(key)
        report.homes.append(home)
        if dropped:
            report.screened.append((key, dropped))
    return report
