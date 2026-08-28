"""Distances, drive times and places.

By default everything here works offline. Drive times are then estimates, and say so. With live maps
switched on, addresses go to Nominatim and routes to OSRM, which sends them the user's places.
"""

import logging
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import httpx

from .catalog import load_json

log = logging.getLogger(__name__)

# Fitted to 240 real routes between the bundled areas: median error 1.6 minutes with no traffic.
ROAD_FACTOR = 1.25
BASE_MINUTES, MINUTES_PER_MILE = 4.2, 1.245
RUSH_HOUR = 1.35  # Assumption: how much longer a weekday commute takes than the same empty road.

NEARBY_KINDS = tuple(sorted({row[0] for row in load_json("places.json")["places"]}))
MAP_SOURCE = {"label": "OpenStreetMap contributors", "url": "https://www.openstreetmap.org/copyright"}


@dataclass(frozen=True)
class Spot:
    name: str
    lat: float
    lon: float


@dataclass(frozen=True)
class Trip:
    miles: float
    minutes: int  # one way, in weekday traffic
    path: tuple[tuple[float, float], ...] = ()
    estimated: bool = True


def crow_miles(a: Spot, b: Spot) -> float:
    lat_a, lon_a, lat_b, lon_b = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = math.sin((lat_b - lat_a) / 2) ** 2 + math.cos(lat_a) * math.cos(lat_b) * math.sin((lon_b - lon_a) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def estimate(a: Spot, b: Spot) -> Trip:
    miles = crow_miles(a, b) * ROAD_FACTOR
    if miles < 0.3:
        return Trip(round(miles, 1), 2)
    return Trip(round(miles, 1), round((BASE_MINUTES + MINUTES_PER_MILE * miles) * RUSH_HOUR))


# Words people and models add to a name: "Austin-Bergstrom International Airport", "Texas State Capitol building".
_EXTRA = {
    "international",
    "state",
    "building",
    "campus",
    "office",
    "offices",
    "austin",
    "tx",
    "texas",
    "downtown",
    "main",
}


def _tokens(text: str) -> set[str]:
    text = re.sub(r"[^a-z0-9 ]", "", text.lower().replace("-", " "))
    return set(text.split()) - {"the", "a", "my", "austin", "tx", "texas", "of", "at", "in", "near"}


ALIASES = {"ut": "University of Texas at Austin", "ut austin": "University of Texas at Austin",
           "airport": "Austin-Bergstrom Airport", "the capitol": "Texas Capitol",
           "giga texas": "Tesla Gigafactory", "acc highland": "Austin Community College Highland"}  # fmt: skip


class Maps:
    """Finds places and measures trips. `fetch` is a seam for tests."""

    def __init__(self, live: bool = False, fetch: Callable[[str, dict], object] | None = None):
        self.live = live
        self._fetch = fetch or self._get
        self._last_lookup = 0.0
        data = load_json("places.json")
        self.places = [(kind, Spot(name, lat, lon)) for kind, name, lat, lon in data["places"]]
        self.areas = [Spot(a["name"], a["lat"], a["lon"]) for a in load_json("areas.json")["areas"]]
        self.known = [Spot(*row) for row in data["landmarks"]] + self.areas
        self.route = lru_cache(maxsize=4096)(self._route)
        self.locate = lru_cache(maxsize=512)(self._locate)

    @staticmethod
    def _get(url: str, params: dict) -> object:
        reply = httpx.get(url, params=params, headers={"User-Agent": "housing-demo/0.1"}, timeout=8)
        reply.raise_for_status()
        return reply.json()

    def _locate(self, text: str) -> Spot | None:
        """Where a place is: a known landmark or area, a named place on the map, or a live lookup."""
        text = ALIASES.get(text.lower().strip(), text)
        wanted = _tokens(text)
        if not wanted:
            return None
        for spot in self.known:
            if _tokens(spot.name) == wanted:
                return spot
        partial = [s for s in self.known if wanted <= _tokens(s.name)]
        if len(partial) == 1:
            return partial[0]
        fuller = [s for s in self.known if (has := _tokens(s.name)) < wanted and wanted - has <= _EXTRA]
        if len(fuller) == 1:
            return fuller[0]
        named = [s for _, s in self.places if _tokens(s.name) == wanted]
        if len(named) == 1:
            return named[0]
        return self._look_up(text) if self.live else None

    def _look_up(self, text: str) -> Spot | None:
        wait = 1.1 - (time.monotonic() - self._last_lookup)  # Nominatim allows one request a second.
        if wait > 0:
            time.sleep(wait)
        self._last_lookup = time.monotonic()
        params = {"q": text, "format": "jsonv2", "limit": 1, "bounded": 1, "viewbox": "-98.1,30.7,-97.4,30.0"}
        try:
            hits = self._fetch("https://nominatim.openstreetmap.org/search", params)
        except httpx.HTTPError as error:
            log.warning("place lookup failed: %s", error)
            return None
        return Spot(text, float(hits[0]["lat"]), float(hits[0]["lon"])) if hits else None

    def _route(self, a: Spot, b: Spot) -> Trip:
        if self.live:
            url = f"https://router.project-osrm.org/route/v1/driving/{a.lon},{a.lat};{b.lon},{b.lat}"
            try:
                found = self._fetch(url, {"overview": "simplified", "geometries": "geojson"})["routes"][0]
                path = tuple((lat, lon) for lon, lat in found["geometry"]["coordinates"])
                minutes = round(found["duration"] / 60 * RUSH_HOUR)
                return Trip(round(found["distance"] / 1609.34, 1), minutes, path, estimated=False)
            except (httpx.HTTPError, KeyError, IndexError) as error:
                log.warning("route lookup failed, using an estimate: %s", error)
        return estimate(a, b)

    def nearby(self, spot: Spot, kind: str, limit: int = 5) -> list[tuple[Spot, float]]:
        """The closest places of a kind, with miles in a straight line."""
        found: dict[str, tuple[Spot, float]] = {}
        for place_kind, place in self.places:
            if place_kind == kind:
                miles = crow_miles(spot, place)
                if place.name not in found or miles < found[place.name][1]:
                    found[place.name] = (place, miles)
        return [(p, round(m, 1)) for p, m in sorted(found.values(), key=lambda x: x[1])[:limit]]
