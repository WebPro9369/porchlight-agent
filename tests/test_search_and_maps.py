import httpx
import pytest

from porchlight.catalog import Filters
from porchlight.geo import Maps, Spot


def test_every_filter_holds(catalog):
    filters = Filters(deal="sale", price_max=600_000, beds_min=3, kinds=("house",), features=("garage",))
    hits = catalog.search(filters)
    assert hits
    assert all(h.price <= 600_000 and h.beds >= 3 and h.kind == "house" and "garage" in h.features for h in hits)


def test_near_misses_offer_changes_that_work(catalog):
    filters = Filters(price_max=300_000, beds_min=5, features=("pool", "EV charger"))
    assert catalog.search(filters) == []
    assert all(count > 0 for _, count in catalog.nearest_misses(filters))


def test_find_by_id_and_address(catalog):
    home = catalog.homes[0]
    assert catalog.find(home.id.lower()) == home
    assert catalog.find(f"tell me about {home.id}") == home
    assert catalog.find(home.address) == home
    assert catalog.find("nowhere at all") is None


def test_similar_homes_share_the_deal(catalog):
    for home in catalog.homes[::40]:
        similar = catalog.similar(home)
        assert len(similar) == 4 and home not in similar
        assert {h.deal for h in similar} == {home.deal}


def test_places_by_name(maps):
    assert maps.locate("the Capitol").name == "Texas Capitol"
    assert maps.locate("UT").name == "University of Texas at Austin"
    assert maps.locate("Mueller").name == "Mueller"
    assert maps.locate("Eiffel Tower") is None


def test_longer_trips_take_longer(maps):
    home = maps.locate("Hyde Park")
    near, far = maps.route(home, maps.locate("UT")), maps.route(home, maps.locate("Round Rock"))
    assert near.minutes < far.minutes and near.estimated


def test_nearby_is_sorted(maps):
    found = maps.nearby(maps.locate("Mueller"), "grocery")
    miles = [m for _, m in found]
    assert len(found) == 5 and miles == sorted(miles)


def test_live_route_and_its_fallback():
    a, b = Spot("a", 30.27, -97.74), Spot("b", 30.40, -97.72)
    good = {"routes": [{"distance": 16093.4, "duration": 1200, "geometry": {"coordinates": [[-97.74, 30.27]]}}]}
    trip = Maps(live=True, fetch=lambda url, params: good).route(a, b)
    assert (trip.miles, trip.minutes, trip.path, trip.estimated) == (10.0, 27, ((30.27, -97.74),), False)

    def down(url, params):
        raise httpx.ConnectError("down")

    assert Maps(live=True, fetch=down).route(a, b).estimated


def test_offline_maps_never_fetch():
    def refuse(url, params):
        pytest.fail("fetched while offline")

    maps = Maps(live=False, fetch=refuse)
    maps.locate("12 Unknown Road")
    maps.route(Spot("a", 30.2, -97.7), Spot("b", 30.4, -97.7))


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Austin-Bergstrom International Airport", "Austin-Bergstrom Airport"),
        ("Texas State Capitol", "Texas Capitol"),
        ("International Space Station", None),
    ],
)
def test_fuller_names(text, name):
    spot = Maps().locate(text)
    assert (spot and spot.name) == name
