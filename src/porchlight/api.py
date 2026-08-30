"""The HTTP API. It returns data only; how a chat looks is up to the client.

A client first asks for a visitor key and then sends it as a bearer token with every request.
"""

import json
import logging
import re
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import decide, document, learn, shortlist, tools, tour
from .agent import Agent, Turn
from .catalog import FEATURES, KINDS, SORTS, Catalog, Filters
from .config import Settings
from .geo import NEARBY_KINDS, Maps
from .limits import LimitReached, Limits, SmallBodies
from .model import Model, ModelUnavailable, connect
from .shortlist import MOST_HOMES, VOTES, SharedList
from .store import Profile, SharingError, Store

log = logging.getLogger(__name__)

CLEAN_EVERY = 3600  # seconds between deletions of old chats
MODEL_HOSTS = {"anthropic": "Anthropic", "openai": "another company"}
QUESTION_POOL = 40  # homes that questions are drawn from: the likeliest ones, not every listing


class PageFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deal: Literal["sale", "rent"] = "sale"
    price_min: int | None = None
    price_max: int | None = None
    beds_min: int | None = None
    baths_min: float | None = None
    kinds: list[Literal[KINDS]] = []
    areas: list[str] = Field(default_factory=list, max_length=20)
    features: list[Literal[FEATURES]] = []
    sort: Literal[SORTS] = "newest"


class Page(BaseModel):
    """What the user is looking at, so that "this one" makes sense."""

    kind: Literal["home", "search", "saved", "chat"] = "chat"
    home: str | None = Field(None, max_length=20)
    filters: PageFilters | None = None


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    page: Page = Page()


class NewChoice(BaseModel):
    """The visitor would rather have one home than another."""

    chosen: str = Field(max_length=20)
    over: str = Field(max_length=20)


class RankRequest(BaseModel):
    """Rerank homes with other settings, without the model. Nothing is saved."""

    model_config = ConfigDict(extra="forbid")
    homes: list[str] = Field(min_length=1, max_length=50)
    hour_value: float | None = Field(None, ge=0, le=300)
    down_payment: int | None = Field(None, ge=0)
    rate: float | None = Field(None, ge=0, le=20)
    trips: float | None = Field(None, ge=0, le=21)


class OfferRequest(BaseModel):
    """What a home is worth to the visitor, without the model. Nothing is saved."""

    model_config = ConfigDict(extra="forbid")
    home: str = Field(max_length=20)
    against: list[str] = Field(default_factory=list, max_length=20)
    price: int | None = Field(None, ge=1)
    credit: int | None = Field(None, ge=1)
    rate: float | None = Field(None, ge=0, le=20)


class TourRequest(BaseModel):
    """A day of visits, without the model. Nothing is saved."""

    model_config = ConfigDict(extra="forbid")
    homes: list[str] = Field(min_length=1, max_length=20)
    start: str | None = Field(None, max_length=120)
    begin: int = Field(tour.START, ge=0, le=22 * 60, description="minutes after midnight")
    each: int = Field(tour.EACH, ge=10, le=180, description="minutes in each home")
    minutes: int | None = Field(None, ge=10, le=16 * 60, description="time available")


class ReportRequest(BaseModel):
    """The decision on one page, without the model. Nothing is saved."""

    model_config = ConfigDict(extra="forbid")
    homes: list[str] = Field(
        default_factory=list, max_length=tools.MOST_REPORTED, description="the saved homes when empty"
    )
    about: str | None = Field(
        None, max_length=20, description="one of the homes, which always gets a place on the page"
    )


# Letters, so a name reads as a name wherever it is shown.
Name = Annotated[str, Field(min_length=1, max_length=30, pattern=r"^[^\W\d_](?:[^\W\d_]|[ '\u2019.-])*$")]
Invite = Annotated[str, Field(min_length=20, max_length=100)]


class NewList(BaseModel):
    """A list to share. `name` is what the other person will see."""

    name: Name
    homes: list[str] = Field(default_factory=list, max_length=MOST_HOMES)


class InviteKey(BaseModel):
    invite: Invite


class Joining(InviteKey):
    name: Name


class Vote(BaseModel):
    vote: Literal[VOTES] | None = Field(description="null takes the vote back")


class NewComment(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def create_app(settings: Settings | None = None, model: Model | None = None, store: Store | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    catalog, maps = Catalog.load(settings.listings), Maps(live=settings.live_maps)
    store = store or Store(settings.database)
    agent = Agent(model or connect(settings.provider, settings.model, settings.model_url))
    busy: set[str] = set()
    busy_lock = threading.Lock()

    limits = Limits(settings, store)

    def address(request: Request) -> str:
        if settings.address_header:
            return request.headers.get(settings.address_header, "")
        return request.client.host if request.client else ""

    def count_request(request: Request) -> None:
        if request.url.path != "/v1/health":
            with _refusals():
                limits.request(address(request))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stopping = threading.Event()
        if settings.keep_days:
            threading.Thread(target=_clean, args=(store, settings.keep_days, stopping), daemon=True).start()
        yield
        stopping.set()

    app = FastAPI(
        title="Porchlight agent", version="1", docs_url="/docs", redoc_url=None,
        dependencies=[Depends(count_request)], lifespan=lifespan,
    )  # fmt: skip
    app.add_middleware(SmallBodies)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.origins),
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After"],
    )

    def visitor(authorization: Annotated[str, Header()] = "") -> int:
        found = store.visitor(authorization.removeprefix("Bearer ").strip())
        if found is None:
            raise HTTPException(401, "Unknown visitor. POST /v1/visitors for a key.")
        return found

    Visitor = Annotated[int, Depends(visitor)]

    def own_chat(chat_id: str, who: Visitor) -> dict:
        chat = store.chat(who, chat_id)
        if chat is None:
            raise HTTPException(404, "No such chat.")
        return chat

    OwnChat = Annotated[dict, Depends(own_chat)]

    def a_home(home_id: str):
        home = catalog.find(home_id)
        if home is None:
            raise HTTPException(404, "No such home.")
        return home

    def desk_for(who: int, state: dict | None = None, page: Page | None = None) -> tools.Desk:
        state, page = state or {}, page or Page()
        open_home = catalog.find(page.home) if page.kind == "home" and page.home else None
        on_search = page.kind == "search" and page.filters
        filters = _filters(page.filters.model_dump() if on_search else state.get("filters"))
        return tools.Desk(
            catalog=catalog, maps=maps, profile=store.profile(who), saved=store.saved(who),
            shown=list(state.get("shown", [])), filters=filters, page_home=open_home.id if open_home else None,
            choices=store.choices(who), shared=store.shared(who),
        )  # fmt: skip

    @app.get("/v1/health")
    def health() -> dict:
        return {
            "ok": True,
            "provider": settings.provider,
            "model": settings.model,
            "homes": len(catalog.homes),
            "live_maps": maps.live,
        }

    @app.get("/v1/options")
    def options() -> dict:
        """The words filters accept, so clients don't hard-code them."""
        return {
            "areas": [{"name": a.name, "lat": a.lat, "lon": a.lon} for a in maps.areas if a.name in catalog.area_names],
            "features": FEATURES, "kinds": KINDS, "sorts": SORTS, "nearby": NEARBY_KINDS,
            "about": {
                "sample_homes": not settings.listings,
                "model_host": _model_host(settings),
                "keep_days": settings.keep_days or None,
            },
        }  # fmt: skip

    @app.post("/v1/visitors", status_code=201)
    def new_visitor() -> dict:
        return {"key": store.new_visitor()}

    @app.delete("/v1/visitors/me", status_code=204)
    def forget_me(who: Visitor) -> None:
        store.forget(who)

    @app.get("/v1/profile")
    def get_profile(who: Visitor) -> Profile:
        return store.profile(who)

    @app.put("/v1/profile")
    def put_profile(profile: Profile, who: Visitor) -> Profile:
        if unknown := [w for w in profile.wishes if w not in FEATURES]:
            raise HTTPException(422, f"Not a known feature: {', '.join(unknown)}")
        store.set_profile(who, profile)
        return profile

    @app.get("/v1/places")
    def find_place(q: Annotated[str, Query(min_length=2, max_length=120)], who: Visitor) -> dict:
        spot = maps.locate(q)
        if spot is None:
            raise HTTPException(404, "Can't place that. Try a landmark or neighborhood.")
        return {"name": spot.name, "lat": spot.lat, "lon": spot.lon}

    # Homes
    @app.get("/v1/homes")
    def homes(
        deal: Literal["sale", "rent"] = "sale",
        price_min: int | None = None,
        price_max: int | None = None,
        beds_min: int | None = None,
        baths_min: float | None = None,
        kind: Annotated[list[str], Query()] = [],  # noqa: B006
        area: Annotated[list[str], Query()] = [],  # noqa: B006
        feature: Annotated[list[str], Query()] = [],  # noqa: B006
        sort: str = "newest",
        limit: Annotated[int, Query(ge=1, le=250)] = 24,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict:
        filters = Filters(
            deal=deal, price_min=price_min, price_max=price_max, beds_min=beds_min, baths_min=baths_min,
            kinds=tuple(kind), areas=tuple(area), features=tuple(feature), sort=sort,
        )  # fmt: skip
        hits = catalog.search(filters)
        return {"total": len(hits), "homes": [h.as_dict() for h in hits[offset : offset + limit]]}

    @app.get("/v1/homes/{home_id}")
    def home(home_id: str, who: Visitor) -> dict:
        found = a_home(home_id)
        desk = desk_for(who)
        scored = decide.score(found, desk.priorities(), desk.assumptions(), maps)
        return {
            **scored.as_dict(),
            "saved": found.id in desk.saved,
            "similar": [h.as_dict() for h in catalog.similar(found)],
            "notes": desk.assumptions().notes(found.deal),
        }

    @app.post("/v1/rank")
    def rank(request: RankRequest, who: Visitor) -> dict:
        pool = [a_home(h) for h in dict.fromkeys(request.homes)]
        return tools.build_ranking(
            desk_for(who), pool, request.hour_value, request.down_payment, request.rate, request.trips
        )["block"]  # fmt: skip

    @app.post("/v1/offer")
    def offer(request: OfferRequest, who: Visitor) -> dict:
        home, others = a_home(request.home), [a_home(h).id for h in request.against]
        try:
            return tools.build_offer(desk_for(who), home, others, request.price, request.credit, request.rate)
        except tools.ToolError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/v1/tour")
    def plan_tour(request: TourRequest, who: Visitor) -> dict:
        homes, desk = list(dict.fromkeys(map(a_home, request.homes))), desk_for(who)
        try:
            start = desk.spot(request.start) if request.start else None
            return tools.build_tour(
                desk, homes, "the homes you named", start, request.begin, request.each, request.minutes
            )
        except tools.ToolError as error:
            raise HTTPException(422, str(error)) from error

    def report_for(request: ReportRequest, who: int) -> dict:
        desk = desk_for(who)
        basis = "the homes you named" if request.homes else "your saved homes"
        homes = [a_home(h) for h in request.homes] or [h for h in map(catalog.find, desk.saved) if h]
        about = a_home(request.about) if request.about else None
        if about and about not in homes:
            raise HTTPException(422, "The home in `about` must be one of the homes.")
        try:
            made = tools.build_report(desk, homes, basis, about)
            # A client asks for the PDF by id, so all the saved homes are still called that.
            return made | ({"basis": "your saved homes"} if {h.id for h in homes} == set(desk.saved) else {})
        except tools.ToolError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/v1/report")
    def report(request: ReportRequest, who: Visitor) -> dict:
        return report_for(request, who)

    @app.post("/v1/report.pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
    def report_pdf(request: ReportRequest, who: Visitor) -> Response:
        """The same report as a PDF of one Letter page."""
        drawn = document.one_page(report_for(request, who), sample=not settings.listings)
        headers = {"Content-Disposition": 'attachment; filename="porchlight-report.pdf"', "Cache-Control": "no-store"}
        return Response(drawn, media_type="application/pdf", headers=headers)

    # Learning from choices
    @app.get("/v1/learning")
    def get_learning(who: Visitor) -> dict:
        """What the visitor's choices show, with how sure it is."""
        return tools.learning(desk_for(who))

    @app.get("/v1/learning/question")
    def next_question(who: Visitor, deal: Literal["sale", "rent"] = "sale", price_max: int | None = None) -> dict:
        """The two homes whose comparison would teach the most."""
        desk = desk_for(who)
        pool = catalog.search(Filters(deal=deal, price_max=price_max))
        near = decide.rank(pool, desk.priorities(), desk.assumptions(), Maps())[:QUESTION_POOL]
        pair = learn.next_question(near, desk.choices)
        if pair is None:
            raise HTTPException(404, "No more pairs to ask about.")
        return {"homes": [s.as_dict() for s in pair]}

    @app.post("/v1/choices", status_code=201)
    def choose(choice: NewChoice, who: Visitor) -> dict:
        desk = desk_for(who)
        try:
            made = tools.make_choice(desk, a_home(choice.chosen), a_home(choice.over))
        except tools.ToolError as error:
            raise HTTPException(422, str(error)) from error
        store.add_choice(who, made)
        desk.choices.append(made)
        return tools.learning(desk)

    @app.delete("/v1/choices", status_code=204)
    def forget_choices(who: Visitor) -> None:
        store.clear_choices(who)

    @app.get("/v1/saved")
    def saved(who: Visitor) -> dict:
        return {"homes": [h.as_dict() for h in map(catalog.find, store.saved(who)) if h]}

    @app.put("/v1/saved/{home_id}", status_code=204)
    def save(home_id: str, who: Visitor) -> None:
        store.set_saved(who, a_home(home_id).id, True)

    @app.delete("/v1/saved/{home_id}", status_code=204)
    def unsave(home_id: str, who: Visitor) -> None:
        store.set_saved(who, a_home(home_id).id, False)

    # A list for two. The invite travels in the body, never in an address, so it stays out of server logs.
    def shared_list(who: int) -> dict:
        desk = desk_for(who)
        return {"list": desk.shared and _shared(desk.shared, tools.build_shortlist(desk))}

    @app.get("/v1/shared")
    def get_shared(who: Visitor) -> dict:
        """The list this visitor shares, or null."""
        return shared_list(who)

    @app.post("/v1/shared", status_code=201)
    def start_sharing(new: NewList, who: Visitor) -> dict:
        with _sharing():
            store.start_list(who, new.name.strip(), [a_home(h).id for h in new.homes])
        return shared_list(who)

    @app.post("/v1/shared/invite", status_code=201)
    def invite(who: Visitor) -> dict:
        """A key for one other person. It works once, for a week, and replaces the last one."""
        with _sharing():
            key, until = store.new_invite(who)
        return {"invite": key, "until": until.isoformat(timespec="seconds")}

    @app.post("/v1/shared/preview")
    def preview_invite(asked: InviteKey, who: Visitor) -> dict:
        with _sharing(404):
            name, homes = store.read_invite(asked.invite)
        return {"from": name, "homes": homes}

    @app.post("/v1/shared/join")
    def join(joining: Joining, who: Visitor) -> dict:
        with _sharing():
            store.join_list(who, joining.invite, joining.name.strip())
        return shared_list(who)

    @app.delete("/v1/shared/me", status_code=204)
    def leave(who: Visitor) -> None:
        """Leaves the list, with this visitor's votes and comments. The last one out deletes it."""
        with _sharing():
            store.leave_list(who)

    @app.delete("/v1/shared/partner")
    def remove_partner(who: Visitor) -> dict:
        with _sharing():
            store.remove_partner(who)
        return shared_list(who)

    @app.put("/v1/shared/homes/{home_id}")
    def share_home(home_id: str, who: Visitor) -> dict:
        with _sharing():
            store.list_homes(who, [a_home(home_id).id])
        return shared_list(who)

    @app.delete("/v1/shared/homes/{home_id}")
    def unshare_home(home_id: str, who: Visitor) -> dict:
        with _sharing():
            store.unlist_home(who, a_home(home_id).id)
        return shared_list(who)

    @app.put("/v1/shared/homes/{home_id}/vote")
    def vote(home_id: str, cast: Vote, who: Visitor) -> dict:
        with _sharing():
            store.vote(who, a_home(home_id).id, cast.vote)
        return shared_list(who)

    @app.post("/v1/shared/homes/{home_id}/comments", status_code=201)
    def comment(home_id: str, new: NewComment, who: Visitor) -> dict:
        text = _plain(new.text)
        if not text:
            raise HTTPException(422, "The comment is empty.")
        with _sharing():
            store.comment(who, a_home(home_id).id, text)
        return shared_list(who)

    @app.delete("/v1/shared/comments/{comment_id}")
    def delete_comment(comment_id: int, who: Visitor) -> dict:
        with _sharing():
            store.delete_comment(who, comment_id)
        return shared_list(who)

    # Chats
    @app.get("/v1/chats")
    def chats(who: Visitor) -> dict:
        return {"chats": store.chats(who)}

    @app.post("/v1/chats", status_code=201)
    def new_chat(who: Visitor) -> dict:
        return {"id": store.new_chat(who, "New chat")}

    @app.get("/v1/chats/{chat_id}")
    def read_chat(chat: OwnChat) -> dict:
        messages = [{"id": m["id"], "role": m["role"], "text": m["text"], "created": m["created"], **_public(m["extra"])}
                    for m in store.messages(chat["id"])]  # fmt: skip
        return {"id": chat["id"], "title": chat["title"], "messages": messages}

    @app.delete("/v1/chats/{chat_id}", status_code=204)
    def delete_chat(chat: OwnChat, who: Visitor) -> None:
        store.delete_chat(who, chat["id"])

    @app.get("/v1/chats/{chat_id}/messages/{message_id}/trace")
    def trace(message_id: int, chat: OwnChat) -> dict:
        """How an answer was made: model calls, tools, checks and timing."""
        found = next((m for m in store.messages(chat["id"]) if m["id"] == message_id), None)
        if found is None or "trace" not in found["extra"]:
            raise HTTPException(404, "No trace for that message.")
        return found["extra"]["trace"]

    @app.post("/v1/chats/{chat_id}/messages")
    def send(message: NewMessage, chat: OwnChat, who: Visitor, request: Request) -> Response:
        """Send a message. The reply is a stream of server-sent events: status, plan, block, answer, error."""
        chat_id, text = chat["id"], message.text.strip()
        if not text:
            raise HTTPException(422, "The message is empty.")
        with busy_lock:
            if chat_id in busy:
                raise HTTPException(409, "Still answering the last message in this chat.")
            busy.add(chat_id)
        try:
            with _refusals():
                limits.answer(who, address(request))
            desk = desk_for(who, chat["state"], message.page)
            before = desk.profile.model_copy(deep=True), list(desk.saved), len(desk.choices)
            history = _history(store.messages(chat_id))
            store.add_message(chat_id, "user", text)
            if not history:
                store.rename_chat(chat_id, _title(text))
        except Exception:
            busy.discard(chat_id)
            raise

        def finish(turn: Turn) -> dict:
            extra = {"blocks": turn.blocks, "sources": turn.sources, "follow_ups": turn.follow_ups,
                     "plan": turn.plan, "tools": turn.tools, "repaired": turn.repaired,
                     "trace": {**turn.trace.summary(), "spans": turn.trace.spans}}  # fmt: skip
            number = store.add_message(chat_id, "assistant", turn.text, extra)
            state = {"shown": desk.shown, "filters": desk.filters.as_dict() if desk.filters else None}
            store.set_state(chat_id, state)
            if desk.profile != before[0]:
                store.set_profile(who, desk.profile)
            for choice in desk.choices[before[2] :]:
                store.add_choice(who, choice)
            for home_id in set(desk.saved) ^ set(before[1]):
                store.set_saved(who, home_id, home_id in desk.saved)
            return {"id": number, "text": turn.text, **_public(extra)}

        def events() -> Iterator[str]:
            try:
                for kind, value in agent.turn(desk, text, history, _page_text(desk, message.page)):
                    if kind == "status":
                        yield _event("status", {"text": value})
                    elif kind == "plan":
                        yield _event("plan", {"steps": value})
                    elif kind == "block":
                        yield _event("block", value)
                    else:
                        yield _event("answer", finish(value))
            except ModelUnavailable as error:
                log.warning("model unavailable: %s", error)
                yield _event("error", {"text": "The language model isn't reachable right now. Try again in a moment."})
            except Exception:
                log.exception("turn failed")
                yield _event("error", {"text": "Something went wrong while answering. Try again."})
            finally:
                busy.discard(chat_id)

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    return app


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except LimitReached as limit:
        raise HTTPException(429, str(limit), {"Retry-After": str(limit.seconds)}) from limit


@contextmanager
def _sharing(status: int = 409) -> Iterator[None]:
    try:
        yield
    except SharingError as error:
        raise HTTPException(status, str(error)) from error


def _shared(shared: SharedList, block: dict) -> dict:
    """The list for its own page: the block a chat would show, plus the words of the comments."""
    names = {m.visitor: "you" if m.visitor == shared.me else m.name for m in shared.members}
    said: dict[str, list[dict]] = {}
    for c in shared.comments:
        said.setdefault(c.home, []).append(
            {"id": c.id, "by": names[c.visitor], "mine": c.visitor == shared.me, "text": c.text, "created": c.created}
        )
    return {
        **block,
        "summary": shortlist.answer(block, explain=False),
        "started_it": shared.started_it,
        "invited_until": shared.invited_until and shared.invited_until.isoformat(timespec="seconds"),
        "homes": [row | {"comments": said.get(row["home"]["id"], [])} for row in block["homes"]],
    }


def _plain(text: str) -> str:
    """Without control characters, or the ones that make text run backwards."""
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", text).strip()


def _clean(store: Store, days: int, stopping: threading.Event) -> None:
    while True:
        try:
            if gone := store.forget_before(datetime.now(UTC) - timedelta(days=days)):
                log.info("deleted %d old visitors", gone)
        except Exception:
            log.exception("deleting old chats failed")
        if stopping.wait(CLEAN_EVERY):
            return


def _model_host(settings: Settings) -> str | None:
    """Which company gets the messages, if any."""
    local = urlsplit(settings.model_url).hostname in ("127.0.0.1", "localhost", "::1")
    return None if local else MODEL_HOSTS.get(settings.provider)


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def _public(extra: dict) -> dict:
    return {key: extra.get(key, []) for key in ("blocks", "sources", "follow_ups", "plan")}


def _title(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 48 else text[:47].rsplit(" ", 1)[0] + "…"


def _history(messages: list[dict]) -> list[dict]:
    """Earlier turns for the model. A message that never got an answer is left out."""
    turns = []
    for asked, answered in zip(messages, messages[1:], strict=False):
        if asked["role"] == "user" and answered["role"] == "assistant":
            turns += [{"role": "user", "content": asked["text"]}, {"role": "assistant", "content": answered["text"]}]
    return turns


def _filters(data: dict | None) -> Filters | None:
    return Filters(**{k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}) if data else None


def _page_text(desk: tools.Desk, page: Page) -> str:
    if desk.page_home:
        return f'The user has this listing open: {desk.catalog.find(desk.page_home).line()}. "This home" means it.'
    if page.kind == "search" and desk.filters:
        return f"The user is on the search page, filtered to: {desk.filters.describe()}."
    if page.kind == "saved":
        return "The user is on their saved homes page."
    return ""
