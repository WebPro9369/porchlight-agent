"""Visitors, their chats, saved homes and what they told us, in one SQLite file.

A visitor is a random secret that the client keeps. Every query is scoped to a visitor, so one
visitor can never read another's chats. Only a hash of the secret is stored.
"""

import hashlib
import json
import secrets
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .learn import Choice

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
        """Delete chats with no message since then, and visitors who came before then and have no chat left."""
        cutoff = moment.astimezone(UTC).isoformat(timespec="seconds")
        with self._lock:
            self._db.execute("begin immediate")
            try:
                self._db.execute("delete from chats where updated < ?", (cutoff,))
                gone = self._db.execute(
                    "delete from visitors where created < ? and id not in (select visitor from chats) returning id",
                    (cutoff,),
                ).fetchall()
                self._db.execute("commit")
            except BaseException:
                self._db.execute("rollback")
                raise
            self._db.execute("pragma wal_checkpoint(truncate)")  # or deleted text would stay in the log file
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
