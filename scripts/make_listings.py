"""Write the made-up listings in src/porchlight/data/listings.json.

Every home here is invented. Prices are scaled from real Census medians for the ZIP code, so the
numbers behave like Austin, but the street names do not exist. The seed is fixed, so a rerun
gives the same file.

Run:  python scripts/make_listings.py
"""

import json
import math
import random
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "src" / "porchlight" / "data"
SALE, RENT = 150, 90

STREETS = [
    "Lanternfly",
    "Copper Kettle",
    "Marrowbone",
    "Quiet Heron",
    "Saltgrass",
    "Tin Whistle",
    "Foxglove",
    "Old Ferry",
    "Juniper Bell",
    "Sparrowhawk",
    "Millwheel",
    "Paper Moon",
    "Cinder Creek",
    "Honeylocust",
    "Blue Kettle",
    "Wandering Oak",
    "Candlewick",
    "Thistledown",
    "Pecan Hollow Bend",
    "Moonflower",
    "Rustling Reed",
    "Gingham",
    "Ember Hill",
    "Slow Turtle",
    "Marigold Run",
    "Weathervane",
]
SUFFIXES = ["Ln", "St", "Dr", "Ct", "Ave", "Way"]
CENTRAL = {"Downtown", "East Austin", "South Lamar", "Hyde Park", "Rosedale", "North Burnet", "Riverside"}

COMMON = {
    "garage": 0.55,
    "yard": 0.6,
    "pool": 0.15,
    "home office": 0.35,
    "step-free entry": 0.25,
    "EV charger": 0.18,
    "solar panels": 0.14,
    "in-unit laundry": 0.75,
    "updated kitchen": 0.45,
    "fireplace": 0.25,
    "balcony": 0.25,
    "natural light": 0.5,
    "guest suite": 0.15,
    "high ceilings": 0.3,
}
NOT_IN_FLATS = {"yard", "guest suite", "solar panels"}
NOT_IN_HOUSES = {"balcony"}

OPENERS = {
    "house": [
        "Single-story house on a corner lot",
        "Two-story house set back from the street",
        "Compact single-story house",
        "House behind a deep front porch",
    ],
    "townhouse": ["Three-level townhouse", "End-unit townhouse", "Townhouse facing a shared green"],
    "condo": ["Top-floor condo", "Corner condo", "Condo in a small building"],
    "apartment": ["Second-floor apartment", "Corner apartment", "Apartment over a courtyard"],
}
DETAILS = {
    "garage": "an attached garage",
    "yard": "a fenced yard",
    "pool": "a pool",
    "home office": "a separate office",
    "step-free entry": "a step-free entry",
    "EV charger": "an EV charger",
    "solar panels": "rooftop solar",
    "in-unit laundry": "laundry inside",
    "updated kitchen": "a recently updated kitchen",
    "fireplace": "a working fireplace",
    "balcony": "a balcony",
    "natural light": "large windows on two sides",
    "guest suite": "a guest suite with its own bath",
    "high ceilings": "ten-foot ceilings",
    "pets allowed": "pets allowed",
}


def join(parts):
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def make(rng, number, deal, area):
    if deal == "sale":
        flats = 0.4 if area["name"] in CENTRAL else 0.12
        kind = rng.choices(["condo", "townhouse", "house"], [flats, 0.2, 0.8 - flats])[0]
    else:
        kind = rng.choices(["apartment", "townhouse", "house"], [0.6, 0.15, 0.25])[0]
    flat = kind in ("condo", "apartment")
    beds = rng.choices([1, 2, 3], [4, 5, 1])[0] if flat else rng.choices([2, 3, 4, 5], [2, 5, 4, 1])[0]
    baths = max(1, min(4, beds - 1 + rng.choice([0, 0.5, 1]))) if beds > 1 else 1
    sqft = round((420 + 330 * beds if flat else 520 + 440 * beds) * rng.uniform(0.86, 1.2) / 10) * 10
    built = int(min(2026, max(1935, rng.gauss(area["median_year_built"], 13))))
    odds = COMMON | ({"pets allowed": 0.65} if deal == "rent" else {})
    skip = NOT_IN_FLATS if flat else NOT_IN_HOUSES
    features = [name for name, chance in odds.items() if name not in skip and rng.random() < chance]
    lift = 1 + 0.05 * ("pool" in features) + 0.04 * ("updated kitchen" in features) + 0.02 * ("garage" in features)
    size = (sqft / 1750) ** 0.75
    if deal == "sale":
        price = area["median_home_value"] * size * lift * rng.uniform(0.82, 1.15) * (0.82 if flat else 1)
        price = round(price / 5000) * 5000 - rng.choice([0, 100, 1000])
        hoa = (
            rng.randrange(220, 620, 10)
            if flat
            else rng.randrange(120, 300, 10)
            if kind == "townhouse"
            else rng.choice([0, 0, 0, 45, 60, 85])
        )
    else:
        price = round(area["median_rent"] * (sqft / 950) ** 0.6 * lift * rng.uniform(0.88, 1.2) / 5) * 5
        hoa = 0
    angle, reach = rng.uniform(0, 2 * math.pi), 0.011 * math.sqrt(rng.random())
    cut = rng.random() < 0.2
    listed = rng.randrange(1, 95)
    shown = rng.sample(features, min(3, len(features)))
    text = rng.choice(OPENERS[kind])
    text += f" with {join([DETAILS[f] for f in shown])}." if shown else "."
    text += f" Built in {built}, in {area['name']}."
    unit = f" #{rng.randrange(101, 420)}" if flat else ""
    return {
        "id": f"PL-{number}",
        "deal": deal,
        "kind": kind,
        "address": f"{rng.randrange(101, 9900)} {rng.choice(STREETS)} {rng.choice(SUFFIXES)}{unit}",
        "area": area["name"],
        "city": area["city"],
        "zip": area["zip"],
        "lat": round(area["lat"] + reach * math.sin(angle), 5),
        "lon": round(area["lon"] + reach * math.cos(angle) * 1.15, 5),
        "price": price,
        "previous_price": round(price * rng.uniform(1.02, 1.08) / 5) * 5 if cut else None,
        "beds": beds,
        "baths": baths,
        "sqft": sqft,
        "year_built": built,
        "hoa": hoa,
        "features": features,
        "days_listed": listed,
        "description": text,
    }


def main():
    areas = json.loads((DATA / "areas.json").read_text())["areas"]
    rng = random.Random(20261227)
    homes = [make(rng, 101 + i, "sale" if i < SALE else "rent", areas[i % len(areas)]) for i in range(SALE + RENT)]
    assert len({h["address"] for h in homes}) == len(homes)
    lines = ",\n".join(json.dumps(h) for h in homes)
    (DATA / "listings.json").write_text(f"[\n{lines}\n]\n")
    print(f"{len(homes)} homes")


if __name__ == "__main__":
    main()
