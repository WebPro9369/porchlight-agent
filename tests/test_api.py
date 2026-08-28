import json

import pytest
from fastapi.testclient import TestClient

from conftest import ScriptedModel, call
from porchlight.api import create_app
from porchlight.config import Settings
from porchlight.model import ModelUnavailable
from porchlight.store import Store


@pytest.fixture
def model():
    return ScriptedModel()


@pytest.fixture
def client(model, tmp_path):
    return TestClient(create_app(Settings(), model, Store(tmp_path / "test.db")))


def sign_in(client):
    return {"Authorization": f"Bearer {client.post('/v1/visitors').json()['key']}"}


@pytest.fixture
def me(client):
    return sign_in(client)


def send(client, who, chat, text, page=None):
    reply = client.post(f"/v1/chats/{chat}/messages", json={"text": text, "page": page or {}}, headers=who)
    assert reply.status_code == 200, reply.text
    chunks = [c.split("\n") for c in reply.text.strip().split("\n\n")]
    return [(c[0].removeprefix("event: "), json.loads(c[1].removeprefix("data: "))) for c in chunks]


def test_a_conversation_is_kept(client, me, model):
    model.replies = [call("find_homes", beds_min=3), "Here are some.", "Sure."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    events = send(client, me, chat, "3 bed homes")
    assert events[-1][0] == "answer" and events[-1][1]["blocks"][0]["type"] == "homes"
    send(client, me, chat, "thanks")
    assert "3 bed homes" in model.seen[-1][1]["content"]
    stored = client.get(f"/v1/chats/{chat}", headers=me).json()
    assert stored["title"] == "3 bed homes"
    assert [m["role"] for m in stored["messages"]] == ["user", "assistant"] * 2
    assert "tools" not in stored["messages"][1]


def test_visitors_cannot_see_each_other(client, me, model):
    model.replies = ["Hello."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    send(client, me, chat, "hi")
    client.put("/v1/saved/PL-101", headers=me)
    other = sign_in(client)
    assert client.get(f"/v1/chats/{chat}", headers=other).status_code == 404
    assert client.delete(f"/v1/chats/{chat}", headers=other).status_code == 404
    assert client.post(f"/v1/chats/{chat}/messages", json={"text": "x"}, headers=other).status_code == 404
    assert client.get("/v1/chats", headers=other).json() == {"chats": []}
    assert client.get("/v1/saved", headers=other).json() == {"homes": []}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}])
def test_a_key_is_needed(client, headers):
    assert client.get("/v1/chats", headers=headers).status_code == 401


def test_open_listing_is_understood(client, me, model):
    model.replies = [call("monthly_cost"), "The full cost is in the card."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    events = send(client, me, chat, "what does this cost", {"kind": "home", "home": "PL-110"})
    assert events[-1][1]["blocks"][0]["home"] == "PL-110"


def test_chat_changes_reach_profile_and_saved(client, me, model):
    model.replies = [call("add_place", name="Work", where="UT", trips=3), call("save_home", home="PL-105"), "Done."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    send(client, me, chat, "I work at UT three days a week, and save PL-105")
    assert client.get("/v1/profile", headers=me).json()["places"][0]["trips"] == 3
    assert [h["id"] for h in client.get("/v1/saved", headers=me).json()["homes"]] == ["PL-105"]


def test_model_failure_is_an_event_and_the_chat_recovers(client, me, model):
    model.replies = [ModelUnavailable("down"), "Hello."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    assert send(client, me, chat, "hi")[-1][0] == "error"
    assert send(client, me, chat, "hi again")[-1][0] == "answer"


def test_rank_without_the_model(client, me):
    place = {"name": "Work", "where": "UT", "lat": 30.285, "lon": -97.734, "trips": 5}
    client.put("/v1/profile", json={"places": [place]}, headers=me)
    homes = [h["id"] for h in client.get("/v1/homes?limit=10").json()["homes"]]
    block = client.post("/v1/rank", json={"homes": homes, "hour_value": 100}, headers=me).json()
    assert block["type"] == "ranking" and block["settings"]["hour_value"] == 100 and block["moved"]
    assert client.get("/v1/profile", headers=me).json()["hour_value"] is None


def test_home_details(client, me):
    body = client.get("/v1/homes/PL-101", headers=me).json()
    assert body["monthly"] == sum(body["parts"].values()) and len(body["similar"]) == 4
    assert client.get("/v1/homes/PL-999", headers=me).status_code == 404


def test_bad_input_is_refused(client, me):
    chat = client.post("/v1/chats", headers=me).json()["id"]
    url = f"/v1/chats/{chat}/messages"
    assert client.post(url, json={"text": "   "}, headers=me).status_code == 422
    assert client.post(url, json={"text": "x" * 2001}, headers=me).status_code == 422
    page = {"kind": "search", "filters": {"nonsense": 1}}
    assert client.post(url, json={"text": "x", "page": page}, headers=me).status_code == 422
    assert client.put("/v1/profile", json={"wishes": ["moat"]}, headers=me).status_code == 422


def test_forget_me_removes_everything(client, me):
    client.post("/v1/chats", headers=me)
    assert client.delete("/v1/visitors/me", headers=me).status_code == 204
    assert client.get("/v1/chats", headers=me).status_code == 401


def test_choices_teach_and_can_be_forgotten(client, me):
    place = {"name": "Work", "where": "UT", "lat": 30.285, "lon": -97.734, "trips": 5}
    client.put("/v1/profile", json={"places": [place]}, headers=me)
    for _ in range(8):
        a, b = client.get("/v1/learning/question", headers=me).json()["homes"]
        near, far = sorted((a, b), key=lambda s: s["hours"])
        body = {"chosen": near["home"]["id"], "over": far["home"]["id"]}
        learned = client.post("/v1/choices", json=body, headers=me).json()
    assert learned["choices"] == 8 and any("hour" in s for s in learned["says"])
    homes = [h["id"] for h in client.get("/v1/homes?limit=5").json()["homes"]]
    settings = client.post("/v1/rank", json={"homes": homes}, headers=me).json()["settings"]
    assert settings["hour_from"] == "choices" and settings["hour_value"] > 20
    client.delete("/v1/choices", headers=me)
    assert client.get("/v1/learning", headers=me).json()["choices"] == 0


def test_a_choice_needs_two_comparable_homes(client, me):
    assert client.post("/v1/choices", json={"chosen": "PL-101", "over": "PL-101"}, headers=me).status_code == 422


def test_trace_is_private_to_its_visitor(client, me, model):
    model.replies = [call("mortgage_rates"), "The 30-year average is 7.21%."]
    chat = client.post("/v1/chats", headers=me).json()["id"]
    answer = send(client, me, chat, "rates?")[-1][1]
    url = f"/v1/chats/{chat}/messages/{answer['id']}/trace"
    trace = client.get(url, headers=me).json()
    assert trace["tool_calls"] == 1 and trace["spans"]
    assert client.get(url, headers=sign_in(client)).status_code == 404
