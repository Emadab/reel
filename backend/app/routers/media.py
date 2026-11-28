"""Shows, books and games API. Every route 404s while its medium's flag is off."""
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlmodel import Session, col, delete, func, select

from .. import books, games, items, media, shows
from ..cards import normalize
from ..config import settings
from ..db import get_session
from ..flags import require_kind
from ..models_media import Event, ExternalId, Item, ItemPerson, LibraryEntry, MediaFeedback, Person, Run, Season
from ..providers import PRIMARY
from ..recommender import media as recs
from ..status import STICKY, transition

router = APIRouter(prefix="/media")
Kind = Literal["show", "book", "game"]
Shelf = Literal["wishlist", "backlog", "not_interested"]
Precision = Literal["day", "month", "year", "unknown"]
INACTIVE = timedelta(weeks=6)
SUGGEST = {"watching": "on_hold", "playing": "shelved"}


def _item(s: Session, item_id: int) -> Item:
    item = items.get_item(s, item_id)
    require_kind(s, item.kind)
    return item


def _run(s: Session, run_id: int) -> tuple[Run, Item]:
    run = s.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Not found")
    return run, _item(s, run.item_id)


# ---- search and add ----

@router.get("/{kind}/search")
async def search(kind: Kind, q: str, s: Session = Depends(get_session)):
    """Your own items first, then the provider's results (marked when already in your library)."""
    require_kind(s, kind)
    q = q.strip()
    if len(q) < 2:
        return {"local": [], "results": []}
    local = [i for i in s.exec(select(Item).where(Item.kind == kind, col(Item.title).ilike(f"%{q}%")).limit(20))]
    try:
        hits = await PRIMARY[kind].search(q, kind)
    except HTTPException as e:  # offline, blocked or no key: your own matches still show
        if e.status_code != 503:
            raise
        return {"local": [items.card(s, i) for i in local], "results": [], "offline": e.detail}
    local = local[:6]  # online, the provider's results get the room
    out = []
    for h in hits:
        known = items.find(s, h.source, h.ext_id)
        thumb = f"/api/media/thumb?u={quote(h.cover_url, safe='')}" if h.cover_url else None
        out.append({**h.__dict__, "cover_url": thumb, "item_id": known.id if known else None})
    return {"local": [items.card(s, i) for i in local], "results": out}


THUMB_HOSTS = {"image.tmdb.org", "covers.openlibrary.org", "media.rawg.io"}


@router.get("/thumb", include_in_schema=False)
async def thumb(u: str):
    """Search-result covers, downloaded once into data/media/thumb so the UI never hot-links a provider."""
    if urlparse(u).scheme != "https" or urlparse(u).hostname not in THUMB_HOSTS:
        raise HTTPException(404, "Not found")
    path = await media.store_image("thumb", u)
    if not path:
        raise HTTPException(404, "Not found")
    return FileResponse(settings.media_dir / path.removeprefix("/media/"), headers={"Cache-Control": "max-age=604800"})


class AddIn(BaseModel):
    ext_id: str
    shelf: Shelf | None = None
    status: str | None = None
    started_on: date | None = None
    date_precision: Precision = "day"


@router.post("/{kind}/items")
async def add(kind: Kind, body: AddIn, s: Session = Depends(get_session)):
    require_kind(s, kind)
    item = await items.ensure(s, kind, body.ext_id)  # opening a search result caches it without adding it to your library
    if body.shelf:
        entry = items.library_entry(s, item)
        entry.shelf = body.shelf
        s.add(entry)
    if body.status:
        run = items.new_run(s, item, date_precision=body.date_precision)
        transition(s, run, kind, body.status, endless=item.endless, when=body.started_on)
        if kind == "show":
            shows.derive(s, item, run)
    s.commit()
    return items.card(s, item)


# ---- library ----

@router.get("/{kind}/library")
def library(kind: Kind, status: list[str] | None = Query(None), genre: list[str] | None = Query(None),
            sort: Literal["recent", "watched", "rating", "year", "title"] = "recent", s: Session = Depends(get_session)):
    require_kind(s, kind)
    rows = s.exec(select(Item, LibraryEntry).join(LibraryEntry, col(LibraryEntry.item_id) == col(Item.id)).where(Item.kind == kind)).all()
    # everything in bulk: one query each for runs and last-activity times, not several per card
    by_item: dict[int, list[Run]] = {}
    for r in s.exec(select(Run).join(Item, col(Item.id) == col(Run.item_id)).where(Item.kind == kind).order_by(col(Run.run_no))):
        by_item.setdefault(r.item_id, []).append(r)
    last = _last_events(s, kind)
    watched = _watched_all(s, kind, by_item) if sort == "watched" else {}
    cards, counts = [], {"all": 0}
    for item, entry in rows:
        c = items.card(s, item, entry, rs=by_item.get(item.id, []))  # type: ignore[arg-type]
        key = c["status"] or "none"
        counts[key] = counts.get(key, 0) + 1
        counts["all"] += 1
        if (not status or key in status) and (not genre or set(genre) & set(item.genres)):
            c["_recent"] = items.utc(last.get(item.id) or entry.added_at).isoformat()  # type: ignore[arg-type]
            c["_watched"] = watched.get(item.id, "")  # type: ignore[arg-type]
            cards.append(c)
    keys = {"recent": lambda c: c["_recent"], "watched": lambda c: (c["_watched"], c["_recent"]),
            "rating": lambda c: (c["my_rating"] or 0, c["_recent"]),
            "year": lambda c: (c["year"] or 0, c["title"]), "title": lambda c: c["title"].lower()}
    cards.sort(key=keys[sort], reverse=sort in ("recent", "watched", "rating", "year"))
    for c in cards:
        c.pop("_recent")
        c.pop("_watched")
    genres = sorted({g for item, _ in rows for g in item.genres})
    return {"counts": counts, "items": cards, "genres": genres}


def _last_events(s: Session, kind: str, event_kind: str | None = None) -> dict[int, datetime]:
    q = select(Event.item_id, func.max(Event.occurred_at)).join(Item, col(Item.id) == col(Event.item_id)).where(Item.kind == kind)
    if event_kind:
        q = q.where(Event.kind == event_kind)
    return {i: (datetime.fromisoformat(t) if isinstance(t, str) else t) for i, t in s.exec(q.group_by(col(Event.item_id)))}


def _watched_all(s: Session, kind: str, by_item: dict[int, list[Run]]) -> dict[int, str]:
    """When you last watched each item: a show's latest episode, or a run's finish (else start) date. Unknown
    dates (0001-01-01) sort after every real one; never watched sorts last."""
    if kind == "show":
        return {i: items.utc(t).date().isoformat() for i, t in _last_events(s, kind, "episode_watched").items()}
    out = {}
    for i, rs in by_item.items():
        dates = [d for r in rs if (d := r.finished_on or r.started_on)]
        if dates:
            out[i] = max(dates).isoformat()
    return out


@router.get("/shows/up-next")
def up_next(s: Session = Depends(get_session)):
    require_kind(s, "show")
    out = []
    for item, run in items.current_runs(s, "show"):
        if run.status != "watching":
            continue
        nxt = shows.next_episode(s, item, run)
        if nxt:
            evs = shows.watched_events(s, run).values()
            # the most recently watched episode first; a status change or a new airing doesn't bump a show
            last = max(((items.utc(e.occurred_at), e.id or 0) for e in evs), default=(datetime.min.replace(tzinfo=UTC), 0))
            out.append({"item": items.card(s, item, run=run), "episode": shows.episode_out(nxt, {}),
                        "progress": run.progress, "last": last[0].isoformat(), "_key": last})
    out.sort(key=lambda x: x.pop("_key"), reverse=True)
    return out


@router.get("/shows/upcoming")
def upcoming(s: Session = Depends(get_session)):
    """The next unaired episode of every show you're watching or caught up on, soonest first."""
    require_kind(s, "show")
    out = []
    for item, run in items.current_runs(s, "show"):
        if run.status in ("watching", "caught_up") and (ep := shows.upcoming_episode(s, item)):
            out.append({"item": items.card(s, item, run=run), "episode": shows.episode_out(ep, {})})
    out.sort(key=lambda x: x["episode"]["airstamp"])
    return out


# ---- detail ----

@router.get("/items/{item_id}")
async def detail(item_id: int, s: Session = Depends(get_session)):
    item = _item(s, item_id)
    if item.details.get("light"):  # a recommendation cached from a list: fetch its full record on first open
        item = await items.refresh(s, item)
    if item.kind == "show":
        await shows.ensure_collection(s, item)
    pending = item.kind == "game" and await games.ensure_collection(s, item)
    return {**_detail(s, item), "collection_pending": pending}


@router.post("/items/{item_id}/refresh")
async def refresh(item_id: int, s: Session = Depends(get_session)):
    item = _item(s, item_id)
    item = await items.refresh(s, item)
    if item.kind == "show":
        if imdb := shows.imdb_id(s, item):  # IMDb / RT / Metacritic again too, before answering
            await shows.fill_scores(item.id, imdb, fresh=True)  # type: ignore[arg-type]
            s.refresh(item)
        await shows.ensure_collection(s, item)
    if item.kind == "show" and (run := items.current_run(s, item.id)):  # type: ignore[arg-type]
        shows.derive(s, item, run)
        s.commit()
    return _detail(s, item)


def _detail(s: Session, item: Item) -> dict:
    run = items.current_run(s, item.id)  # type: ignore[arg-type]
    entry = s.get(LibraryEntry, item.id)
    people = s.exec(select(ItemPerson, Person).join(Person, col(Person.id) == col(ItemPerson.person_id))
                    .where(ItemPerson.item_id == item.id).order_by(col(ItemPerson.ord))).all()
    out = {
        **items.card(s, item, entry, run),
        "original_title": item.original_title, "overview": item.overview, "tagline": item.tagline, "tags": item.tags,
        "release_date": item.release_date.isoformat() if item.release_date else None, "details": item.details,
        "people": [{"name": p.name, "role": ip.role, "character": ip.character, "photo": p.photo_path} for ip, p in people],
        "owned": entry.owned if entry else False, "platforms": entry.platforms if entry else [],
        "runs": [_run_out(r) for r in items.runs(s, item.id)],  # type: ignore[arg-type]
        "suggest": _suggest(s, run),
        "external_ids": {e.source: e.ext_id for e in s.exec(select(ExternalId).where(ExternalId.item_id == item.id))},
        "neighbors": recs.neighbors(s, item),
        "neighbors_pending": item.embedding is None and recs.embed_soon(item.kind),  # the page polls until it's embedded
    }
    if item.kind == "show":
        seen = shows.watched_events(s, run)
        eps = shows.episodes(s, item.id)  # type: ignore[arg-type]
        seasons = s.exec(select(Season).where(Season.item_id == item.id).order_by(col(Season.number))).all()
        rated = (run.season_ratings if run else None) or {}
        out["seasons"] = [{"number": se.number, "name": se.name, "premiere": se.premiere_date.isoformat() if se.premiere_date else None,
                           "rating": rated.get(str(se.number)), "episodes": [shows.episode_out(e, seen) for e in eps if e.season == se.number]} for se in seasons]
        nxt, upcoming = shows.next_episode(s, item, run), shows.upcoming_episode(s, item)
        out["next_episode"] = shows.episode_out(nxt, seen) if nxt else None
        out["upcoming_episode"] = shows.episode_out(upcoming, seen) if upcoming else None
        out["collection"] = shows.collection_out(s, item)
        out["scores_pending"] = shows.scores_pending(s, item)
    if item.kind == "game":
        out["time_left"] = games.time_left(item, run)
        out["collection"] = shows.collection_out(s, item)  # same shape as a show's
    from ..flags import enabled

    if enabled(s, "announcements"):
        from .announcements import follow_state

        out["follow"] = follow_state(s, item.id)  # type: ignore[arg-type]
    return out


def _run_out(r: Run) -> dict:
    return {"id": r.id, "run_no": r.run_no, "status": r.status, "status_source": r.status_source,
            "started_on": r.started_on.isoformat() if r.started_on else None,
            "finished_on": r.finished_on.isoformat() if r.finished_on else None, "date_precision": r.date_precision,
            "progress": r.progress, "goal": r.goal, "variant": r.variant, "rating": r.rating, "review": r.review,
            "season_ratings": r.season_ratings or {}, "show_rating": r.show_rating}


def _suggest(s: Session, run: Run | None) -> str | None:
    """Six weeks without activity on a show you're watching or a game you're playing: suggest pausing it.
    Never applied automatically (§5.3 'prompt, don't guess')."""
    if not run or run.status not in SUGGEST:
        return None
    last = items.last_activity(s, run)
    return SUGGEST[run.status] if last and datetime.now(UTC) - last > INACTIVE else None


# ---- library entry ----

class LibraryPatch(BaseModel):
    shelf: Shelf | Literal[""] | None = None
    owned: bool | None = None
    platforms: list[str] | None = None
    formats: list[str] | None = None
    priority: int | None = None
    endless: bool | None = None


@router.patch("/items/{item_id}")
def patch_item(item_id: int, body: LibraryPatch, s: Session = Depends(get_session)):
    item = _item(s, item_id)
    entry = items.library_entry(s, item)
    for f in ("owned", "platforms", "formats", "priority"):
        if (v := getattr(body, f)) is not None:
            setattr(entry, f, v)
    if body.shelf is not None:
        entry.shelf = body.shelf or None
    if body.endless is not None:
        item.endless = body.endless
        s.add(item)
    s.add(entry)
    s.commit()
    return _detail(s, item)


@router.delete("/items/{item_id}", status_code=204)
def remove(item_id: int, s: Session = Depends(get_session)):
    """Remove from your library: the entry, runs and history go; the cached metadata stays."""
    item = _item(s, item_id)
    s.exec(delete(Event).where(col(Event.item_id) == item.id))  # type: ignore[call-overload]
    s.exec(delete(Run).where(col(Run.item_id) == item.id))  # type: ignore[call-overload]
    if entry := s.get(LibraryEntry, item.id):
        s.delete(entry)
    s.commit()


# ---- runs ----

class RunIn(BaseModel):
    status: str
    started_on: date | None = None
    finished_on: date | None = None
    date_precision: Precision = "day"
    goal: Literal["main", "main_extras", "completionist"] | None = None
    variant: dict = Field(default_factory=dict)
    rating: float | None = Field(default=None, gt=0, le=10)


@router.post("/items/{item_id}/runs")
def start_run(item_id: int, body: RunIn, s: Session = Depends(get_session)):
    """A rewatch, reread or replay is a new run; earlier runs are never overwritten. Backfilled runs may start
    directly in a final state with partial dates."""
    item = _item(s, item_id)
    run = items.new_run(s, item, date_precision=body.date_precision, goal=body.goal, variant=body.variant,
                        rating=body.rating, started_on=body.started_on, finished_on=body.finished_on)
    transition(s, run, item.kind, body.status, endless=item.endless, when=body.finished_on or body.started_on)
    if item.kind == "show":
        shows.derive(s, item, run)
    s.commit()
    return _detail(s, item)


class RunPatch(BaseModel):
    rating: float | None = Field(default=None, gt=0, le=10)
    clear_rating: bool = False
    review: str | None = None
    goal: Literal["main", "main_extras", "completionist"] | None = None
    variant: dict | None = None
    started_on: date | None = None
    finished_on: date | None = None
    clear_started: bool = False
    clear_finished: bool = False
    date_precision: Precision | None = None


@router.patch("/runs/{run_id}")
def patch_run(run_id: int, body: RunPatch, s: Session = Depends(get_session)):
    run, item = _run(s, run_id)
    for f in ("review", "goal", "variant", "started_on", "finished_on", "date_precision"):
        if (v := getattr(body, f)) is not None:
            setattr(run, f, v)
    if body.clear_started:
        run.started_on = None
    if body.clear_finished:
        run.finished_on = None
    # same rule as movie watches: month → the 1st, year → Jan 1, unknown → 0001-01-01
    run.started_on = normalize(run.started_on, run.date_precision) if run.started_on else None
    run.finished_on = normalize(run.finished_on, run.date_precision) if run.finished_on else None
    if body.rating is not None or body.clear_rating:
        if item.kind == "show":  # a whole-show score; cleared, the show falls back to its seasons' average
            run.show_rating = None if body.clear_rating else body.rating
            run.rating = run.show_rating or _season_average(run)
        else:
            run.rating = None if body.clear_rating else body.rating
        s.add(Event(item_id=item.id, run_id=run.id, kind="rating", payload={"rating": run.rating}))  # type: ignore[arg-type]
    run.updated_at = datetime.now(UTC)
    s.add(run)
    s.commit()
    return _detail(s, item)


class StatusIn(BaseModel):
    status: str


@router.patch("/runs/{run_id}/status")
def set_status(run_id: int, body: StatusIn, s: Session = Depends(get_session)):
    run, item = _run(s, run_id)
    transition(s, run, item.kind, body.status, endless=item.endless)
    if item.kind == "show" and body.status not in STICKY:
        shows.derive(s, item, run)  # resuming a paused show lands on its real derived state
    s.commit()
    return _detail(s, item)


@router.post("/items/{item_id}/status")
def set_item_status(item_id: int, body: StatusIn, s: Session = Depends(get_session)):
    """The status control on the detail page: changes the current run, starting the first one if needed."""
    item = _item(s, item_id)
    run = items.current_run(s, item.id) or items.new_run(s, item)  # type: ignore[arg-type]
    transition(s, run, item.kind, body.status, endless=item.endless)
    if item.kind == "show" and body.status not in STICKY:
        shows.derive(s, item, run)
    s.commit()
    return _detail(s, item)


@router.delete("/runs/{run_id}", status_code=204)
def delete_run(run_id: int, s: Session = Depends(get_session)):
    run, _ = _run(s, run_id)
    s.exec(delete(Event).where(col(Event.run_id) == run.id))  # type: ignore[call-overload]
    s.delete(run)
    s.commit()


class ProgressIn(BaseModel):
    unit: Literal["page", "percent", "minutes"] | None = None  # books
    current: float | None = Field(default=None, ge=0)
    total: float | None = Field(default=None, gt=0)
    hours: float | None = Field(default=None, ge=0)  # games: total hours so far
    percent: float | None = Field(default=None, ge=0, le=100)


@router.post("/runs/{run_id}/progress")
def progress(run_id: int, body: ProgressIn, s: Session = Depends(get_session)):
    run, item = _run(s, run_id)
    if item.kind == "book":
        books.update_progress(s, item, run, body.unit, body.current, body.total)
    elif item.kind == "game":
        games.log_hours(s, item, run, body.hours, body.percent)
    else:
        raise HTTPException(422, "Shows track progress through episodes")
    s.commit()
    return _detail(s, item)


# ---- episodes ----

class EpisodesIn(BaseModel):
    episode_ids: list[int] = Field(default_factory=list)
    season: int | None = None
    watched: bool = True
    watched_on: date | None = None  # with a date (or unknown), ticked episodes get it; ticked ones are re-dated
    date_precision: Precision = "day"
    on_air_dates: bool = False  # each episode watched (or re-dated to) the day it aired


@router.post("/items/{item_id}/episodes")
def tick(item_id: int, body: EpisodesIn, s: Session = Depends(get_session)):
    item = _item(s, item_id)
    if item.kind != "show":
        raise HTTPException(422, "Only shows have episodes")
    ids = list(body.episode_ids)
    if body.season is not None:  # mark the whole season: every aired episode
        ids += [e.id for e in shows.episodes(s, item.id) if e.season == body.season and (shows.aired(e) or not body.watched)]  # type: ignore[arg-type, misc]
    dated = body.watched_on is not None or body.date_precision == "unknown"
    shows.set_watched(s, item, ids, body.watched, shows.event_time(body.watched_on, body.date_precision) if dated else None,
                      body.date_precision if dated else "day", on_air=body.watched and body.on_air_dates)
    return _detail(s, item)


def _season_average(run: Run) -> float | None:
    scores = list((run.season_ratings or {}).values())
    return round(sum(scores) / len(scores), 1) if scores else None


class SeasonRatingIn(BaseModel):
    rating: float | None = Field(default=None, gt=0, le=10)  # None clears it


@router.patch("/items/{item_id}/seasons/{number}")
def rate_season(item_id: int, number: int, body: SeasonRatingIn, s: Session = Depends(get_session)):
    """Rate a season for the current time through the show; a rewatch rates its seasons afresh."""
    item = _item(s, item_id)
    if not s.exec(select(Season).where(Season.item_id == item.id, Season.number == number, Season.number > 0)).first():
        raise HTTPException(404, "No such season")
    run = items.current_run(s, item.id)  # type: ignore[arg-type]
    if not run:
        raise HTTPException(422, "Start watching the show first")
    rated = {k: v for k, v in (run.season_ratings or {}).items() if k != str(number)}
    run.season_ratings = rated | ({str(number): body.rating} if body.rating is not None else {})  # a new dict, so it saves
    run.rating = run.show_rating or _season_average(run)  # the show's score is its seasons' average unless scored whole
    run.updated_at = datetime.now(UTC)
    s.add(Event(item_id=item.id, run_id=run.id, kind="rating", payload={"season": number, "rating": body.rating}))  # type: ignore[arg-type]
    s.add(run)
    s.commit()
    return _detail(s, item)


class FeedbackIn(BaseModel):
    like: bool


@router.post("/items/{item_id}/feedback")
def feedback(item_id: int, body: FeedbackIn, s: Session = Depends(get_session)):
    """'More like this' on a suggestion (and undoing it). The next recompute learns from it."""
    item = _item(s, item_id)
    fb = s.get(MediaFeedback, item.id)
    if body.like and not fb:
        s.add(MediaFeedback(item_id=item.id))  # type: ignore[arg-type]
    elif not body.like and fb:
        s.delete(fb)
    s.commit()
    return {"liked": body.like}


class SeenIn(BaseModel):
    rating: float | None = Field(default=None, gt=0, le=10)


@router.post("/items/{item_id}/seen")
async def seen(item_id: int, body: SeenIn, s: Session = Depends(get_session)):
    """'Seen it, rate it' from suggestions: finished some time ago (date unknown), with the rating if given.
    A show is marked watched in full; a book finished; a game beaten (an endless one: playing)."""
    item = _item(s, item_id)
    if item.details.get("light"):
        item = await items.refresh(s, item)
    if item.kind == "show":
        shows.add_history(s, item, None, None, None, "unknown", body.rating)
        return _detail(s, item)
    _finished_run(s, item, None, None, "unknown", body.rating)
    return _detail(s, item)


def _finished_run(s: Session, item: Item, started: date | None, finished: date | None, precision: str,
                  rating: float | None, variant: dict | None = None) -> Run:
    """A book read (or game beaten) some time ago, as a new run with its dates. A book with a page count counts
    every page as read."""
    run = items.new_run(s, item, date_precision=precision, rating=rating, variant=variant or {})
    done = "finished" if item.kind == "book" else "playing" if item.endless else "beaten"
    transition(s, run, item.kind, done, endless=item.endless)
    run.started_on = normalize(started, precision) if started else None
    run.finished_on = normalize(finished or started or date.min, precision) if done != "playing" else None
    if item.kind == "book" and (pages := item.details.get("pages")):
        run.progress = {"unit": "page", "current": pages, "total": pages}
    s.add(run)
    s.commit()
    return run


class HistoryIn(BaseModel):
    upto_season: int | None = None  # None: the whole show
    started_on: date | None = None
    finished_on: date | None = None
    date_precision: Precision = "day"
    rating: float | None = Field(default=None, gt=0, le=10)
    on_air_dates: bool = False  # each episode watched on the day it aired
    variant: dict | None = None  # books: {"format": ...}


@router.post("/items/{item_id}/history")
async def add_history(item_id: int, body: HistoryIn, s: Session = Depends(get_session)):
    """'I watched this a long time ago': the whole show, or up to a season, without ticking every episode.
    A book or game: one finished run with its dates."""
    item = _item(s, item_id)
    if item.details.get("light"):
        item = await items.refresh(s, item)
    if item.kind != "show":
        if body.finished_on and body.started_on and body.finished_on < body.started_on:
            raise HTTPException(422, "The finish date is before the start")
        _finished_run(s, item, body.started_on, body.finished_on, body.date_precision, body.rating, body.variant)
        return _detail(s, item)
    shows.add_history(s, item, body.upto_season, body.started_on, body.finished_on, body.date_precision, body.rating, body.on_air_dates)
    return _detail(s, item)


# ---- backlog planner ----

MIN_PER_PAGE = 1.5  # ponytail: a flat reading pace; learn it from progress events if estimates feel off


def _hours_left(item: Item, run: Run | None) -> float | None:
    if item.kind == "game":
        return games.time_left(item, run)
    pages = item.details.get("pages")
    if not pages:
        return None
    done = (run.progress.get("current") or 0) if run and run.progress.get("unit", "page") == "page" else 0
    return round(max(pages - done, 0) * MIN_PER_PAGE / 60, 1)


@router.get("/backlog")
def backlog(s: Session = Depends(get_session)):
    """Backlog books and games (whichever are enabled), shortest estimated time left first."""
    from ..flags import enabled

    kinds = [k for k, f in (("book", "media.books"), ("game", "media.games")) if enabled(s, f)]
    if not kinds:
        raise HTTPException(404, "Not found")
    rows = s.exec(select(Item, LibraryEntry).join(LibraryEntry, col(LibraryEntry.item_id) == col(Item.id))
                  .where(col(Item.kind).in_(kinds), LibraryEntry.shelf == "backlog")).all()
    out = [{**items.card(s, i, e), "hours_left": _hours_left(i, items.current_run(s, i.id))} for i, e in rows]  # type: ignore[arg-type]
    out.sort(key=lambda c: (c["hours_left"] is None, c["hours_left"] or 0))
    return out
