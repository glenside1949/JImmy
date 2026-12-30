"""Jimmy's own database (Postgres on Render, SQLite in tests).

`events` is the permanent, append-only history: nothing in Jimmy's code ever
updates or deletes a row there, and on Postgres a trigger refuses it too.
The other tables are Jimmy's working memory (what he asked whom, which
reminders already went out).
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine

from .util import utcnow

metadata = MetaData()

events = Table(
    "events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("kind", String(64), nullable=False, index=True),
    Column("car_id", String(64), index=True),
    Column("step_id", String(64), index=True),
    Column("person", String(200), index=True),
    Column("channel", String(16)),
    Column("actor", String(200)),  # who or what made the change: jimmy, vendor name, grok...
    Column("data", JSON),
)

messages = Table(
    "messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("direction", String(8), nullable=False),  # out / in
    Column("channel", String(8), nullable=False),  # sms / email
    Column("person", String(200), index=True),
    Column("intended_to", String(200)),  # real address
    Column("actual_to", String(200)),  # where it really went (Marc in test mode)
    Column("from_addr", String(200)),
    Column("subject", String(300)),
    Column("body", Text),
    Column("status", String(32)),
    Column("provider_id", String(100)),
    Column("car_ids", JSON),
    Column("step_ids", JSON),
)

sent_keys = Table(
    "sent_keys",
    metadata,
    Column("key", String(300), primary_key=True),
    Column("ts", DateTime(timezone=True), nullable=False),
)

asks = Table(
    "asks",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("person", String(200), index=True),
    Column("kind", String(32)),  # checkin, late, invoice, schedule, call_vendor, decision
    Column("car_id", String(64)),
    Column("step_id", String(64)),
    Column("question", Text),
    Column("status", String(16), index=True),  # open / answered / closed
    Column("closed_ts", DateTime(timezone=True)),
)

contact_state = Table(
    "contact_state",
    metadata,
    Column("person", String(200), primary_key=True),
    Column("first_unanswered_ts", DateTime(timezone=True)),
    Column("last_out_ts", DateTime(timezone=True)),
    Column("last_reply_ts", DateTime(timezone=True)),
    Column("other_channel_ts", DateTime(timezone=True)),
    Column("status", String(32)),  # Active / No Response
    Column("opted_out", Integer, default=0),
)

transport_jobs = Table(
    "transport_jobs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("step_id", String(64)),
    Column("kind", String(32)),  # vendor_pickup, to_vendor, auction_run
    Column("from_loc", String(200)),
    Column("to_loc", String(200)),
    Column("due", String(10)),  # YYYY-MM-DD the move should happen by
    Column("status", String(16), index=True),  # open, picked_up, delivered, cancelled
    Column("driver", String(200)),
    Column("picked_up_ts", DateTime(timezone=True)),
    Column("delivered_ts", DateTime(timezone=True)),
)

photos = Table(
    "photos",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("step_id", String(64), index=True),
    Column("phase", String(8)),  # before / after
    Column("storage_key", String(400)),
    Column("content_type", String(64)),
    Column("size", Integer),
    Column("from_person", String(200)),
)

estimates = Table(
    "estimates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),  # also the reply code (Y12)
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("car_id", String(64), index=True),
    Column("step_id", String(64), index=True),
    Column("vendor", String(200)),
    Column("amount", JSON),  # number
    Column("description", Text),
    Column("kind", String(16)),  # original / supplement / second_quote
    Column("second_quote_of", Integer),
    Column("file_key", String(400)),
    Column("book", JSON),
    Column("status", String(24), index=True),  # received, second_quote, pending, approved, declined, call, superseded, no_answer
    Column("tier", String(16)),
    Column("approver", String(200)),
    Column("asked_ts", DateTime(timezone=True)),  # last time it was sent or listed for the approver
    Column("nudged_ts", DateTime(timezone=True)),
    Column("ready_ts", DateTime(timezone=True)),  # first put up for approval; never reset (approval wait)
    Column("shown_ts", DateTime(timezone=True)),  # current approver first got it; the 2-hour clock starts here
    Column("escalations", Integer, default=0),
    Column("decided_by", String(200)),
    Column("decided_ts", DateTime(timezone=True)),
    Column("reason_log", JSON),
)

kv = Table(
    "kv",
    metadata,
    Column("key", String(100), primary_key=True),
    Column("value", Text),
)

_APPEND_ONLY_PG = """
CREATE OR REPLACE FUNCTION events_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'events is append-only';
END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS events_no_change ON events;
CREATE TRIGGER events_no_change BEFORE UPDATE OR DELETE ON events
  FOR EACH ROW EXECUTE FUNCTION events_append_only();
"""

_APPEND_ONLY_SQLITE = [
    "CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events "
    "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;",
    "CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events "
    "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;",
]


def _row(r: Any) -> dict:
    """Row to dict; SQLite drops time zones, so put UTC back."""
    from datetime import timezone

    d = dict(r._mapping)
    for k, v in d.items():
        if isinstance(v, datetime) and v.tzinfo is None:
            d[k] = v.replace(tzinfo=timezone.utc)
    return d


def _json_default(o: Any):
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return str(o)


def _clean(data: Any) -> Any:
    return json.loads(json.dumps(data, default=_json_default)) if data is not None else None


KIND_AFTER = 4     # a page asking for this many entries of one kind gets the whole kind at once
KIND_MOST = 2000   # ... unless there are more than this


class DB:
    def __init__(self, url: str):
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        self.engine: Engine = create_engine(url, future=True, pool_pre_ping=True)
        self._settings: tuple[float, dict[str, str]] | None = None  # every "setting:" entry, web service only
        self._settings_gen = 0
        self.settings_seconds = 0.0  # 0 = always read (hourly run, tests); keep_settings() turns it on
        self.clock = utcnow  # Jimmy replaces this with his own clock

        @event.listens_for(self.engine, "before_cursor_execute")
        def _wrote(conn, cursor, statement, params, context, many):  # noqa: ANN001, ANN202
            # a page keeps its reads while it is drawn (speed.memo); any write starts them over
            if not statement.lstrip()[:6].upper().startswith(("SELECT", "PRAGMA")):
                from .speed import forget
                forget()
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def _fk(dbapi_conn, _):  # noqa: ANN001
                dbapi_conn.execute("PRAGMA journal_mode=WAL")

    def create_all(self) -> None:
        from . import accrual, arbintel, arbitration, askjimmy, automail, billcom, bills, carmoney, carreports, costreview, costs, crdrop, dealjacket, help, inbox, inspections, inventory, learn, mhlink, mhmail, mhsheet, mirror, oldfiles, profitplan, salearb, salesreport, statements, teamasks, titles, walkaround, walkyt, watchstats, youtube  # noqa: F401  (registers every table; a module with its own Table must be listed here, see tests/test_tables.py)
        from . import carbook, carstatus  # noqa: F401  (inv_records..., sold_followups)
        metadata.create_all(self.engine)
        self._add_new_columns()
        askjimmy.ensure_views(self.engine)
        with self.engine.begin() as c:
            if self.engine.dialect.name == "postgresql":
                c.exec_driver_sql(_APPEND_ONLY_PG)
            elif self.engine.dialect.name == "sqlite":
                for s in _APPEND_ONLY_SQLITE:
                    c.exec_driver_sql(s)

    def _add_new_columns(self) -> None:
        """create_all never changes a table that exists. When a new field is added
        (say a new column on cars_current), add it here so old databases keep working."""
        from sqlalchemy import inspect
        insp = inspect(self.engine)
        have_tables = set(insp.get_table_names())
        with self.engine.begin() as c:
            for t in metadata.sorted_tables:
                if t.name not in have_tables:
                    continue
                have = {col["name"] for col in insp.get_columns(t.name)}
                for col in t.columns:
                    if col.name not in have and not col.primary_key:
                        typ = col.type.compile(dialect=self.engine.dialect)
                        c.exec_driver_sql(f'ALTER TABLE {t.name} ADD COLUMN "{col.name}" {typ}')

    # ---- events (append only) -------------------------------------------
    def log(
        self,
        kind: str,
        /,
        *,
        car_id: str | None = None,
        step_id: str | None = None,
        person: str | None = None,
        channel: str | None = None,
        actor: str = "jimmy",
        ts: datetime | None = None,
        **data: Any,
    ) -> None:
        with self.engine.begin() as c:
            c.execute(
                insert(events).values(
                    ts=ts or self.clock(),
                    kind=kind,
                    car_id=car_id,
                    step_id=step_id,
                    person=person,
                    channel=channel,
                    actor=actor,
                    data=_clean(data),
                )
            )

    def events(self, kind: str | None = None, since: datetime | None = None, *, kinds: Iterable[str] | None = None,
               kind_prefix: str | None = None, not_kinds: Iterable[str] | None = None, last: int | None = None,
               **where: Any) -> list[dict]:
        """Logged events, oldest first. kinds / kind_prefix / not_kinds pick kinds in the database (so a page
        doesn't read every page view of the last 30 days to show a few sign-ins); last keeps only the newest N."""
        q = select(events).order_by(events.c.id.desc() if last else events.c.id)
        if kind:
            q = q.where(events.c.kind == kind)
        if kinds is not None or kind_prefix:
            from sqlalchemy import or_
            ors = []
            if kinds is not None:
                ors.append(events.c.kind.in_(list(kinds)))
            if kind_prefix:
                ors.append(events.c.kind.startswith(kind_prefix, autoescape=True))
            q = q.where(or_(*ors))
        if not_kinds:
            q = q.where(events.c.kind.not_in(list(not_kinds)))
        if last:
            q = q.limit(last)
        if since:
            q = q.where(events.c.ts >= since)
        for k, v in where.items():
            q = q.where(getattr(events.c, k) == v)
        with self.engine.connect() as c:
            out = [_row(r) for r in c.execute(q)]
        return out[::-1] if last else out

    def events_after_id(self, last_id: int) -> Iterable[dict]:
        with self.engine.connect() as c:
            for r in c.execute(select(events).where(events.c.id > last_id).order_by(events.c.id)):
                yield _row(r)

    # ---- messages ---------------------------------------------------------
    def add_message(self, **vals: Any) -> int:
        vals.setdefault("ts", self.clock())
        for k in ("car_ids", "step_ids"):
            if k in vals:
                vals[k] = _clean(vals[k])
        with self.engine.begin() as c:
            return c.execute(insert(messages).values(**vals)).inserted_primary_key[0]

    def messages(self, direction: str | None = None, car_id: str | None = None, person: str | None = None, *,
                 since: datetime | None = None) -> list[dict]:
        """car_id: only messages that may be about this car (the caller still checks car_ids),
        so a car page doesn't read every text Jimmy ever sent. person: only this person's.
        since: only messages from then on (the owner week numbers read one week, not every text)."""
        q = select(messages).order_by(messages.c.id)
        if direction:
            q = q.where(messages.c.direction == direction)
        if since:
            q = q.where(messages.c.ts >= since)
        if person:
            q = q.where(messages.c.person == person)
        if car_id:
            from sqlalchemy import String, cast
            q = q.where(cast(messages.c.car_ids, String).contains(f'"{car_id}"', autoescape=True))
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    # ---- idempotency keys -------------------------------------------------
    def already_sent(self, key: str) -> bool:
        with self.engine.connect() as c:
            return c.execute(select(sent_keys.c.key).where(sent_keys.c.key == key)).first() is not None

    def sent_keys(self, prefix: str, suffix: str = "") -> set[str]:
        """Every sent key that starts with prefix and ends with suffix, in one query."""
        q = select(sent_keys.c.key).where(sent_keys.c.key.startswith(prefix, autoescape=True))
        if suffix:
            q = q.where(sent_keys.c.key.endswith(suffix, autoescape=True))
        with self.engine.connect() as c:
            return {r[0] for r in c.execute(q)}

    def contacts(self) -> dict[str, dict]:
        """Every person's contact state, by name, in one query."""
        with self.engine.connect() as c:
            return {r.person: _row(r) for r in c.execute(select(contact_state))}

    def mark_sent(self, key: str) -> None:
        if self.already_sent(key):
            return
        with self.engine.begin() as c:
            c.execute(insert(sent_keys).values(key=key, ts=self.clock()))

    # ---- asks -------------------------------------------------------------
    def open_ask(self, person: str, kind: str, car_id: str | None, step_id: str | None, question: str,
                 ts: datetime | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(
                insert(asks).values(
                    ts=ts or self.clock(), person=person, kind=kind, car_id=car_id, step_id=step_id,
                    question=question, status="open",
                )
            )

    def open_asks(self, person: str | None = None) -> list[dict]:
        q = select(asks).where(asks.c.status == "open").order_by(asks.c.id)
        if person:
            q = q.where(asks.c.person == person)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    def close_asks(self, person: str, step_id: str | None = None, status: str = "answered") -> None:
        q = update(asks).where(asks.c.person == person, asks.c.status == "open")
        if step_id:
            q = q.where(asks.c.step_id == step_id)
        with self.engine.begin() as c:
            c.execute(q.values(status=status, closed_ts=self.clock()))

    # ---- contact state ----------------------------------------------------
    def contact(self, person: str) -> dict:
        with self.engine.connect() as c:
            r = c.execute(select(contact_state).where(contact_state.c.person == person)).first()
        return _row(r) if r else {"person": person, "status": "Active", "opted_out": 0}

    def set_contact(self, person: str, **vals: Any) -> None:
        with self.engine.begin() as c:
            exists = c.execute(select(contact_state.c.person).where(contact_state.c.person == person)).first()
            if exists:
                c.execute(update(contact_state).where(contact_state.c.person == person).values(**vals))
            else:
                vals.setdefault("status", "Active")
                vals.setdefault("opted_out", 0)
                c.execute(insert(contact_state).values(person=person, **vals))

    def all_contacts(self) -> list[dict]:
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(select(contact_state))]

    # ---- kv ---------------------------------------------------------------
    def keep_settings(self, seconds: float = 5.0) -> None:
        """Web service: read every "setting:" entry in one go and use it for a few seconds. Each request
        starts by applying about 60 owner settings (readonly.load); one database trip each made every
        screen slow once the whole team was on Jimmy (Marc, Dec 22). put() drops the copy, so a change
        made here shows at once."""
        self.settings_seconds = seconds

    def settings_kept(self) -> bool:
        """The settings are in memory, so reading them makes no database trip."""
        s = self._settings
        return bool(self.settings_seconds) and s is not None and time.monotonic() - s[0] < self.settings_seconds

    def _all_settings(self) -> dict[str, str]:
        s = self._settings
        if s is not None and time.monotonic() - s[0] < self.settings_seconds:
            return s[1]
        gen = self._settings_gen
        got = self.get_prefix("setting:")
        if gen == self._settings_gen:  # nothing was saved meanwhile
            self._settings = (time.monotonic(), got)
        return got

    def _drop_settings(self) -> None:
        self._settings_gen += 1
        self._settings = None

    def get(self, key: str, default: str | None = None) -> str | None:
        if self.settings_seconds and key.startswith("setting:"):
            return self._all_settings().get(key, default)
        from .speed import active, memo
        if active():  # drawing a page: the same entry is read once, not once per car
            v = memo(("kv", key), lambda: self._get_near(key))
            return default if v is None else v[0]
        v = self._get(key)
        return default if v is None else v[0]

    def _get_near(self, key: str) -> tuple | None:
        """Drawing a page: when it asks for a fourth entry of one kind ("welcome:Ann", "welcome:Bob" ...),
        read that kind in one go instead of one trip per person or vendor."""
        from .speed import memo
        kind, sep, _ = key.partition(":")
        if not sep:
            return self._get(key)
        seen = memo(("kv asked", kind), lambda: {"n": 0, "all": None})
        seen["n"] += 1
        if seen["n"] == KIND_AFTER:
            with self.engine.connect() as c:
                got = c.execute(select(kv.c.key, kv.c.value).where(kv.c.key.startswith(kind + ":", autoescape=True))
                                .limit(KIND_MOST + 1)).all()
            if len(got) <= KIND_MOST:  # a kind with thousands of entries stays one at a time
                seen["all"] = {k: (v,) for k, v in got}
        return self._get(key) if seen["all"] is None else seen["all"].get(key)

    def _get(self, key: str) -> tuple | None:
        with self.engine.connect() as c:
            r = c.execute(select(kv.c.value).where(kv.c.key == key)).first()
        return tuple(r) if r else None

    def get_prefix(self, prefix: str) -> dict[str, str]:
        """Every kv entry whose key starts with prefix, in one query (once per page while one is drawn)."""
        from .speed import memo
        return dict(memo(("kv prefix", prefix), lambda: self._get_prefix(prefix)))

    def _get_prefix(self, prefix: str) -> dict[str, str]:
        with self.engine.connect() as c:
            return {r[0]: r[1] for r in c.execute(select(kv.c.key, kv.c.value).where(kv.c.key.startswith(prefix)))}

    def put(self, key: str, value: str) -> None:
        try:
            with self.engine.begin() as c:
                if c.execute(select(kv.c.key).where(kv.c.key == key)).first():
                    c.execute(update(kv).where(kv.c.key == key).values(value=value))
                else:
                    c.execute(insert(kv).values(key=key, value=value))
        finally:
            if key.startswith("setting:"):  # after the save is in the database, so the next read has it
                self._drop_settings()

    def ping(self) -> bool:
        with self.engine.connect() as c:
            c.execute(text("SELECT 1"))
        return True

    # ---- queued messages (written outside business hours) ---------------
    def queue_message(self, **vals: Any) -> None:
        self.add_message(direction="queued", status="queued", **vals)

    def queued(self) -> list[dict]:
        with self.engine.connect() as c:
            q = select(messages).where(messages.c.direction == "queued", messages.c.status == "queued")
            return [_row(r) for r in c.execute(q.order_by(messages.c.id))]

    def mark_flushed(self, msg_id: int) -> None:
        with self.engine.begin() as c:
            c.execute(update(messages).where(messages.c.id == msg_id).values(status="flushed"))

    def held(self) -> list[dict]:
        with self.engine.connect() as c:
            q = select(messages).where(messages.c.direction == "held", messages.c.status.in_(("held", "held_ask", "held_seen")))
            rows = [_row(r) for r in c.execute(q.order_by(messages.c.id))]
        for r in rows:
            r["_seen"] = r["status"] == "held_seen"
        return rows

    def mark_digested(self, ids: list[int]) -> None:
        """Mentioned in a digest text; stays on the person's page until cleared."""
        if not ids:
            return
        with self.engine.begin() as c:
            c.execute(update(messages).where(messages.c.id.in_(ids), messages.c.status == "held")
                      .values(status="held_seen"))
            c.execute(update(messages).where(messages.c.id.in_(ids), messages.c.status == "held_ask")
                      .values(status="held_seen"))

    def release(self, ids: list[int]) -> None:
        if not ids:
            return
        with self.engine.begin() as c:
            c.execute(update(messages).where(messages.c.id.in_(ids)).values(status="released"))

    # ---- photos -------------------------------------------------------------
    def add_photo(self, **vals: Any) -> int:
        vals.setdefault("ts", self.clock())
        with self.engine.begin() as c:
            return c.execute(insert(photos).values(**vals)).inserted_primary_key[0]

    def photos(self, car_id: str | None = None, step_id: str | None = None, phase: str | None = None) -> list[dict]:
        q = select(photos).order_by(photos.c.id)
        if phase:
            q = q.where(photos.c.phase == phase)
        if car_id:
            q = q.where(photos.c.car_id == car_id)
        if step_id:
            q = q.where(photos.c.step_id == step_id)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    # ---- estimates ----------------------------------------------------------
    def add_estimate(self, **vals: Any) -> int:
        vals.setdefault("ts", self.clock())
        vals.setdefault("escalations", 0)
        with self.engine.begin() as c:
            return c.execute(insert(estimates).values(**vals)).inserted_primary_key[0]

    def estimate(self, est_id: int) -> dict | None:
        """One estimate. A page that asks for many (every to-do about one) reads them all once."""
        from . import speed
        if not speed.active():
            return next(iter(self.estimates(id=[est_id])), None)
        e = speed.memo("estimates_by_id", lambda: {x["id"]: x for x in self.estimates()}).get(est_id)
        return dict(e) if e else None

    def estimates(self, **where: Any) -> list[dict]:
        q = select(estimates).order_by(estimates.c.id)
        for k, v in where.items():
            col = getattr(estimates.c, k)
            q = q.where(col.in_(v) if isinstance(v, (list, tuple)) else col == v)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    def update_estimate(self, est_id: int, **vals: Any) -> None:
        with self.engine.begin() as c:
            c.execute(update(estimates).where(estimates.c.id == est_id).values(**vals))

    # ---- transport jobs ----------------------------------------------------
    def add_job(self, **vals: Any) -> int:
        vals.setdefault("ts", self.clock())
        vals.setdefault("status", "open")
        with self.engine.begin() as c:
            return c.execute(insert(transport_jobs).values(**vals)).inserted_primary_key[0]

    def jobs(self, status: str | tuple[str, ...] | None = ("open", "picked_up"), car_id: str | None = None) -> list[dict]:
        q = select(transport_jobs).order_by(transport_jobs.c.id)
        if status:
            st = (status,) if isinstance(status, str) else status
            q = q.where(transport_jobs.c.status.in_(st))
        if car_id:
            q = q.where(transport_jobs.c.car_id == car_id)
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(q)]

    def update_job(self, job_id: int, **vals: Any) -> None:
        with self.engine.begin() as c:
            c.execute(update(transport_jobs).where(transport_jobs.c.id == job_id).values(**vals))
