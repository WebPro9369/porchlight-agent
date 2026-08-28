"""Rebuild the bundled snapshots of public data in src/porchlight/data.

Sources, all free and keyless:
  FRED               Freddie Mac average mortgage rates, FHFA house price index for metro Austin
  Census Reporter    American Community Survey housing figures by ZIP code
  OpenStreetMap      nearby places (Overpass) and landmark coordinates (Nominatim)

Run:  python scripts/refresh_public_data.py
"""

import csv
import io
import json
import subprocess
import time
import urllib.parse
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "src" / "porchlight" / "data"
BBOX = (30.10, -97.98, 30.58, -97.54)

# name, ZIP, city, lat, lon
AREAS = [
    ("Downtown", "78701", "Austin", 30.2700, -97.7420),
    ("East Austin", "78702", "Austin", 30.2633, -97.7170),
    ("South Lamar", "78704", "Austin", 30.2450, -97.7650),
    ("Mueller", "78723", "Austin", 30.2985, -97.7050),
    ("Hyde Park", "78751", "Austin", 30.3060, -97.7250),
    ("Rosedale", "78756", "Austin", 30.3190, -97.7420),
    ("Crestview", "78757", "Austin", 30.3480, -97.7330),
    ("North Burnet", "78758", "Austin", 30.3930, -97.7130),
    ("Riverside", "78741", "Austin", 30.2330, -97.7200),
    ("Westgate", "78745", "Austin", 30.2080, -97.7950),
    ("Slaughter Creek", "78748", "Austin", 30.1700, -97.8230),
    ("Oak Hill", "78749", "Austin", 30.2170, -97.8580),
    ("Wells Branch", "78728", "Austin", 30.4430, -97.6830),
    ("Pflugerville", "78660", "Pflugerville", 30.4400, -97.6150),
    ("Round Rock", "78664", "Round Rock", 30.5050, -97.6600),
    ("Cedar Park", "78613", "Cedar Park", 30.5030, -97.8250),
]

# Only housing figures. Nothing about who lives in an area, on purpose: see docs/safety.md.
ACS = {
    "B25077001": "median_home_value",
    "B25064001": "median_rent",
    "B25035001": "median_year_built",
}

KINDS = {
    "grocery": '["shop"~"^(supermarket|greengrocer)$"]',
    "cafe": '["amenity"="cafe"]',
    "restaurant": '["amenity"="restaurant"]',
    "park": '["leisure"="park"]',
    "playground": '["leisure"="playground"]',
    "gym": '["leisure"="fitness_centre"]',
    "library": '["amenity"="library"]',
    "pharmacy": '["amenity"="pharmacy"]',
    "school": '["amenity"="school"]',
    "childcare": '["amenity"~"^(kindergarten|childcare)$"]',
    "hospital": '["amenity"="hospital"]',
    "transit": '["railway"="station"]',
    "dog park": '["leisure"="dog_park"]',
}

LANDMARKS = {
    "Texas Capitol": "Texas State Capitol, Austin",
    "University of Texas at Austin": "University of Texas at Austin",
    "Austin-Bergstrom Airport": "Austin-Bergstrom International Airport",
    "The Domain": "Domain Northside, Austin",
    "Tesla Gigafactory": "Gigafactory Texas",
    "Dell Technologies, Round Rock": "Dell Way, Round Rock, Texas",
    "Zilker Park": "Zilker Metropolitan Park, Austin",
    "Barton Springs Pool": "Barton Springs Pool, Austin",
    "St. Edward's University": "St. Edward's University, Austin",
    "Austin Community College Highland": "ACC Highland Campus, Austin",
    "Dell Seton Medical Center": "Dell Seton Medical Center at the University of Texas",
    "St. David's Medical Center": "St. David's Medical Center, Austin",
    "Samsung Austin Semiconductor": "Samsung Austin Semiconductor",
    "Austin Central Library": "Austin Central Library",
}


def get(url, data=None):
    """Fetch with curl: FRED never answers Python's own HTTP client."""
    command = [
        "curl",
        "-sSL",
        "--fail",
        "--max-time",
        "120",
        "--retry",
        "4",
        "--retry-delay",
        "15",
        "--retry-all-errors",
        url,
    ]
    if "openstreetmap" in url or "overpass" in url:
        command += ["-A", "housing-demo/0.1"]  # OpenStreetMap asks every client to name itself
    if data:
        command += ["--data", data]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def fred(series, start="2015-01-01"):
    text = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}")
    rows = list(csv.reader(io.StringIO(text)))[1:]
    return [[day, float(value)] for day, value in rows if value not in ("", ".")]


def save(name, value, **options):
    path = DATA / name
    path.write_text(json.dumps(value, ensure_ascii=False, **options) + "\n")
    print(f"{name}: {path.stat().st_size // 1024} KB")


def refresh_rates():
    thirty, fifteen = fred("MORTGAGE30US", "2025-01-01"), fred("MORTGAGE15US", "2025-01-01")
    save(
        "rates.json",
        {
            "source": "Freddie Mac Primary Mortgage Market Survey, via FRED",
            "url": "https://fred.stlouisfed.org/series/MORTGAGE30US",
            "as_of": thirty[-1][0],
            "rates": {"30": thirty[-1][1], "15": fifteen[-1][1]},
            "year_ago": {"30": thirty[-53][1], "15": fifteen[-53][1]},
        },
        indent=1,
    )


def refresh_areas():
    zips = ",".join(f"86000US{a[1]}" for a in AREAS)
    tables = ",".join(sorted({code[:6] for code in ACS}))
    reply = json.loads(get(f"https://api.censusreporter.org/1.0/data/show/latest?table_ids={tables}&geo_ids={zips}"))
    areas = []
    for name, code, city, lat, lon in AREAS:
        found = reply["data"][f"86000US{code}"]
        figures = {label: found[c[:6]]["estimate"][c] for c, label in ACS.items()}
        areas.append({"name": name, "zip": code, "city": city, "lat": lat, "lon": lon, **figures})
    save(
        "areas.json",
        {
            "source": f"U.S. Census Bureau, {reply['release']['name']}",
            "url": "https://censusreporter.org/tables/B25077/",
            "areas": areas,
            "price_index": {
                "source": "FHFA all-transactions house price index, metro Austin, via FRED",
                "url": "https://fred.stlouisfed.org/series/ATNHPIUS12420Q",
                "points": fred("ATNHPIUS12420Q"),
            },
        },
        indent=1,
    )


def refresh_places():
    box = ",".join(map(str, BBOX))
    places = []
    for kind, tag in KINDS.items():
        query = f'[out:json][timeout:90];nwr["name"]{tag}({box});out center tags;'
        body = urllib.parse.urlencode({"data": query})
        for item in json.loads(get("https://overpass-api.de/api/interpreter", body))["elements"]:
            spot = item.get("center", item)
            places.append([kind, item["tags"]["name"], round(spot["lat"], 5), round(spot["lon"], 5)])
        print(f"  {kind}: {sum(p[0] == kind for p in places)}")
        time.sleep(8)
    landmarks = []
    for name, query in LANDMARKS.items():
        params = urllib.parse.urlencode(
            {
                "q": query,
                "format": "jsonv2",
                "limit": 1,
                "bounded": 1,
                "viewbox": f"{BBOX[1]},{BBOX[2]},{BBOX[3]},{BBOX[0]}",
            }
        )
        hits = json.loads(get(f"https://nominatim.openstreetmap.org/search?{params}"))
        if hits:
            landmarks.append([name, round(float(hits[0]["lat"]), 5), round(float(hits[0]["lon"]), 5)])
        else:
            print(f"  not found: {name}")
        time.sleep(1.2)
    save(
        "places.json",
        {
            "source": "OpenStreetMap contributors (ODbL)",
            "url": "https://www.openstreetmap.org/copyright",
            "landmarks": landmarks,
            "places": sorted(places),
        },
        separators=(",", ":"),
    )


if __name__ == "__main__":
    refresh_rates()
    refresh_areas()
    refresh_places()
