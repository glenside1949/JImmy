"""Who isn't using Jimmy (Marc, Dec 22: "for the vendor and internal team scorecard please show people not using
the system"). One card near the top of Reports > Team scorecard (our people) and Reports > Vendor scorecard (vendors).

Using Jimmy = opened their list or a page, tapped something, signed in to the dashboard, or texted or emailed Jimmy
in the last LATELY working days. Signing the text consent or the vendor agreement is only signing up, so it doesn't
count as using; it's shown in small print. A look at a vendor's screens with View as vendor never counts.

Everyone else active on the lists falls in one of these, in this order on the card:
  Never used it            work is waiting on them and Jimmy has no sign of them, ever
  Not lately               work is waiting on them; they used it before
  Jimmy can't reach them   work is waiting, but there's no way to send it: no mobile or email, texted STOP or no signed
                           text consent (with no email either), or left off the pilot list; the last message failed; or,
                           for a vendor who never used it, Jimmy never sent them anything
  Uses it, skips steps     vendors only (Marc, Dec 31): they used it lately, but not for every one of the four things he
                           wants on a job: has the car, estimate, done, invoice (foursteps.py)
  Nothing to do right now  no open work, or somebody is covering for them: folded away, not a problem

Waiting on them = the items on their own Jimmy list that need doing (for-your-information items don't count).
Vendors never see this card.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, func, or_, select

from . import foursteps
from .db import _row, events, messages
from .util import add_business_days, fmt_date, local, norm_phone

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

LATELY = 2  # working days
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
NEVER, STALE, SKIP, CANT, IDLE = "never", "stale", "skip", "cant", "idle"
LABEL = {NEVER: "Never used it", STALE: "Not lately", SKIP: "Uses it, skips steps", CANT: "Jimmy can't reach them"}
# the person the event is about is the one who did it (most kinds put that in actor)
BY_PERSON = ("page_opened", "page_action", "reply_from", "bill_received", "car_search", "dash_view", "dash_signin", "inspection_saved")
SIGNUP = ("consent_signed", "agreement_signed", "consent_page_viewed", "coi_added")


@dataclass
class Row:
    person: "Person"
    group: str
    last: datetime | None = None
    signed_up: datetime | None = None
    messaged: datetime | None = None  # the last message that really went to them
    why: str = ""  # why Jimmy can't reach them, or who's covering
    tasks: list[str] = field(default_factory=list)
    four: dict[str, foursteps.Thing] | None = None  # vendors: has the car, estimate, done, invoice


def _latest(j: "Jimmy", names: list[str]) -> tuple[dict[str, datetime], dict[str, datetime], dict[str, datetime]]:
    """Per person: last use, last sign-up step, last message sent to them. Three grouped reads, whoever is asked about."""
    e, m = events.c, messages.c

    def got(col: Any, when: Any, *conds: Any) -> dict[str, datetime]:
        with j.db.engine.connect() as c:
            return {r["who"]: r["ts"] for r in map(_row, c.execute(
                select(col.label("who"), func.max(when).label("ts")).where(col.in_(names), *conds).group_by(col)))}
    used = got(e.actor, e.ts, e.kind.not_in(SIGNUP))
    for who, ts in got(e.person, e.ts, e.kind.in_(BY_PERSON)).items():
        used[who] = max(ts, used.get(who, ts))
    signed = got(e.person, e.ts, e.kind.in_(SIGNUP))
    sent = got(m.person, m.ts, and_(m.direction == "out", m.status == "sent", or_(m.actual_to == m.intended_to,
                                                                                m.intended_to.is_(None))))
    return used, signed, sent


def unreachable(j: "Jimmy", p: "Person", contacts: dict[str, dict]) -> str:
    """Why nothing Jimmy sends gets to this person, or ''."""
    phone, email = norm_phone(p.mobile or "") or "", (p.email or "").strip()
    if not phone and not email:
        return "No mobile or email on file"
    stop = any((contacts.get(k) or {}).get("opted_out") for k in (p.name, phone) if k)
    texts = bool(phone) and p.opted_in and not stop
    if not texts and not email:
        return "Texted STOP, and no email on file" if stop else "Hasn't signed text consent, and no email on file"
    if not j.cfg.test_mode and j.cfg.allow_list:
        ok = {norm_phone(x) or x.lower() for x in j.cfg.allow_list}
        if not (texts and phone in ok) and not email.lower() in ok:
            return "Not on the pilot list"
    return ""


def collect(j: "Jimmy", snap: "Snapshot", kind: str) -> tuple[list[Row], int]:
    """(everyone not using Jimmy, how many are). kind: team or vendor."""
    from . import cover, todo
    people = [p for p in (snap.team if kind == "team" else snap.vendors) if p.contact_status != "Inactive" and p.name]
    if not people:
        return [], 0
    used, signed, sent = _latest(j, [p.name for p in people])
    contacts = j.db.contacts()
    since = add_business_days(j.cfg, j.today(), -LATELY)
    four = foursteps.collect(j, snap, people) if kind == "vendor" else {}
    bad = foursteps.failed(j, [p.name for p in people])
    out: list[Row] = []
    using = 0
    for p in people:
        last = used.get(p.name)
        lately = bool(last and local(j.cfg, last).date() >= since)
        using += lately
        skipped = foursteps.missed(four.get(p.name))
        if lately and not skipped:
            continue
        r = Row(p, IDLE, last, signed.get(p.name), sent.get(p.name), four=four.get(p.name))
        r.why = "" if lately else unreachable(j, p, contacts)
        if not r.why and p.name in bad and bad[p.name][0] > max([t for t in (last, r.messaged) if t], default=EPOCH):
            r.why = f"The last {bad[p.name][1]} to them didn't go through"
        if not r.why and kind == "vendor" and not last and not r.messaged:
            r.why = "Jimmy hasn't sent them anything yet"
        r.tasks = [f"{t.group}: {t.title}" for t in todo.tasks_for(j, snap, p) if t.to_do and t.group != "Updates"
                   and any(a != "seen" for a, _ in t.actions or [("", "")])]
        stand = cover.stand_in(j, p.name) if kind == "team" else p.name
        if stand != p.name:
            r.why = f"Out: {stand} is covering"
        elif lately:
            r.group = SKIP
        elif r.tasks or skipped:
            r.group = CANT if r.why else STALE if last else NEVER
        out.append(r)
    order = [NEVER, STALE, SKIP, CANT, IDLE]
    out.sort(key=lambda r: (order.index(r.group), -foursteps.missed(r.four), -len(r.tasks), r.person.name.lower()))
    return out, using


def _day(j: "Jimmy", ts: datetime | None) -> str:
    return fmt_date(local(j.cfg, ts).date()) if ts else ""


def card(j: "Jimmy", snap: "Snapshot", kind: str) -> str:
    rows, using = collect(j, snap, kind)
    one, many = ("person", "people") if kind == "team" else ("vendor", "vendors")
    need = [r for r in rows if r.group != IDLE]
    idle = [r for r in rows if r.group == IDLE]

    def n(x: int) -> str:
        return f"{x} {one if x == 1 else many}"

    def last(r: Row) -> str:
        if r.last:
            return escape(_day(j, r.last))
        return "Never" + (f"<br><small>signed up {escape(_day(j, r.signed_up))}</small>" if r.signed_up else "")
    color = {NEVER: "#c62828", STALE: "#a15c00", SKIP: "#a15c00", CANT: "#555"}
    vendor = kind == "vendor"

    def thing(r: Row, k: str) -> str:
        t = (r.four or {}).get(k)
        if not t or not t.due:
            return "<td>-</td>"
        cars = ", ".join(escape(s) + (" (our team)" if ours else "") for s, ours in t.missed[:6])
        more = f" and {len(t.missed) - 6} more" if len(t.missed) > 6 else ""
        red = " style='color:#c62828'" if t.missed else ""
        return f"<td><b{red}>{t.did} of {t.due}</b>" + (f"<br><small>Missing: {cars}{more}</small>" if cars else "") + "</td>"
    body = "".join(
        f"<tr><td><b>{escape(r.person.name)}</b></td>"
        f"<td><b style='color:{color[r.group]};white-space:nowrap'>{LABEL[r.group]}</b>{'<br><small>' + escape(r.why) + '</small>' if r.why else ''}</td>"
        + ("".join(thing(r, k) for k in foursteps.THINGS) if vendor else "") +
        f"<td>{last(r)}</td><td>{len(r.tasks)}<br><small>{escape(r.tasks[0][:110]) if r.tasks else ''}{f' and {len(r.tasks) - 1} more' if len(r.tasks) > 1 else ''}</small></td>"
        f"<td>{escape(_day(j, r.messaged)) or 'None yet'}</td></tr>" for r in need)
    heads = "".join(f"<th>{k}</th>" for k in foursteps.THINGS) if vendor else ""
    skip = sum(r.group == SKIP for r in need)
    table = (f"<div class=tw><table><tr><th>{one.title()}</th><th>Status</th>{heads}<th>Last used Jimmy</th><th>Waiting on them</th>"
             f"<th>Last message to them</th></tr>{body}</table></div>" if need else
             f"<p><b>Every {one} with work waiting has used Jimmy lately.</b></p>")
    quiet = "".join(f"<li>{escape(r.person.name)}: " + escape("; ".join(x for x in (
        f"last used {_day(j, r.last)}" if r.last else "never used it", r.why) if x)) + "</li>" for r in idle)
    test = ("<p style='color:#a15c00'><b>Test mode is on:</b> nothing Jimmy sends reaches these people.</p>" if j.cfg.test_mode else
            "<p style='color:#a15c00'><b>Jimmy is read-only:</b> it isn't sending messages.</p>" if j.cfg.read_only else "")
    return (f"<div class=card id=notusing style='background:#fff;border-radius:12px;padding:16px;margin:12px 0'>"
            f"<h3 style='margin:0 0 6px'>Not using Jimmy: {len(need) - skip}{f' &middot; Skipping steps: {skip}' if skip else ''}</h3>"
            f"<p style='font-size:13px;color:#666'>{many.title()} with work waiting who haven't opened a page, tapped, texted or emailed "
            f"Jimmy in the last {LATELY} working days. {n(using)} used it in that time.</p>"
            + (f"<p style='font-size:13px;color:#666'><b>The four things on every job, last {foursteps.DAYS} days:</b> says they have the car, sends "
               f"an estimate, says it's done, sends the invoice. 1 of 3 = did it through Jimmy on 1 of the 3 jobs where it was due. "
               f"Our team = it came in, but one of us put it in. Jobs from before Jimmy first messaged a vendor don't count. "
               f"Jimmy can't see Bill.com payments, so check there for what a vendor is still owed.</p>" if vendor else "")
            + f"{test}{table}"
            + (f"<details style='margin-top:10px'><summary style='cursor:pointer;font-size:14px'>{n(len(idle))} not using it, with nothing to do "
               f"right now</summary><ul style='font-size:13px'>{quiet}</ul></details>" if idle else "") + "</div>")
