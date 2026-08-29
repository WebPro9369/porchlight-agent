from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import ScriptedModel
from porchlight.api import create_app
from porchlight.config import Settings
from porchlight.limits import LimitReached, Limits, network
from porchlight.store import Store

NOON = datetime(2026, 8, 30, 12, tzinfo=UTC)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def client_for(store, **settings):
    model = ScriptedModel()
    model.replies = ["Hello."] * 20
    return TestClient(create_app(Settings(address_header="Client-IP", **settings), model, store))


def sign_in(client):
    return {"Authorization": f"Bearer {client.post('/v1/visitors').json()['key']}"}


def say_hi(client, who, address="203.0.113.1"):
    chat = client.post("/v1/chats", headers=who).json()["id"]
    return client.post(f"/v1/chats/{chat}/messages", json={"text": "hi"}, headers=who | {"Client-IP": address})


def test_no_limits_unless_set(store):
    client = client_for(store)
    me = sign_in(client)
    assert {say_hi(client, me).status_code for _ in range(5)} == {200}


def test_a_visitor_runs_out_and_others_do_not(store):
    client = client_for(store, visitor_answers=2)
    me, other = sign_in(client), sign_in(client)
    assert [say_hi(client, me).status_code for _ in range(3)] == [200, 200, 429]
    assert say_hi(client, other).status_code == 200


def test_new_keys_do_not_get_around_the_address_limit(store):
    client = client_for(store, visitor_answers=2, address_answers=3)
    assert [say_hi(client, sign_in(client)).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert say_hi(client, sign_in(client), "203.0.113.2").status_code == 200


def test_the_site_limit_survives_a_restart_and_browsing_goes_on(store):
    client = client_for(store, daily_answers=1)
    me = sign_in(client)
    assert say_hi(client, me).status_code == 200
    again = client_for(store, daily_answers=1)
    refused = say_hi(again, me, "203.0.113.9")
    assert refused.status_code == 429 and "This site" in refused.json()["detail"]
    assert 0 < int(refused.headers["retry-after"]) <= 86_401
    assert again.get("/v1/homes").status_code == 200


def test_a_refused_message_is_not_kept_and_the_chat_is_not_stuck(store):
    client = client_for(store, visitor_answers=1)
    me = sign_in(client)
    chat = client.post("/v1/chats", headers=me).json()["id"]
    codes = [client.post(f"/v1/chats/{chat}/messages", json={"text": "hi"}, headers=me).status_code for _ in range(3)]
    assert codes == [200, 429, 429]
    assert len(client.get(f"/v1/chats/{chat}", headers=me).json()["messages"]) == 2


def test_a_refusal_uses_nothing_up(store):
    limits = Limits(Settings(daily_answers=2, visitor_answers=1), store, lambda: NOON)
    limits.answer(1, "203.0.113.1")
    for _ in range(3):
        with pytest.raises(LimitReached):
            limits.answer(1, "203.0.113.1")
    limits.answer(2, "203.0.113.1")


def test_counts_start_again_each_day_and_old_ones_are_deleted(store):
    now = [NOON]
    limits = Limits(Settings(visitor_answers=1, address_answers=5), store, lambda: now[0])
    limits.answer(1, "203.0.113.1")
    with pytest.raises(LimitReached) as refused:
        limits.answer(1, "203.0.113.1")
    assert refused.value.seconds == 12 * 3600 + 1
    now[0] += timedelta(days=1)
    limits.answer(1, "203.0.113.1")
    rows = store._run("select day, who from answers")
    assert {r["day"] for r in rows} == {"2026-08-31"}
    assert not any("203.0.113.1" in r["who"] for r in rows)


def test_requests_a_minute(store):
    client = client_for(store, address_requests=3)
    here, there = {"Client-IP": "203.0.113.1", "Origin": "http://localhost:5180"}, {"Client-IP": "203.0.113.2"}
    codes = [client.get("/v1/homes", headers=here) for _ in range(4)]
    assert [c.status_code for c in codes] == [200, 200, 200, 429]
    assert codes[-1].headers["access-control-allow-origin"] == "http://localhost:5180", "or a browser hides the reason"
    assert client.get("/v1/homes", headers=there).status_code == 200
    assert client.get("/v1/health", headers=here).status_code == 200


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("", "unknown"),
        ("nonsense", "unknown"),
    ],
)
def test_networks(address, expected):
    assert network(address) == expected


def test_large_requests_are_refused(store):
    client = client_for(store)
    me = sign_in(client)
    assert client.put("/v1/profile", content=b"x" * 70_000, headers=me).status_code == 413
    assert client.put("/v1/profile", content=iter([b"{}"]), headers=me).status_code == 413


def test_old_chats_and_visitors_are_deleted(store):
    def age(table, key, days):
        column = "updated" if table == "chats" else "created"
        then = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        store._run(f"update {table} set {column} = ? where id = ?", then, key)

    gone, active, new = (store.visitor(store.new_visitor()) for _ in range(3))
    old_chat, stale, fresh = store.new_chat(gone, "a"), store.new_chat(active, "b"), store.new_chat(active, "c")
    store.add_message(old_chat, "user", "secret")
    store.set_saved(gone, "PL-101", True)
    for visitor in (gone, active):
        age("visitors", visitor, 9)
    for chat in (old_chat, stale):
        age("chats", chat, 8)

    assert store.forget_before(datetime.now(UTC) - timedelta(days=7)) == 1
    assert [r["id"] for r in store._run("select id from visitors order by id")] == [active, new]
    assert [c["id"] for c in store.chats(active)] == [fresh]
    assert store._run("select * from messages") == [] and store.saved(gone) == []


def test_cleaning_runs_when_the_server_starts(store):
    key = store.new_visitor()
    store._run("update visitors set created = '2020-01-01T00:00:00+00:00'")
    with client_for(store, keep_days=7) as client:
        for _ in range(100):
            if store.visitor(key) is None:
                break
            client.get("/v1/health")
    assert store.visitor(key) is None


def test_clients_are_told_what_to_say_about_the_site(store):
    about = client_for(store).get("/v1/options").json()["about"]
    assert about == {"sample_homes": True, "model_host": None, "keep_days": None}
    about = client_for(store, provider="anthropic", keep_days=7).get("/v1/options").json()["about"]
    assert about == {"sample_homes": True, "model_host": "Anthropic", "keep_days": 7}

    about = (
        client_for(store, provider="openai", model_url="http://127.0.0.1:8000/v1").get("/v1/options").json()["about"]
    )
    assert about["model_host"] is None


def test_a_mistyped_limit_stops_the_server(monkeypatch):
    monkeypatch.setenv("PORCHLIGHT_DAILY_ANSWERS", "150 a day")
    with pytest.raises(ValueError, match="PORCHLIGHT_DAILY_ANSWERS"):
        Settings.from_env()
