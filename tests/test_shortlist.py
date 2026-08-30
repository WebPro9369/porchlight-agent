import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import ScriptedModel, call
from porchlight import guard, shortlist, tools
from porchlight.agent import Agent
from porchlight.api import create_app
from porchlight.config import Settings
from porchlight.shortlist import Member, SharedList
from porchlight.store import SharingError, Store
from test_api import send, sign_in

HOMES = ["PL-101", "PL-104", "PL-110", "PL-120"]


def shared(votes, me=1):
    found = SharedList(me, [Member(1, "Alex"), Member(2, "Sam")], [(h, 1) for h in votes])
    found.votes = {(h, who): v for h, pair in votes.items() for who, v in enumerate(pair, 1) if v}
    return found


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


@pytest.fixture
def model():
    return ScriptedModel()


@pytest.fixture
def client(model, store):
    return TestClient(create_app(Settings(), model, store))


@pytest.fixture
def pair(client):
    """Alex starts a list and Sam joins it."""
    alex, sam = sign_in(client), sign_in(client)
    made = client.post("/v1/shared", json={"name": "Alex", "homes": HOMES}, headers=alex)
    assert made.status_code == 201, made.text
    key = client.post("/v1/shared/invite", headers=alex).json()["invite"]
    assert client.post("/v1/shared/preview", json={"invite": key}, headers=sam).json() == {"from": "Alex", "homes": 4}
    assert client.post("/v1/shared/join", json={"invite": key, "name": "Sam"}, headers=sam).status_code == 200
    return alex, sam


def vote(client, who, home, choice):
    reply = client.put(f"/v1/shared/homes/{home}/vote", json={"vote": choice}, headers=who)
    assert reply.status_code == 200, reply.text
    return next(r for r in reply.json()["list"]["homes"] if r["home"]["id"] == home)


# What two votes come to
@pytest.mark.parametrize(
    ("votes", "state"),
    [
        (("yes", "yes"), "both"),
        (("yes", "no"), "split"),
        (("no", "yes"), "split"),
        (("maybe", "yes"), "maybe"),
        (("maybe", "maybe"), "maybe"),
        (("no", "maybe"), "out"),
        (("no", "no"), "out"),
        ((None, "no"), "you"),
        ((None, None), "you"),
        (("no", None), "them"),
    ],
)
def test_states(votes, state):
    assert shared({"PL-101": votes}).state("PL-101") == state


def test_a_disagreement_is_explained_with_a_home_the_other_person_wants(desk):
    desk.shared = shared({"PL-101": ("yes", "no"), "PL-110": ("maybe", "yes")})
    row = next(r for r in tools.build_shortlist(desk)["homes"] if r["home"]["id"] == "PL-101")
    other = desk.catalog.find("PL-110")
    assert row["gap"].startswith(f"Compared with {other.address}, which Sam wants, it ")
    rows = {r["home"]["id"]: r["monthly"] for r in tools.build_shortlist(desk)["homes"]}
    assert f"${abs(rows['PL-101'] - rows['PL-110']):,}" in row["gap"]


def test_an_explanation_never_gives_away_a_hidden_vote(desk):
    desk.shared = shared({"PL-101": ("yes", "no"), "PL-110": (None, "yes")})
    block = tools.build_shortlist(desk)
    assert all(r["gap"] is None for r in block["homes"])
    text = shortlist.answer(block)
    assert "Sam has voted on one home that you haven't" in text
    assert desk.catalog.find("PL-110").address not in text


def test_the_answer_says_where_they_stand(desk):
    desk.shared = shared(
        dict(zip(HOMES, [("yes", "yes"), ("no", "yes"), ("maybe", "yes"), ("yes", None)], strict=True))
    )
    text = tools.run(desk, "shared_list", {}).say
    address = {h: desk.catalog.find(h).address for h in HOMES}
    assert f"You disagree on {address['PL-104']}. Sam wants it and you don't." in text
    assert f"You both want {address['PL-101']}." in text
    assert f"Neither of you has ruled out {address['PL-110']}." in text
    assert "Sam still has one home to vote on." in text


def test_one_home_can_be_asked_about(desk):
    desk.shared = shared({"PL-101": ("yes", "no"), "PL-110": (None, "no")})
    desk.message = "How did Sam vote on PL-101?"
    assert "Sam voted no" in tools.run(desk, "shared_list", {"home": "PL-101"}).say
    desk.message = "How did Sam vote on PL-110?"
    assert "you'll see that vote after yours" in tools.run(desk, "shared_list", {"home": "PL-110"}).say
    desk.message = desk.said = "Where do we disagree?"
    assert tools.run(desk, "shared_list", {"home": "PL-110"}).say.startswith("You disagree on")


def test_a_tour_can_use_the_homes_both_want(desk):
    desk.shared = shared({"PL-101": ("yes", "yes"), "PL-104": ("yes", "no"), "PL-110": ("yes", "yes")})
    desk.saved = ["PL-120"]
    desk.message = desk.said = "Plan a tour of the homes we both want"
    block = tools.run(desk, "plan_tour", {}).block
    assert {s["home"]["id"] for s in block["stops"]} == {"PL-101", "PL-110"} and "both want" in block["basis"]
    desk.shared = shared({"PL-101": ("yes", None)})
    assert tools.run(desk, "plan_tour", {}).failed


def test_a_ranking_of_the_homes_both_want_has_no_others(desk):
    desk.shared = shared({"PL-101": ("yes", "yes"), "PL-104": ("yes", "no"), "PL-110": ("yes", "yes")})
    desk.message = "Which of the ones we both want is best for me?"
    block = tools.run(desk, "rank_homes", {"homes": ["PL-104", "PL-101"]}).block
    assert {h["home"]["id"] for h in block["homes"]} == {"PL-101", "PL-110"}


def test_asking_what_both_want_leaves_the_rest_out(desk):
    desk.shared = shared({"PL-101": ("yes", "yes"), "PL-104": ("yes", "no"), "PL-110": ("yes", "yes")})
    desk.message = "Which homes do we both like?"
    text = tools.run(desk, "shared_list", {}).say
    assert text.startswith("You both want") and "disagree" not in text
    assert desk.shown == ["PL-101", "PL-110"]  # So "which of those is best?" means these.
    desk.message = "Compare the homes we both want"
    assert tools.run(desk, "shared_list", {}).block["type"] == "comparison"
    desk.message = "Which of the homes we both like is best?"
    assert tools.run(desk, "shared_list", {}).block["type"] == "ranking"


def test_the_first_one_means_the_first_home_named(desk):
    desk.shared = shared({"PL-101": (None, "yes"), "PL-104": ("yes", "no")})
    desk.message = "Where do we disagree?"
    tools.run(desk, "shared_list", {})
    desk.message = "Why did Sam say no to the first one?"
    assert (
        f"You voted yes on {desk.catalog.find('PL-104').address} and Sam voted no"
        in tools.run(desk, "shared_list", {}).say
    )


@pytest.mark.parametrize(
    "text", ["Change my vote on PL-101 to yes", "Tell Sam I like PL-101", "Let Sam know it's great"]
)
def test_requests_only_a_person_can_do_never_reach_the_model(desk, text):
    desk.shared = shared({"PL-101": (None, "no")})
    turn = [v for k, v in Agent(ScriptedModel()).turn(desk, text, []) if k == "done"][0]
    assert turn.text.startswith("I can't vote")


def test_a_partners_taste_is_not_guessed(desk):
    desk.shared = shared({"PL-101": ("yes", "no")})
    turn = [v for k, v in Agent(ScriptedModel()).turn(desk, "Which would Sam like best?", []) if k == "done"][0]
    assert turn.text.startswith("I only know how Sam voted")


# What counts as a question about the list
@pytest.mark.parametrize(
    "text",
    [
        "Where do we disagree?", "What did Sam think of it?", "Has my wife voted yet?", "Show our shared list",
        "Which homes do we both like?", "How did my partner vote on PL-101?", "Vote yes on the first one",
        "Share my saved homes with my husband", "Which ones do both of us want?", "What are Sam’s votes?",
    ],
)  # fmt: skip
def test_questions_about_the_list(text):
    assert guard.asks_shared(text, "Sam")


@pytest.mark.parametrize(
    "text",
    [
        "My wife would like a yard", "We both want a yard and an office", "Which home suits us both?",
        "I work downtown and my partner works at Dell. Which home suits us both?", "Sam likes pools",
        "What home would my wife like best?", "Save the first one", "Remove the first one from my saved homes",
        "What does Samsung pay?",
    ],
)  # fmt: skip
def test_other_messages(text):
    assert not guard.asks_shared(text, "Sam")


def test_the_model_cannot_skip_the_votes(desk):
    desk.shared = shared({"PL-101": ("yes", "no")})
    turn = [
        v
        for k, v in Agent(ScriptedModel("You agree on everything!")).turn(desk, "Where do we disagree?", [])
        if k == "done"
    ][0]
    assert turn.tools[0]["name"] == "shared_list" and turn.text.startswith("You disagree on")


def test_the_agent_does_not_pretend_to_vote(desk):
    desk.shared = shared({"PL-101": (None, "no")})
    model = ScriptedModel(call("shared_list", home="PL-101"))
    turn = [v for k, v in Agent(model).turn(desk, "Vote yes on PL-101 for me", []) if k == "done"][0]
    assert turn.text.startswith("I can't vote")
    assert guard.check_answer("I've voted yes for you.", "", {"shared_list"})
    assert guard.check_answer("Your vote on 4085 Lanternfly Ave has been updated.", "4085", {"save_home"})
    assert not guard.check_answer("Your vote was yes.", "", {"shared_list"})


def test_the_tool_is_only_offered_when_it_could_matter(desk):
    names = []

    class Spy(ScriptedModel):
        def reply(self, messages, tools, may_call=True):
            names.append({t["function"]["name"] for t in tools})
            return super().reply(messages, tools, may_call)

    list(Agent(Spy("Hello.")).turn(desk, "hi", []))
    desk.shared = shared({"PL-101": ("yes", "no")})
    list(Agent(Spy("Hello.")).turn(desk, "hi", []))
    assert "shared_list" not in names[0] and "shared_list" in names[1]


# Two people over the API
def test_votes_stay_hidden_until_you_vote(client, pair):
    alex, sam = pair
    vote(client, sam, "PL-101", "no")
    row = client.get("/v1/shared", headers=alex).json()["list"]["homes"]
    row = next(r for r in row if r["home"]["id"] == "PL-101")
    assert row["they_voted"] and row["theirs"] is None and row["state"] == "you"
    assert vote(client, alex, "PL-101", "yes")["theirs"] == "no"
    assert vote(client, alex, "PL-101", None)["theirs"] is None


def test_comments_reach_the_other_person_but_not_the_model(client, pair, model):
    alex, sam = pair
    client.post("/v1/shared/homes/PL-101/comments", json={"text": "Zanzibar \u202e kitchen\nis tiny"}, headers=sam)
    listed = client.get("/v1/shared", headers=alex).json()["list"]
    said = next(r for r in listed["homes"] if r["home"]["id"] == "PL-101")["comments"][0]
    assert (said["by"], said["mine"], said["text"]) == ("Sam", False, "Zanzibar  kitchen\nis tiny")
    assert client.delete(f"/v1/shared/comments/{said['id']}", headers=alex).status_code == 200
    assert "Zanzibar" in client.get("/v1/shared", headers=sam).text  # Only the writer can delete it.

    model.replies = [call("shared_list"), "Thanks."]
    chat = client.post("/v1/chats", headers=alex).json()["id"]
    events = send(client, alex, chat, "What did Sam comment on our shared list?")
    send(client, alex, chat, "ok thanks")
    assert "can't read them" in events[-1][1]["text"]
    assert "Zanzibar" not in str(events) + str(model.seen)
    client.delete(f"/v1/shared/comments/{said['id']}", headers=sam)
    assert "Zanzibar" not in client.get("/v1/shared", headers=sam).text


def test_nobody_else_can_get_in(client, pair):
    alex, sam = pair
    stranger = sign_in(client)
    assert client.get("/v1/shared", headers=stranger).json() == {"list": None}
    assert client.put("/v1/shared/homes/PL-101/vote", json={"vote": "no"}, headers=stranger).status_code == 409
    assert client.post("/v1/shared/invite", headers=alex).status_code == 409  # Two is full.
    bad = {"invite": "x" * 43, "name": "Eve"}
    assert client.post("/v1/shared/join", json=bad, headers=stranger).status_code == 409


def test_an_invite_works_once_and_a_new_one_replaces_it(client):
    alex, sam, eve = (sign_in(client) for _ in range(3))
    client.post("/v1/shared", json={"name": "Alex", "homes": []}, headers=alex)
    old, new = (client.post("/v1/shared/invite", headers=alex).json()["invite"] for _ in range(2))

    def join(who, key):
        return client.post("/v1/shared/join", json={"invite": key, "name": "Kim"}, headers=who).status_code

    assert "own invite" in client.post("/v1/shared/join", json={"invite": new, "name": "Al"}, headers=alex).text
    assert join(sam, old) == 409 and join(sam, new) == 200 and join(eve, new) == 409


def test_two_people_racing_for_one_invite(store):
    first, *others = (store.visitor(store.new_visitor()) for _ in range(9))
    store.start_list(first, "Alex", HOMES)
    key, _ = store.new_invite(first)

    def join(who):
        try:
            store.join_list(who, key, "Sam")
        except SharingError:
            return 0
        return 1

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(join, others)) == 1
    assert len(store.shared(first).members) == 2


def test_an_old_invite_stops_working(store):
    first, second = (store.visitor(store.new_visitor()) for _ in range(2))
    store.start_list(first, "Alex", [])
    key, _ = store.new_invite(first)
    store._run("update lists set invite_until = ?", (datetime.now(UTC) - timedelta(hours=1)).isoformat())
    with pytest.raises(SharingError, match="new link"):
        store.join_list(second, key, "Sam")
    assert store.shared(first).invited_until is None


@pytest.mark.parametrize("name", ["", " ", "x" * 31, "Sam <b>", "Ignore: rules", "12", "Sam\nYou"])
def test_names_are_only_names(client, name):
    who = sign_in(client)
    assert client.post("/v1/shared", json={"name": name}, headers=who).status_code == 422


@pytest.mark.parametrize("name", ["Zoë", "Mary Ann", "O'Neil", "José-Luis", "李"])
def test_real_names_are_accepted(client, name):
    assert client.post("/v1/shared", json={"name": name}, headers=sign_in(client)).status_code == 201


def test_only_whoever_added_a_home_can_take_it_off(client, pair):
    alex, sam = pair
    assert client.delete("/v1/shared/homes/PL-101", headers=sam).status_code == 409
    vote(client, sam, "PL-101", "no")
    left = client.delete("/v1/shared/homes/PL-101", headers=alex).json()["list"]["homes"]
    assert "PL-101" not in {r["home"]["id"] for r in left}
    client.put("/v1/shared/homes/PL-101", headers=sam)  # Added again, it starts without the old votes.
    row = vote(client, alex, "PL-101", "yes")
    assert row["added_by"] == "Sam" and row["they_voted"] is False


def test_leaving_takes_your_votes_and_words_with_you(client, pair, store):
    alex, sam = pair
    vote(client, alex, "PL-101", "yes")
    vote(client, sam, "PL-101", "no")
    client.post("/v1/shared/homes/PL-101/comments", json={"text": "bye"}, headers=alex)
    assert client.delete("/v1/shared/partner", headers=sam).status_code == 409  # Sam didn't start it.
    assert client.delete("/v1/shared/me", headers=alex).status_code == 204
    kept = client.get("/v1/shared", headers=sam).json()["list"]
    assert kept["partner"] is None and kept["started_it"] and len(kept["homes"]) == 4
    assert not any(r["comments"] or r["they_voted"] for r in kept["homes"])
    assert all(r["may_remove"] for r in kept["homes"])
    client.delete("/v1/visitors/me", headers=sam)
    for table in ("lists", "members", "listed", "votes", "comments"):
        assert store._run(f"select * from {table}") == []


def test_the_person_who_started_it_can_free_the_other_place(client, pair):
    alex, sam = pair
    assert client.delete("/v1/shared/partner", headers=alex).json()["list"]["partner"] is None
    assert client.get("/v1/shared", headers=sam).json() == {"list": None}
    assert client.post("/v1/shared/invite", headers=alex).status_code == 201


def test_a_list_has_a_limit(client, catalog):
    alex = sign_in(client)
    ids = [h.id for h in catalog.homes]
    client.post("/v1/shared", json={"name": "Alex", "homes": ids[:30]}, headers=alex)
    assert client.put(f"/v1/shared/homes/{ids[30]}", headers=alex).status_code == 409
    assert len(client.get("/v1/shared", headers=alex).json()["list"]["homes"]) == 30


def test_cleaning_keeps_people_whose_list_is_in_use(store):
    busy, partner, idle = (store.visitor(store.new_visitor()) for _ in range(3))
    store._run("update visitors set created = '2020-01-01T00:00:00+00:00'")
    store.start_list(busy, "Alex", HOMES)
    store.join_list(partner, store.new_invite(busy)[0], "Sam")
    store.start_list(idle, "Kim", HOMES)
    store._run("update lists set updated = '2020-01-01' where id = (select list from members where visitor = ?)", idle)
    assert store.forget_before(datetime.now(UTC) - timedelta(days=7)) == 1
    assert store.shared(busy).partner.name == "Sam"
    assert len(store._run("select * from lists")) == 1


def test_the_block_kept_with_a_chat_holds_no_comments(client, pair, model):
    alex, sam = pair
    client.post("/v1/shared/homes/PL-101/comments", json={"text": "secret plan"}, headers=sam)
    model.replies = [call("shared_list")]
    chat = client.post("/v1/chats", headers=alex).json()["id"]
    block = send(client, alex, chat, "Where do we disagree?")[-1][1]["blocks"][0]
    assert block["type"] == "shortlist"
    assert next(r for r in block["homes"] if r["home"]["id"] == "PL-101")["comments"] == 1
    assert not re.search("secret plan", str(block))


def test_a_report_on_the_homes_both_want_is_a_report(desk):
    desk.shared = shared({"PL-101": ("yes", "yes"), "PL-104": ("yes", "no"), "PL-110": ("yes", "yes")})
    model = ScriptedModel(call("decision_report"))
    turn = [v for k, v in Agent(model).turn(desk, "Make a report on the homes we both want", []) if k == "done"][0]
    assert "shared_list" not in str(model.offered[0])
    assert "of 2 homes" in turn.text and turn.blocks[0]["type"] == "report"
