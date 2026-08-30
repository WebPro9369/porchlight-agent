"""Visitors, their chats, saved homes and what they told us, in one SQLite file.

A visitor is a random secret that the client keeps. Every query is scoped to a visitor, so one
visitor can never read another's chats. Only a hash of the secret is stored. The one thing two visitors
can both reach is a list they share, and only after one of them has used the other's invite.
"""

import hashlib
import json
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .learn import Choice
from .shortlist import INVITE_DAYS, MOST_COMMENTS, MOST_HOMES, Comment, Member, SharedList

SCHEMA = """
create table if not exists visitors (
  id integer primary key, key_hash text unique not null, profile text not null default '{}', created text not null
);
create table if not exists chats (
  id text primary key, visitor integer not null references visitors(id) on delete cascade,
  title text not null, state text not null default '{}', created text not null, updated text not null
);
create table if not exists messages (
  id integer primary key, chat text not null references chats(id) on delete cascade,
  role text not null, text text not null, extra text not null default '{}', created text not null
);
create table if not exists saved (
  visitor integer not null references visitors(id) on delete cascade, home text not null, created text not null,
  primary key (visitor, home)
);
create table if not exists choices (
  id integer primary key, visitor integer not null references visitors(id) on delete cascade,
  choice text not null, created text not null
);
create table if not exists salts (day text primary key, salt text not null);
create table if not exists answers (day text not null, who text not null, used integer not null, primary key (day, who));
create table if not exists lists (
  id integer primary key, invite_hash text unique, invite_until text, updated text not null
);
-- A visitor is in one list at most. Leaving it takes their votes and comments along.
create table if not exists members (
  visitor integer primary key references visitors(id) on delete cascade,
  list integer not null references lists(id) on delete cascade, name text not null, joined text not null
);
create table if not exists listed (
  list integer not null references lists(id) on delete cascade, home text not null,
  added_by integer references members(visitor) on delete set null, added text not null, primary key (list, home)
);
create table if not exists votes (
  list integer not null, home text not null, visitor integer not null references members(visitor) on delete cascade,
  vote text not null, primary key (list, home, visitor),
  foreign key (list, home) references listed(list, home) on delete cascade
);
create table if not exists comments (
  id integer primary key, list integer not null, home text not null,
  visitor integer not null references members(visitor) on delete cascade, text text not null, created text not null,
  foreign key (list, home) references listed(list, home) on delete cascade
);
create trigger if not exists last_one_out after delete on members
when not exists (select 1 from members where list = old.list)
begin delete from lists where id = old.list; end;
create index if not exists members_by_list on members(list);
create index if not exists comments_by_list on comments(list, home);
create index if not exists choices_by_visitor on choices(visitor, id);
create index if not exists messages_by_chat on messages(chat, id);
create index if not exists chats_by_visitor on chats(visitor, updated);
"""

MAX_PLACES = 5


class PlaceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    where: str = Field(default="", max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    trips: float = Field(default=5, ge=0, le=21)


class Partner(BaseModel):
    """The other person in a household. Money is shared; these are their own."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="Your partner", min_length=1, max_length=40)
    places: list[PlaceEntry] = Field(default_factory=list, max_length=MAX_PLACES)
    hour_value: float | None = Field(default=None, ge=0, le=300)
    wishes: list[str] = Field(default_factory=list, max_length=10)


class Profile(BaseModel):
    """What the visitor told us. All of it is optional."""

    model_config = ConfigDict(extra="forbid")
    places: list[PlaceEntry] = Field(default_factory=list, max_length=MAX_PLACES)
    income: int | None = Field(default=None, ge=0, le=100_000_000)
    monthly_debts: int | None = Field(default=None, ge=0, le=1_000_000)
    savings: int | None = Field(default=None, ge=0, le=100_000_000)
    down_payment: int | None = Field(default=None, ge=0, le=100_000_000)
    monthly_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    hour_value: float | None = Field(default=None, ge=0, le=300)  # None: use what was learned, or the default
    wishes: list[str] = Field(default_factory=list, max_length=10)
    partner: Partner | None = None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class SharingError(Exception):
    """Why a shared list can't be changed, in words for the person who tried."""


class Store:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.executescript("pragma journal_mode=wal; pragma foreign_keys=on; pragma secure_delete=on;" + SCHEMA)

    def _run(self, sql: str, *values) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    @contextmanager
    def _changing(self) -> Iterator[sqlite3.Connection]:
        """Several statements that happen together or not at all."""
        with self._lock:
            self._db.execute("begin immediate")
            try:
                yield self._db
                self._db.execute("commit")
            except BaseException:
                self._db.execute("rollback")
                raise

    # Visitors
    def new_visitor(self) -> str:
        key = secrets.token_urlsafe(32)
        self._run("insert into visitors (key_hash, created) values (?, ?)", _hash(key), _now())
        return key

    def visitor(self, key: str) -> int | None:
        rows = self._run("select id from visitors where key_hash = ?", _hash(key))
        return rows[0]["id"] if rows else None

    def forget(self, visitor: int) -> None:
        """Delete a visitor and everything of theirs."""
        self._run("delete from visitors where id = ?", visitor)

    def forget_before(self, moment: datetime) -> int:
        """Delete chats and shared lists that nobody has touched since then, and visitors from before then who have neither."""
        cutoff = moment.astimezone(UTC).isoformat(timespec="seconds")
        with self._changing() as db:
            db.execute("delete from chats where updated < ?", (cutoff,))
            db.execute("delete from lists where updated < ?", (cutoff,))
            gone = db.execute(
                "delete from visitors where created < ? and id not in (select visitor from chats)"
                " and id not in (select visitor from members) returning id",
                (cutoff,),
            ).fetchall()
        self._run("pragma wal_checkpoint(truncate)")  # or deleted text would stay in the log file
        return len(gone)

    # Answers used today
    def salt(self, day: str) -> str:
        """A secret for one day. Asking for a new day deletes everything counted on the days before."""
        with self._lock:
            row = self._db.execute("select salt from salts where day = ?", (day,)).fetchone()
            if row is None:
                self._db.execute("delete from salts where day < ?", (day,))
                self._db.execute("delete from answers where day < ?", (day,))
                self._db.execute("insert into salts values (?, ?)", (day, secrets.token_hex(16)))
                row = self._db.execute("select salt from salts where day = ?", (day,)).fetchone()
            return row["salt"]

    def count_answer(self, day: str, limits: dict[str, int]) -> str | None:
        """Adds one to every count that has a limit. If one is full, adds nothing and returns its name."""
        limits = {who: most for who, most in limits.items() if most}
        with self._lock:
            for who, most in limits.items():
                row = self._db.execute("select used from answers where day = ? and who = ?", (day, who)).fetchone()
                if row and row["used"] >= most:
                    return who
            self._db.executemany(
                "insert into answers values (?, ?, 1) on conflict (day, who) do update set used = used + 1",
                [(day, who) for who in limits],
            )
        return None

    def profile(self, visitor: int) -> Profile:
        return Profile(**json.loads(self._run("select profile from visitors where id = ?", visitor)[0]["profile"]))

    def set_profile(self, visitor: int, profile: Profile) -> None:
        self._run("update visitors set profile = ? where id = ?", profile.model_dump_json(), visitor)

    # Choices between homes, which the agent learns from
    def choices(self, visitor: int) -> list[Choice]:
        rows = self._run("select choice from choices where visitor = ? order by id", visitor)
        return [Choice(**json.loads(row["choice"])) for row in rows]

    def add_choice(self, visitor: int, choice: Choice) -> None:
        self._run(
            "insert into choices (visitor, choice, created) values (?, ?, ?)",
            visitor,
            json.dumps(choice.as_dict()),
            _now(),
        )

    def clear_choices(self, visitor: int) -> None:
        self._run("delete from choices where visitor = ?", visitor)

    # Chats
    def new_chat(self, visitor: int, title: str) -> str:
        chat, now = secrets.token_hex(8), _now()
        self._run("insert into chats values (?, ?, ?, '{}', ?, ?)", chat, visitor, title, now, now)
        return chat

    def chats(self, visitor: int) -> list[dict]:
        rows = self._run(
            "select id, title, created, updated from chats where visitor = ? order by updated desc, rowid desc", visitor
        )
        return [dict(row) for row in rows]

    def chat(self, visitor: int, chat: str) -> dict | None:
        rows = self._run(
            "select id, title, state, created, updated from chats where visitor = ? and id = ?", visitor, chat
        )
        return dict(rows[0]) | {"state": json.loads(rows[0]["state"])} if rows else None

    def set_state(self, chat: str, state: dict) -> None:
        self._run("update chats set state = ? where id = ?", json.dumps(state), chat)

    def rename_chat(self, chat: str, title: str) -> None:
        self._run("update chats set title = ? where id = ?", title, chat)

    def delete_chat(self, visitor: int, chat: str) -> bool:
        return bool(self._run("delete from chats where visitor = ? and id = ? returning id", visitor, chat))

    def add_message(self, chat: str, role: str, text: str, extra: dict | None = None) -> int:
        now = _now()
        rows = self._run(
            "insert into messages (chat, role, text, extra, created) values (?, ?, ?, ?, ?) returning id",
            chat, role, text, json.dumps(extra or {}), now,
        )  # fmt: skip
        self._run("update chats set updated = ? where id = ?", now, chat)
        return rows[0]["id"]

    def messages(self, chat: str) -> list[dict]:
        rows = self._run("select id, role, text, extra, created from messages where chat = ? order by id", chat)
        return [dict(row) | {"extra": json.loads(row["extra"])} for row in rows]

    # Saved homes
    def saved(self, visitor: int) -> list[str]:
        return [r["home"] for r in self._run("select home from saved where visitor = ? order by created", visitor)]

    def set_saved(self, visitor: int, home: str, on: bool) -> None:
        if on:
            self._run("insert or ignore into saved values (?, ?, ?)", visitor, home, _now())
        else:
            self._run("delete from saved where visitor = ? and home = ?", visitor, home)

    # Lists shared by two people
    def shared(self, visitor: int) -> SharedList | None:
        """The list this visitor is in, with everything on it."""
        with self._lock:
            mine = self._db.execute(
                "select id, invite_until from lists where id = (select list from members where visitor = ?)", (visitor,)
            ).fetchone()
            if mine is None:
                return None

            def rows(sql: str) -> list[sqlite3.Row]:
                return self._db.execute(sql, (mine["id"],)).fetchall()

            until = mine["invite_until"] and datetime.fromisoformat(mine["invite_until"])
            return SharedList(
                me=visitor,
                members=[Member(*r) for r in rows("select visitor, name from members where list = ? order by joined, visitor")],
                homes=[tuple(r) for r in rows("select home, added_by from listed where list = ? order by added, rowid")],
                votes={(r["home"], r["visitor"]): r["vote"] for r in rows("select * from votes where list = ?")},
                comments=[Comment(*r) for r in rows("select id, home, visitor, text, created from comments where list = ? order by id")],
                invited_until=until if until and until > datetime.now(UTC) else None,
            )  # fmt: skip

    @contextmanager
    def _on_list(self, visitor: int, home: str | None = None) -> Iterator[tuple[sqlite3.Connection, int]]:
        """A change to the visitor's own list. With a home, that home has to be on it."""
        with self._changing() as db:
            row = db.execute("select list from members where visitor = ?", (visitor,)).fetchone()
            if row is None:
                raise SharingError("You aren't sharing a list.")
            listed = "select 1 from listed where list = ? and home = ?"
            if home is not None and db.execute(listed, (row["list"], home)).fetchone() is None:
                raise SharingError("That home isn't on the shared list any more.")
            db.execute("update lists set updated = ? where id = ?", (_now(), row["list"]))
            yield db, row["list"]

    def start_list(self, visitor: int, name: str, homes: list[str]) -> None:
        with self._changing() as db:
            _not_sharing(db, visitor)
            list_id = db.execute("insert into lists (updated) values (?) returning id", (_now(),)).fetchone()["id"]
            db.execute("insert into members values (?, ?, ?, ?)", (visitor, list_id, name, _now()))
            _add_homes(db, list_id, visitor, homes)

    def new_invite(self, visitor: int) -> tuple[str, datetime]:
        """A key that lets one more person in, once. It replaces any earlier one."""
        key, until = secrets.token_urlsafe(32), datetime.now(UTC) + timedelta(days=INVITE_DAYS)
        with self._on_list(visitor) as (db, list_id):
            if db.execute("select count(*) from members where list = ?", (list_id,)).fetchone()[0] > 1:
                raise SharingError("Two people are on this list already.")
            db.execute(
                "update lists set invite_hash = ?, invite_until = ? where id = ?",
                (_hash(key), until.isoformat(), list_id),
            )
        return key, until

    def read_invite(self, key: str) -> tuple[str, int]:
        """Who sent an invite, and how many homes are on their list."""
        with self._lock:
            list_id = _invited_to(self._db, key)
            name = self._db.execute("select name from members where list = ? order by joined", (list_id,)).fetchone()[0]
            return name, self._db.execute("select count(*) from listed where list = ?", (list_id,)).fetchone()[0]

    def join_list(self, visitor: int, key: str, name: str) -> None:
        with self._changing() as db:
            list_id = _invited_to(db, key)
            if db.execute("select 1 from members where visitor = ? and list = ?", (visitor, list_id)).fetchone():
                raise SharingError("This is your own invite. Send it to the person you're looking with.")
            _not_sharing(db, visitor)
            db.execute("insert into members values (?, ?, ?, ?)", (visitor, list_id, name, _now()))
            db.execute(
                "update lists set invite_hash = null, invite_until = null, updated = ? where id = ?", (_now(), list_id)
            )

    def leave_list(self, visitor: int) -> None:
        with self._on_list(visitor) as (db, _):
            db.execute("delete from members where visitor = ?", (visitor,))

    def remove_partner(self, visitor: int) -> None:
        """Only for whoever started the list, or was left with it."""
        shared = self.shared(visitor)
        if shared and not shared.started_it:
            raise SharingError("Only the person who started the list can take someone off it. You can leave it.")
        with self._on_list(visitor) as (db, list_id):
            db.execute("delete from members where list = ? and visitor != ?", (list_id, visitor))

    def list_homes(self, visitor: int, homes: list[str]) -> None:
        with self._on_list(visitor) as (db, list_id):
            _add_homes(db, list_id, visitor, homes)

    def unlist_home(self, visitor: int, home: str) -> None:
        with self._on_list(visitor, home) as (db, list_id):
            gone = db.execute(
                "delete from listed where list = ? and home = ? and (added_by = ? or added_by is null) returning home",
                (list_id, home, visitor),
            ).fetchall()
            if not gone:
                raise SharingError("Only the person who added a home can take it off. You can vote no.")

    def vote(self, visitor: int, home: str, vote: str | None) -> None:
        with self._on_list(visitor, home) as (db, list_id):
            db.execute("delete from votes where list = ? and home = ? and visitor = ?", (list_id, home, visitor))
            if vote:
                db.execute("insert into votes values (?, ?, ?, ?)", (list_id, home, visitor, vote))

    def comment(self, visitor: int, home: str, text: str) -> None:
        with self._on_list(visitor, home) as (db, list_id):
            if db.execute("select count(*) from comments where list = ?", (list_id,)).fetchone()[0] >= MOST_COMMENTS:
                raise SharingError(f"A list holds up to {MOST_COMMENTS} comments. Delete one of yours first.")
            db.execute(
                "insert into comments (list, home, visitor, text, created) values (?, ?, ?, ?, ?)",
                (list_id, home, visitor, text, _now()),
            )

    def delete_comment(self, visitor: int, comment: int) -> None:
        with self._on_list(visitor) as (db, _):
            db.execute("delete from comments where id = ? and visitor = ?", (comment, visitor))


def _not_sharing(db: sqlite3.Connection, visitor: int) -> None:
    if db.execute("select 1 from members where visitor = ?", (visitor,)).fetchone():
        raise SharingError("You're already sharing a list. Leave that one first.")


def _invited_to(db: sqlite3.Connection, key: str) -> int:
    row = db.execute("select id, invite_until from lists where invite_hash = ?", (_hash(key),)).fetchone()
    if row is None or datetime.fromisoformat(row["invite_until"]) < datetime.now(UTC):
        raise SharingError("This invite doesn't work any more. Ask for a new link.")
    return row["id"]


def _add_homes(db: sqlite3.Connection, list_id: int, visitor: int, homes: list[str]) -> None:
    db.executemany(
        "insert or ignore into listed (list, home, added_by, added) values (?, ?, ?, ?)",
        [(list_id, home, visitor, _now()) for home in homes],
    )
    if db.execute("select count(*) from listed where list = ?", (list_id,)).fetchone()[0] > MOST_HOMES:
        raise SharingError(f"A shared list holds up to {MOST_HOMES} homes.")
