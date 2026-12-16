"""Vendor job statuses (Marc, Dec 16: "statuses for vendors, like dropped off,
in progress, waiting on something, finished ... best in class but simple").

One plain status per recon step, the same words everywhere: the vendor's page,
the recon board, the car page, texts, and (optionally) Kintone.

Vendors set only four, with one tap on their page or by text:

    Car here             the car is at their shop
    Working on it        work started (only once the estimate is approved)
    Waiting on parts     which part, and when it should arrive
    Waiting on Glenside  what for (keys, title, an answer...). The step's manager
                         is texted right away, again after 2 working hours, and
                         the escalation owner after 4.

"Finished" is the Done button they already have (completed photos), "Found more
work" sends an extra-work estimate (no overage without approval), and "Problem"
goes to the manager. Jimmy fills in the rest from what it already knows:
Scheduled, Needs estimate, Needs before photos, Waiting on approval, Finished,
Ready for pickup, Done.

Kintone's step_status drop-down is left alone (Not scheduled, Scheduled, At
vendor, Done, Problem), so nothing breaks there. The status is kept in Jimmy's
database; to see it in Kintone, add a Text field with code job_status to the
Recon Steps table and add job_status to JIMMY_KINTONE_STEP_FIELDS.

Every change is logged (event "job_status") with how long the step sat in the
previous status, so reports can show where the time goes (waiting on parts,
waiting on us...).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any

from .approvalwait import fmt_hours, working_hours
from .models import (AT_VENDOR, DONE, EST_APPROVED, EST_AWAITING, EST_PENDING, EST_PHOTOS, EST_SECOND, LOC_VENDOR,
                     NOT_SCHEDULED, PROBLEM, SCHEDULED, Car, Person, Snapshot, Step)
from .util import fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy

# what vendors tap
CAR_HERE = "Car here"
WORKING = "Working on it"
PARTS = "Waiting on parts"
GLENSIDE = "Waiting on Glenside"
TAPPED = (CAR_HERE, WORKING, PARTS, GLENSIDE)
KEYS = {"here": CAR_HERE, "working": WORKING, "parts": PARTS, "glenside": GLENSIDE}

# what Jimmy works out
NOT_SET = "Not scheduled"
SCHED = "Scheduled"
NEEDS_EST = "Needs estimate"
NEEDS_BEFORE = "Needs before photos"
APPROVAL = "Waiting on approval"
FINISHED = "Finished"
PICKUP = "Ready for pickup"
PROB = "Problem"
DONE_L = "Done"

# tag colour on the board and pages: "" gray, blu, grn, yel, red
TONE = {NOT_SET: "", SCHED: "", NEEDS_EST: "yel", NEEDS_BEFORE: "yel", APPROVAL: "yel", CAR_HERE: "blu",
        WORKING: "blu", PARTS: "yel", GLENSIDE: "red", FINISHED: "grn", PICKUP: "grn", PROB: "red", DONE_L: "grn"}

EVENT = "job_status"


@dataclass
class JobStatus:
    label: str
    since: datetime | None = None
    note: str = ""
    eta: date | None = None  # Waiting on parts: when the part should arrive

    @property
    def tone(self) -> str:
        return TONE.get(self.label, "")

    @property
    def waiting_on_us(self) -> bool:
        return self.label == GLENSIDE


def current(j: "Jimmy", car: Car | None, s: Step) -> JobStatus:
    """The one status to show for a step right now."""
    from . import approvals as A
    if s.status == DONE:
        at_vendor = bool(car and s.vendor and car.location_type == LOC_VENDOR and car.current_location == s.vendor)
        return JobStatus(PICKUP if at_vendor else DONE_L, car.location_since if at_vendor and car else None)
    if s.status == PROBLEM:
        mine = s.job_status == PROB
        return JobStatus(PROB, s.job_status_at if mine else None, s.job_status_note if mine else "")
    if s.done_reported:
        need = j.needs_photos(s) and not s.after_photos
        return JobStatus(FINISHED, None, "needs completed photos" if need else "")
    if s.status == NOT_SCHEDULED and not s.vendor:
        return JobStatus(NOT_SET)
    needs_est = A.needs_estimate(j, s)
    if needs_est and s.estimate_status in (EST_PENDING, EST_SECOND):
        return JobStatus(APPROVAL, None, "supplement" if s.approved_estimate else "")
    if needs_est and s.estimate_status == EST_PHOTOS:
        return JobStatus(NEEDS_BEFORE)
    if s.job_status in TAPPED and (not s.job_status_by or s.job_status_by == s.vendor):
        return JobStatus(s.job_status, s.job_status_at, s.job_status_note, s.job_status_eta)
    if needs_est and s.estimate_status in (EST_AWAITING, "") and s.status in (SCHEDULED, AT_VENDOR):
        return JobStatus(NEEDS_EST)
    if s.status == AT_VENDOR:
        return JobStatus(CAR_HERE, None)
    if s.status == NOT_SCHEDULED:
        return JobStatus(NOT_SET)
    return JobStatus(SCHED)


def age(j: "Jimmy", st: JobStatus) -> str:
    """'3 hrs' (waiting on us: working hours) or '2d' (everything else: calendar days)."""
    if not st.since:
        return ""
    if st.waiting_on_us:
        return fmt_hours(working_hours(j.cfg, st.since, j.now()))
    days = (local(j.cfg, j.now()).date() - local(j.cfg, st.since).date()).days
    return f"{days}d" if days else "today"


def tag(j: "Jimmy", st: JobStatus, with_age: bool = True) -> str:
    a = age(j, st) if with_age else ""
    return f"<span class='tg{' ' + st.tone if st.tone else ''}'>{escape(st.label)}{' · ' + a if a else ''}</span>"


def line(j: "Jimmy", st: JobStatus) -> str:
    """Plain words for a page: 'Waiting on parts since Tue 12/15 9:10 AM · left fender (part due Thu 12/17)'."""
    out = st.label
    if st.since:
        t = local(j.cfg, st.since)
        out += f" since {fmt_date(t.date())} {t:%I:%M %p}".replace(" 0", " ")
    if st.note:
        out += f" · {st.note}"
    if st.eta:
        out += f" (part due {fmt_date(st.eta)})"
    return out


# ---------------------------------------------------------------------------
def set_status(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, label: str, note: str = "",
               eta: date | None = None, via: str = "page", move: bool = True) -> str:
    """A vendor sets their status on a job. Returns the reply line."""
    from . import approvals as A
    note = " ".join((note or "").split())[:200]
    if label not in TAPPED:
        return "Unknown status."
    if s.status == DONE or s.done_reported:
        return f"{car.label}: this job is already marked done."
    if label == WORKING and A.needs_estimate(j, s) and s.estimate_status != EST_APPROVED:
        return (f"{car.label}: please don't start yet. Glenside hasn't approved the estimate"
                + (" (send it first)." if s.estimate_status in ("", EST_AWAITING) else "."))
    before = current(j, car, s)
    if s.job_status == label and before.label == label and (s.job_status_note or "") == note and s.job_status_eta == eta:
        return f"{car.label}: already set to {label}."
    now = j.now()
    ch: dict[str, Any] = {"job_status": label, "job_status_at": now, "job_status_note": note,
                          "job_status_eta": eta if label == PARTS else None, "job_status_by": p.name,
                          "last_contact": now}
    if label in (CAR_HERE, WORKING, PARTS) and s.status in (NOT_SCHEDULED, SCHEDULED, PROBLEM):
        ch["status"] = AT_VENDOR
        if not s.drop_off:
            ch["drop_off"] = j.today()
    elif s.status == PROBLEM:
        ch["status"] = AT_VENDOR if s.drop_off else SCHEDULED
    if label == PARTS:
        ch["waiting_on"] = "Parts"
    elif label == GLENSIDE:
        ch["waiting_on"] = "Glenside"
    elif s.waiting_on in ("Parts", "Glenside"):
        ch["waiting_on"] = ""
    j._write_step(car, s, ch, p.name, f"job status: {label} ({via})")
    j.db.log(EVENT, car_id=car.id, step_id=s.id, person=p.name, status=label, note=note,
             eta=eta.isoformat() if eta else None, via=via, prev=before.label,
             prev_hours=round(working_hours(j.cfg, before.since, now), 2) if before.since else None)
    j.db.close_asks(p.name, s.id)
    out = f"{car.label}: {label}" + (f" ({note})" if note else "") + "."
    if label == CAR_HERE and move and not p.on_site and car.current_location != s.vendor:
        from .brain import Action
        j._apply_location(car, s, p, Action("dropped_off", s.id))
    if label == PARTS:
        if eta:
            out = f"{car.label}: waiting on parts" + (f" ({note})" if note else "") + f", due {fmt_date(eta)}."
            if s.due and eta >= s.due:
                out += f" That's on or after your due date ({fmt_date(s.due)}): tap New date if the job will be late."
        else:
            out += " When you know when the part arrives, add the date."
    if label == GLENSIDE:
        mgr = j._owner_of(snap, s)
        j._send(mgr, f"Jimmy: {s.vendor} is waiting on Glenside for {car.label} ({s.type}): "
                     f"{note or 'no details given'}. Please get back to them.", kind="waiting_on_glenside",
                cars=[car], steps=[s])
        out += " I've told " + (mgr.name.split()[0] if mgr else "the manager") + "."
    return out


def tick(j: "Jimmy", snap: Snapshot) -> None:
    """Hourly: a vendor still waiting on Glenside after 2 working hours texts the
    step's manager again; after 4, the escalation owner (same lines as estimate approvals)."""
    now = j.now()
    for car in snap.cars:
        for s in car.steps:
            st = current(j, car, s)
            if not st.waiting_on_us or not st.since:
                continue
            hrs = working_hours(j.cfg, st.since, now)
            stamp = st.since.isoformat()
            what = f"{s.vendor} has been waiting on Glenside {fmt_hours(hrs)} for {car.label} ({s.type})" + (
                f": {st.note}" if st.note else "")
            if hrs >= j.cfg.manager_escalate_hours and not j.db.already_sent(f"wg_esc:{s.id}:{stamp}"):
                j.db.mark_sent(f"wg_esc:{s.id}:{stamp}")
                j.db.mark_sent(f"wg_nudge:{s.id}:{stamp}")
                mgr = j._owner_of(snap, s)
                j._send(snap.person(j.cfg.escalation_owner), f"Jimmy: {what}. "
                        + (f"{mgr.name} was told {fmt_hours(hrs)} ago." if mgr else "No manager on this step."),
                        kind="waiting_on_glenside_escalated", cars=[car], steps=[s])
                j.db.log("waiting_on_glenside_alert", car_id=car.id, step_id=s.id, level="owner", hours=round(hrs, 2))
            elif hrs >= j.cfg.manager_nudge_hours and not j.db.already_sent(f"wg_nudge:{s.id}:{stamp}"):
                j.db.mark_sent(f"wg_nudge:{s.id}:{stamp}")
                j._send(j._owner_of(snap, s), f"Jimmy: reminder, {what}. Please get back to them.",
                        kind="waiting_on_glenside_nudge", cars=[car], steps=[s])
                j.db.log("waiting_on_glenside_alert", car_id=car.id, step_id=s.id, level="manager",
                         hours=round(hrs, 2))


# ---------------------------------------------------------------------------
def history(j: "Jimmy", step_id: str) -> list[dict]:
    return j.db.events(EVENT, step_id=step_id)


def time_in(j: "Jimmy", step_id: str) -> dict[str, float]:
    """Working hours this step spent in each vendor status, open one counted to now."""
    out: dict[str, float] = defaultdict(float)
    evs = history(j, step_id)
    for a, b in zip(evs, evs[1:] + [None]):
        end = b["ts"] if b else j.now()
        out[a["data"].get("status", "")] += working_hours(j.cfg, a["ts"], end)
    return dict(out)


def history_html(j: "Jimmy", step_id: str) -> str:
    evs = history(j, step_id)
    if not evs:
        return ""
    bits = []
    for e in evs[-8:]:
        t = local(j.cfg, e["ts"])
        d = e["data"]
        bits.append(f"{escape(d.get('status', ''))} <small>{fmt_date(t.date())} {t:%I:%M %p}".replace(" 0", " ")
                    + (f" · {escape(d['note'])}" if d.get("note") else "") + "</small>")
    spent = {k: v for k, v in time_in(j, step_id).items() if v >= 0.1}
    tot = " · ".join(f"{escape(k)} {fmt_hours(v)}" for k, v in sorted(spent.items(), key=lambda x: -x[1]))
    return " &rarr; ".join(bits) + (f"<br><small>Working hours in each: {tot}</small>" if tot else "")


def waiting_on_us(j: "Jimmy", snap: Snapshot) -> list[tuple[Car, Step, JobStatus, float]]:
    """Every open step where the vendor is waiting on Glenside, longest wait first."""
    rows = []
    for car in snap.cars:
        for s in car.steps:
            st = current(j, car, s)
            if st.waiting_on_us:
                rows.append((car, s, st, working_hours(j.cfg, st.since, j.now()) if st.since else 0.0))
    return sorted(rows, key=lambda r: -r[3])


def board_html(j: "Jimmy", snap: Snapshot, q: str = "") -> str:
    from . import carpage
    rows = waiting_on_us(j, snap)
    if not rows:
        return ""
    trs = "".join(
        f"<tr><td><a href='{escape(carpage.path(j.cfg, c))}{q}'><b>{escape(c.stock)}</b></a><br><small>"
        f"{escape(' '.join(x for x in (c.year, c.make, c.model) if x))}</small></td><td>{escape(s.vendor)}<br><small>"
        f"{escape(s.type)}</small></td><td>{escape(st.note or '-')}</td>"
        f"<td{' style=color:#c62828;font-weight:700' if h >= j.cfg.manager_nudge_hours else ''}>{fmt_hours(h)}</td>"
        f"<td>{escape(s.owner)}</td></tr>" for c, s, st, h in rows)
    return (f"<h3 id=waitingonus>Vendors waiting on us ({len(rows)})</h3><table><tr><th>Car</th><th>Vendor</th>"
            f"<th>Waiting for</th><th>How long (working hrs)</th><th>Manager</th></tr>{trs}</table>")


TAG_CSS = (".tg.blu{background:#e8f0fe;border-color:#c6d8fb;color:#1a4fb5}"
           ".tg.grn{background:#e7f5ec;border-color:#bfe3cb;color:#1e6b3a}"
           ".tg.yel{background:#fff8e1;border-color:#f1e2a8;color:#6d4c00}"
           ".tg.red{background:#fdecea;border-color:#f6c9c4;color:#b3261e}"
           ".tg{display:inline-block;font-size:12.5px;font-weight:600;border-radius:999px;padding:3px 9px;"
           "border:1px solid #e3e6ea;background:#f5f6f8;color:#33373d}")
