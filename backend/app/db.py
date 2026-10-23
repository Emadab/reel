import json
from collections.abc import Iterator

from sqlalchemy import event, inspect
from sqlmodel import Session, SQLModel, create_engine, select

from .config import settings
from . import models_media  # noqa: F401  (registers the media tables with migrate())
from .models import Setting


def make_engine():
    eng = create_engine(f"sqlite:///{settings.db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")

    return eng


engine = make_engine()


def migrate() -> None:
    """Create missing tables, then add any column a model has that its table lacks. Idempotent, never drops.
    An existing database is snapshotted first whenever the schema is about to change."""
    have = inspect(engine)
    tables = set(have.get_table_names())
    if "movie" in tables and any(
        t.name not in tables or {c.name for c in t.columns} - {c["name"] for c in have.get_columns(t.name)}
        for t in SQLModel.metadata.sorted_tables
    ):
        from .backup import snapshot

        snapshot("pre-migration")
    SQLModel.metadata.create_all(engine)
    have = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            existing = {c["name"] for c in have.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    ddl = col.type.compile(engine.dialect)
                    conn.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}')
        # ratings moved from 0.5–5 stars to a 0–10 scale (once per database, including restored backups)
        if conn.exec_driver_sql("SELECT 1 FROM setting WHERE key = 'rating_scale'").first() is None:
            conn.exec_driver_sql("UPDATE watch SET rating = rating * 2 WHERE rating IS NOT NULL")
            conn.exec_driver_sql("INSERT INTO setting (key, value) VALUES ('rating_scale', '10')")
        # "sandbox" used to mark a game endless (GTA V): clear the flag where that tag was the only reason (once)
        if conn.exec_driver_sql("SELECT 1 FROM setting WHERE key = 'endless_sandbox'").first() is None:
            for item_id, tags, genres in conn.exec_driver_sql("SELECT id, tags, genres FROM item WHERE kind = 'game' AND endless = 1").all():
                names = {x.lower() for x in json.loads(tags or "[]") + json.loads(genres or "[]")}
                if "sandbox" in names and not names & {"mmo", "mmorpg", "massively multiplayer", "live service", "endless", "open-ended"}:
                    conn.exec_driver_sql("UPDATE item SET endless = 0 WHERE id = ?", (item_id,))
            conn.exec_driver_sql("INSERT INTO setting (key, value) VALUES ('endless_sandbox', '1')")
    # completed shows flip-flopped through caught_up on every re-derive, resetting their finish dates (once)
    with Session(engine) as s:
        if s.get(Setting, "show_flipflop_repair") is None:
            if s.exec(select(models_media.Event).limit(1)).first():
                from .backup import snapshot
                from .shows import repair_flipflops

                snapshot("pre-repair")
                repair_flipflops(s)
            s.add(Setting(key="show_flipflop_repair", value="1"))
            s.commit()
        # season ratings arrived: every rated time through a show starts with its rating on each season (once)
        if s.get(Setting, "season_ratings_backfill") is None:
            regular: dict[int, list[int]] = {}
            for se in s.exec(select(models_media.Season).where(models_media.Season.number > 0)):
                regular.setdefault(se.item_id, []).append(se.number)
            runs = s.exec(select(models_media.Run).join(models_media.Item).where(
                models_media.Item.kind == "show", models_media.Run.rating.is_not(None)))  # type: ignore[union-attr]
            for run in runs:
                if not run.season_ratings and regular.get(run.item_id):
                    run.season_ratings = {str(n): run.rating for n in sorted(regular[run.item_id])}
                    s.add(run)
            s.add(Setting(key="season_ratings_backfill", value="1"))
            s.commit()
        # streaming drops were stored at the noon UTC TVmaze fills in, so they reached Up next late: re-read the
        # cached TVmaze episode lists and move them to the start of their day (once)
        if s.get(Setting, "streaming_airstamps") is None:
            from .providers.tvmaze import airstamp

            cached = select(models_media.HttpCache).where(models_media.HttpCache.url.like("%api.tvmaze.com/shows/%/episodes%"))  # type: ignore[attr-defined]
            stamps = {str(e["id"]): airstamp(e) for row in s.exec(cached) for e in json.loads(row.body) or []}
            for ep in s.exec(select(models_media.Episode)):
                if (stamp := stamps.get(ep.provider_ids.get("tvmaze", ""))) and stamp.replace(tzinfo=None) != ep.airstamp_utc:
                    ep.airstamp_utc = stamp
                    s.add(ep)
            s.add(Setting(key="streaming_airstamps", value="1"))
            s.commit()


def reconnect() -> None:
    """After a restore swaps the database file."""
    global engine
    engine.dispose()
    engine = make_engine()
    migrate()


def get_session() -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def get_setting(s: Session, key: str, default: str | None = None) -> str | None:
    row = s.get(Setting, key)
    return row.value if row else default


def put_setting(s: Session, key: str, value: str) -> None:
    row = s.get(Setting, key) or Setting(key=key, value=value)
    row.value = value
    s.add(row)
    s.commit()


def all_settings(s: Session) -> dict[str, str]:
    return {r.key: r.value for r in s.exec(select(Setting))}
