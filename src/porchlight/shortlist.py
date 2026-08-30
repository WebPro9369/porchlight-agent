"""A list of homes that two people vote on, and where they disagree.

Neither person sees the other's vote on a home until they have voted themselves, so nobody is swayed by who went first.
Comments are between the two of them: they go to the page and never to a language model.
"""

from dataclasses import dataclass, field
from datetime import datetime

from .catalog import Catalog, Home

VOTES = ("yes", "maybe", "no")
MOST_HOMES = 30
MOST_COMMENTS = 300
INVITE_DAYS = 7

# In the order a list is best read: what needs talking about first, what is settled last.
STATES = ("split", "you", "both", "maybe", "them", "out")


@dataclass
class Member:
    visitor: int
    name: str


@dataclass
class Comment:
    id: int
    home: str
    visitor: int
    text: str
    created: str


@dataclass
class SharedList:
    """What the database holds, for one of its members."""

    me: int
    members: list[Member]  # in the order they joined, so the first one started it
    homes: list[tuple[str, int | None]] = field(default_factory=list)  # and who added each
    votes: dict[tuple[str, int], str] = field(default_factory=dict)
    comments: list[Comment] = field(default_factory=list)
    invited_until: datetime | None = None

    @property
    def partner(self) -> Member | None:
        return next((m for m in self.members if m.visitor != self.me), None)

    @property
    def started_it(self) -> bool:
        return self.members[0].visitor == self.me

    def vote(self, home: str, who: Member | int | None) -> str | None:
        return self.votes.get((home, who.visitor if isinstance(who, Member) else who))

    def state(self, home: str) -> str:
        """Who still has to vote, or what the two votes come to."""
        mine, theirs = self.vote(home, self.me), self.vote(home, self.partner)
        if mine is None:
            return "you"
        if theirs is None:
            return "them"
        if {mine, theirs} == {"yes", "no"}:
            return "split"
        if "no" in (mine, theirs):
            return "out"
        return "both" if mine == theirs == "yes" else "maybe"

    def in_state(self, *states: str) -> list[str]:
        return [home for home, _ in self.homes if self.state(home) in states]

    def may_remove(self, home: str) -> bool:
        """Whoever added a home may take it off. The other person can vote no instead, so nothing vanishes on them."""
        by = next((by for h, by in self.homes if h == home), None)
        return by in (None, self.me)


def build(shared: SharedList, catalog: Catalog, monthly: dict[str, int]) -> dict:
    """The list as one member sees it. `monthly` holds each home's full monthly cost for that member."""
    partner = shared.partner
    rows = []
    for home_id, by in shared.homes:
        home = catalog.find(home_id)
        if home is None:
            continue  # The listing is gone.
        mine, theirs = shared.vote(home_id, shared.me), shared.vote(home_id, partner)
        rows.append({
            "home": home.as_dict(), "monthly": monthly[home.id], "state": shared.state(home_id), "mine": mine,
            "theirs": theirs if mine else None, "they_voted": theirs is not None,
            "added_by": "you" if by == shared.me else partner.name if partner and by == partner.visitor else None,
            "may_remove": shared.may_remove(home_id), "gap": _gap(shared, home, catalog, monthly),
            "comments": sum(c.home == home_id for c in shared.comments),
        })  # fmt: skip
    rows.sort(key=lambda r: (STATES.index(r["state"]), r["monthly"]))
    return {
        "type": "shortlist",
        "partner": partner and partner.name,
        "homes": rows,
        "notes": ["Monthly costs use your own priorities, so the other person may see different figures."],
    }


def _gap(shared: SharedList, home: Home, catalog: Catalog, monthly: dict[str, int]) -> str | None:
    """For a home they disagree on: how it differs from one that the person against it does want."""
    if shared.state(home.id) != "split":
        return None
    against_me = shared.vote(home.id, shared.me) == "no"
    critic = shared.me if against_me else shared.partner.visitor
    # A home whose vote is still hidden from this member must not show up here.
    liked = [
        other
        for other, _ in shared.homes
        if other in monthly and shared.vote(other, critic) == "yes" and shared.vote(other, shared.me)
    ]
    if not liked:
        return None
    other = catalog.find(min(liked, key=lambda h: (abs(catalog.find(h).price - home.price), h)))
    gap, room = monthly[home.id] - monthly[other.id], home.sqft - other.sqft
    # What it lacks comes first: that is likelier to be behind a no.
    worse, better = [], []
    if gap:
        (worse if gap > 0 else better).append(f"costs ${abs(gap):,} {'more' if gap > 0 else 'less'} a month")
    if abs(room) >= 100:
        (better if room > 0 else worse).append(f"has {abs(room):,} sqft {'more' if room > 0 else 'less'} space")
    if beds := home.beds - other.beds:
        count = "one" if abs(beds) == 1 else abs(beds)
        words = f"has {count} {'more' if beds > 0 else 'fewer'} bedroom{'s' * (abs(beds) > 1)}"
        (better if beds > 0 else worse).append(words)
    if lacks := [f for f in other.features if f not in home.features][:3]:
        worse.append(f"doesn't list {_and(lacks, 'or')}")
    if not worse and not better:
        return None
    text = ", but ".join(_and(side) for side in (worse, better) if side)
    wants = "you want" if against_me else f"{shared.partner.name} wants"
    return f"Compared with {other.address}, which {wants}, it {text}."


def answer(block: dict, explain: bool = True) -> str:
    """Where the two of them stand, in a few sentences. A page that shows each explanation beside its home can leave them out."""
    rows, name = block["homes"], block["partner"]
    if not rows:
        return "Your shared list has no homes on it yet."
    if name is None:
        return f"Nobody has joined your shared list yet. It holds {_homes(len(rows))}. Votes can be compared once the other person opens your invite link."
    by_state = {state: [r for r in rows if r["state"] == state] for state in STATES}
    lines = []
    if split := by_state["split"]:
        lines.append(f"You disagree on {_names(split)}.")
        for row in split[:2]:
            who = f"you want it and {name} doesn't" if row["mine"] == "yes" else f"{name} wants it and you don't"
            subject = f"On {row['home']['address']}, {who}." if len(split) > 1 else f"{who[0].upper()}{who[1:]}."
            lines.append(f"{subject} {row['gap']}" if explain and row["gap"] else subject)
    if both := by_state["both"]:
        lines.append(f"You both want {_names(both)}.")
    if maybe := by_state["maybe"]:
        lines.append(f"Neither of you has ruled out {_names(maybe)}.")
    if (out := by_state["out"]) and len(out) == len(rows):
        lines.append("Every home on the list has a no from at least one of you and no yes.")
    waiting = sum(r["they_voted"] for r in by_state["you"])
    if waiting:
        lines.append(
            f"{name} has voted on {_homes(waiting)} that you haven't. You'll see {'that vote' if waiting == 1 else 'those votes'} after yours."
        )
    elif by_state["you"]:
        lines.append(f"You still have {_homes(len(by_state['you']))} to vote on.")
    if by_state["them"]:
        lines.append(f"{name} still has {_homes(len(by_state['them']))} to vote on.")
    return " ".join(lines)


def agreed(block: dict) -> str:
    """Only what the two of them both want."""
    both = [r for r in block["homes"] if r["state"] == "both"]
    maybe = [r for r in block["homes"] if r["state"] == "maybe"]
    if both:
        return f"You both want {_names(both)}." + (f" Neither of you has ruled out {_names(maybe)}." if maybe else "")
    text = "There's no home you've both voted yes on so far."
    return f"{text} Neither of you has ruled out {_names(maybe)}." if maybe else text


def about_home(block: dict, row: dict) -> str:
    """The votes on one home."""
    name, address = block["partner"], row["home"]["address"]
    if row["mine"] is None:
        voted = f" {name} has voted, and you'll see that vote after yours." if row["they_voted"] else ""
        return f"You haven't voted on {address} yet.{voted}"
    if row["theirs"] is None:
        return f"You voted {row['mine']} on {address}. {name or 'The other person'} hasn't voted on it yet."
    text = f"You voted {row['mine']} on {address} and {name} voted {row['theirs']}."
    return f"{text} {row['gap']}" if row["gap"] else text


def _homes(count: int) -> str:
    return "one home" if count == 1 else f"{count} homes"


def _names(rows: list[dict]) -> str:
    names = [r["home"]["address"] for r in rows[:3]]
    return _and([*names, f"{len(rows) - 3} more"] if len(rows) > 3 else names)


def _and(words: list[str], last: str = "and") -> str:
    return f"{', '.join(words[:-1])} {last} {words[-1]}" if len(words) > 1 else words[0]
