import pytest

from porchlight.catalog import Catalog
from porchlight.geo import Maps
from porchlight.model import Call, Reply
from porchlight.store import PlaceEntry, Profile
from porchlight.tools import Desk

CAPITOL = PlaceEntry(name="Work", where="Texas Capitol", lat=30.27469, lon=-97.74052, trips=5)


class ScriptedModel:
    """Plays back replies and keeps what it was sent."""

    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen, self.offered = [], []

    def reply(self, messages, tools, may_call=True):
        self.seen.append([dict(m) for m in messages])
        self.offered.append(tools)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Reply(reply) if isinstance(reply, str) else reply


def call(name, /, **arguments):
    return Reply("", [Call(name, arguments)])


@pytest.fixture(scope="session")
def catalog():
    return Catalog.load()


@pytest.fixture(scope="session")
def maps():
    return Maps()


@pytest.fixture
def desk(catalog, maps):
    return Desk(catalog, maps, Profile(), [])


@pytest.fixture
def commuter(catalog, maps):
    return Desk(catalog, maps, Profile(places=[CAPITOL]), [])
