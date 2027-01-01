"""Each person's daily to-do page (Marc, Dec 10): "each persons working page
almost like a daily to do list that gets checked off and disappears".

Every team member and vendor has a private link (/t/<code>). The page
is built fresh from Kintone and Jimmy's database each time it opens, so a task
disappears as soon as it is done, whether it was done on the page, by text or
in Kintone. Nobody logs in and nobody needs a Kintone seat: the page posts to
Jimmy, and only Jimmy's API token writes to Kintone. Every tap is logged.

Team tasks: estimates to approve (with photos and the estimate file), parts to
order or receive, detail jobs due, driver moves, late steps they manage, and
notices Jimmy would otherwise have texted.
Vendor tasks: estimate + before photos to send, jobs due (done or new date),
completed photos still needed. Texts still work for vendors who never open it.
"""
from __future__ import annotations

import base64
import hashlib
import json
import hmac
from dataclasses import dataclass, field
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from . import approvals as A
from . import photos as P
from . import jobstatus as JS
from . import shell, transport
from .models import AT_VENDOR, BILL_RECEIVED, DONE, EST_APPROVED, IN_STOCK, NOT_SCHEDULED, SCHEDULED, SOLD, Person, Snapshot
from .util import AVATAR, FOOTER, SPEECH_JS, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

# held team notices that the page already shows as tasks
COVERED_KINDS = {"team_ask", "morning_list", "dept_parts", "dept_detail", "dispatch", "auction_run", "approval", "approval_nudge",
                 "car_reports"}


# ---- links -------------------------------------------------------------------
# A person's link never changes (bookmark it, or add it to the home screen),
# unless an admin rotates it because it leaked: POST /admin/rotate-link.


def link_version(db: Any, name: str) -> int:
    if db is None:
        return 0
    from .speed import active, memo
    key = f"link_version:{name.lower()}"
    return int((memo("link_versions", lambda: db.get_prefix("link_version:")).get(key) if active() else db.get(key)) or 0)


def rotate(db: Any, name: str) -> int:
    v = link_version(db, name) + 1
    db.put(f"link_version:{name.lower()}", str(v))
    db.log("link_rotated", person=name, version=v)
    return v


def code(cfg: Any, name: str, db: Any = None) -> str:
    """The person's permanent link code: https://<jimmy>/t/<code>. 20 characters,
    derived from a server secret, so it can't be guessed; changes only when
    an admin rotates it."""
    v = link_version(db, name)
    msg = f"t:{name.lower()}" + (f":{v}" if v else "")
    raw = hmac.new(cfg.link_secret.encode(), msg.encode(), hashlib.sha256).digest()[:15]
    return base64.urlsafe_b64encode(raw).decode()


def lookup(cfg: Any, c: str, db: Any, names: list[str]) -> str | None:
    for n in names:
        if hmac.compare_digest(code(cfg, n, db), c or ""):
            return n
    return None


def page_link(cfg: Any, name: str, db: Any = None) -> str:
    return f"{cfg.public_base_url.rstrip('/')}/t/{code(cfg, name, db)}"


# ---- one-car links (Marc, Dec 15) ---------------------------------------------------------
# "when someone gets a text about a specific car it should have a link to that car so its one
# click, then once done revert to the person's list". The link opens the person's own page showing
# only their items on that car (/t/<code>/car/<stock>); once nothing is left there, it goes back to
# their full list. Stock is the last 6 of the VIN. Vendors still see only their own steps.


def car_key(car: Any) -> str:
    return (car.stock or car.id or "").strip()


def car_link(cfg: Any, name: str, car: Any, db: Any = None) -> str:
    from urllib.parse import quote
    return f"{page_link(cfg, name, db)}/car/{quote(car_key(car), safe='')}"


def find_car(snap: Snapshot, key: str):
    k = (key or "").strip().lstrip("#")
    if not k:
        return None
    return (next((c for c in snap.cars if (c.stock or "").strip().upper() == k.upper()), None)
            or next((c for c in snap.cars if str(c.id) == k), None))


def linkable_car(p: Person, cars: Any) -> Any:
    """The one car a text is about, when the person's page can open on it; else None.
    Vendors only get a car link when they have a step on that car (otherwise it would show nothing)."""
    cs = list({c.id: c for c in (cars or []) if c is not None}.values())
    if len(cs) != 1 or not car_key(cs[0]):
        return None
    if p.kind == "vendor" and not any(s.vendor == p.name for s in cs[0].steps):
        return None
    return cs[0]


def link_for(j: "Jimmy", p: Person, cars: Any = ()) -> tuple[str, str]:
    """(label, url) for a text: "This car" and the one-car view, or "Your list" and the page."""
    car = linkable_car(p, cars)
    if car is not None:
        return "This car", car_link(j.cfg, p.name, car, j.db)
    return "Your list", page_link(j.cfg, p.name, j.db)


# ---- tasks -------------------------------------------------------------------------
@dataclass
class Task:
    id: str
    group: str
    title: str
    detail: str = ""
    actions: list[tuple[str, str]] = field(default_factory=list)  # (action, button label)
    form: str = ""  # extra inputs: "estimate", "photos", "date", "order"
    photos: list[dict] = field(default_factory=list)
    files: list[tuple[str, str]] = field(default_factory=list)  # (label, url)
    urgent: bool = False
    for_name: str = ""  # set when it is someone else's item, shown to the person covering for them
    href: str = ""  # the task is done on another page (an inspection on the car page): one big link button
    images: list[str] = field(default_factory=list)  # picture URLs shown on the card (a forwarded bill)
    must: bool = False  # real work even with nothing to tap here (the cost review): not under For your info
    # automatic prioritization (jimmy/priority.py): set by priority.rank
    score: float = 0.0  # dollars it costs if this waits
    why: str = ""
    rank: int = 0
    minutes: int = 0
    when: str = ""  # the why line without dollars, for vendors
    status: str = ""  # vendor job status on the card (jimmy/jobstatus.py)
    status_line: str = ""
    status_tone: str = ""
    # someone else is waiting on this (jimmy/blocking.py): set by priority.rank
    waiting: str = ""  # "Dee Detail is waiting on this: Detail is next on this car"
    waiting_vendor: str = ""  # the same without other vendors' names

    @property
    def to_do(self) -> bool:
        """Something to do, not just to know."""
        return bool(self.actions) or self.must


def _seen(j: "Jimmy", p: Person, tid: str) -> bool:
    from .speed import active, memo
    key = f"seen:{p.name}:{tid}:{j.today()}"
    today = f":{j.today()}"
    if not active():
        return j.db.already_sent(key)
    return key in memo(("seen", today), lambda: j.db.sent_keys("seen:", today))


def tasks_for(j: "Jimmy", snap: Snapshot, p: Person) -> list[Task]:
    if p.kind == "vendor":
        return vendor_tasks(j, snap, p)
    out = team_tasks(j, snap, p)
    from . import cover
    have = {t.id for t in out}
    for name in cover.covering(j, p.name):  # someone out: their items, labeled
        other = snap.person(name)
        if other is None:
            continue
        for t in team_tasks(j, snap, other):
            if t.id in have:
                continue
            have.add(t.id)
            t.group, t.for_name = f"Covering for {name}", name
            out.append(t)
    return out


def _run(car: Any, s: Any = None) -> str:
    if not car.target_sale:
        return "No Target Run Date yet."
    from . import salecal
    out = f"Runs {fmt_date(salecal.effective(car.target_sale))}"
    if s is not None and s.planned_due:
        out += f", this step needed by {fmt_date(s.planned_due)}"
    return out + "."


def sale_passed(j: "Jimmy", car: Any) -> bool:
    """Its sale day is over and it's still in stock (not Sold or Pending): it needs its next run date."""
    from . import salecal
    return bool(car.target_sale) and car.status == IN_STOCK and j.today() > salecal.effective(car.target_sale, j)


def needs_run_date(j: "Jimmy", car: Any) -> bool:
    """No Target Run Date, or its sale's cutoff passed with work still open: a person enters one in Kintone."""
    if car.target_sale is None:
        return True
    return (j.today() > j.cutoff_for(car.target_sale) and bool(car.open_steps())) or sale_passed(j, car)


def run_dates_task(cars: list[Any], show: int = 40) -> Task:
    """Every car that needs a Target Run Date as ONE item (Marc, Dec 21: go-live sent a text per car).
    It leaves the list as the dates are entered in Kintone."""
    import re
    lines = []
    for c in sorted(cars, key=lambda c: (c.target_sale is not None, c.stock or "")):
        m = re.search(r"earliest it can make: ([^)]+)\)", c.off_track_reason or "")
        old = (("missed " if c.open_steps() else "didn't sell ") + fmt_date(c.target_sale)) if c.target_sale else "no date"
        lines.append(f"{c.label} ({old}{', earliest ' + m.group(1) if m else ''})")
    more = f"\n...and {len(lines) - show} more" if len(lines) > show else ""
    n = len(cars)
    return Task("rundates", "Off track", f"Enter Target Run Dates in Kintone: {n} car{'s' if n != 1 else ''}",
                "These cars have no Target Run Date, missed theirs with work still open, or were on a sale that's over "
                "and aren't marked sold. "
                "Each drops off this list once its date is in Kintone.\n" + "\n".join(lines[:show]) + more,
                [("seen", "Later")], urgent=True)


def _m(x: Any) -> str:
    return f"${float(x):,.0f}"


def _step_photos(j: "Jimmy", step_id: str) -> list[dict]:
    """A step's photos. The recon board asks for each estimate waiting: read them once per page."""
    from . import speed
    if not speed.active():
        return j.db.photos(step_id=step_id)

    def by_step() -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for r in j.db.photos():
            out.setdefault(r["step_id"], []).append(r)
        return out
    return [dict(r) for r in speed.memo("photos_by_step", by_step).get(step_id, [])]


def team_tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list[Task]:
    today = j.today()
    out: list[Task] = []
    # asks from teammates: always first on the page (Marc, Dec 11)
    from . import teamasks
    for a in sorted(teamasks.asks(j, to=p.name, status="open"), key=lambda a: (a["due"] or "", a["id"])):
        car = snap.car(a["car_id"]) if a["car_id"] else None
        due = a["due_date"]
        when = (f"Due {fmt_date(due)}" + (f" ({(today - due).days}d overdue)" if due < today else
                                          " (today)" if due == today else "")) if due else ""
        out.append(Task(f"ask:{a['id']}", teamasks.GROUP, f"{a['from_person']} needs you",
                        "\n".join(filter(None, [a["text"], (car.label if car else teamasks.gone_label(j, a["car_id"])), when])),
                        [("answer", "Send answer"), ("done", "Done")], form="answer",
                        urgent=bool(due and due <= today)))
    # estimates to approve
    for root, g in A._groups(A.pending_for(j, p.name, covered=False)).items():
        found = snap.step(g[0]["step_id"])
        if not found:
            continue
        car, s = found
        v = snap.person(g[0]["vendor"])
        book = v.standard_price.get(s.type) if v else None
        if len(g) == 1:
            e = g[0]
            sup = e["kind"] == "supplement"
            title = f"{'Extra work' if sup else 'Estimate'}: {e['vendor']} {_m(e['amount'])}"
            acts = [("y", "Approve"), ("n", "Decline"), ("q", "Get 2nd quote"), ("call", "I'll call")]
        else:
            title = f"Two quotes: A {g[0]['vendor']} {_m(g[0]['amount'])} / B {g[1]['vendor']} {_m(g[1]['amount'])}"
            acts = [("a", "Approve A"), ("b", "Approve B"), ("n", "Decline both"), ("call", "I'll call")]
        detail = " ".join(filter(None, [
            f"{car.label}, {s.type}.", (g[0]["description"].rstrip(".") + ".") if g[0]["description"] else "",
            f"Book {_m(book)}." if book else "",
            f"Car recon so far {_m(sum(x.approved_estimate or 0 for x in car.steps))}.",
            _run(car, s)]))
        files = [(f"Estimate file {chr(65 + i) if len(g) > 1 else ''}".strip(), f"est:{e['id']}")
                 for i, e in enumerate(g) if e["file_key"]]
        out.append(Task(f"appr:{root}", "Approve", title, detail, acts, photos=_step_photos(j, s.id),
                        files=files, urgent=True))
    # departments: Parts and in-house work, by the car's location (jimmy/roles.py, Dec 17)
    # every in-house step this person does: by role and location, or given to them by name
    for car in snap.cars:
        if car.status == SOLD:
            continue
        for s in car.open_steps():
            if not j.is_dept(s) or j.dept_doer(snap, s, car) != p.name:
                continue
            dept = s.type
            if dept.lower() == "parts":
                if not s.due:
                    out.append(Task(f"step:{s.id}", "Parts", f"Order parts: {car.label}",
                                    " ".join(filter(None, [s.notes, _run(car, s)])),
                                    [("ordered", "Ordered")], form="order"))
                else:
                    late = s.due < today
                    out.append(Task(f"step:{s.id}", "Parts", f"Parts arriving: {car.label}",
                                    f"Expected {fmt_date(s.due)}{' (late)' if late else ''}. {s.notes}".strip(),
                                    [("arrived", "Arrived")], urgent=late))
            else:
                due = s.due
                if due and (due - today).days > 1 and s.status != NOT_SCHEDULED:
                    continue  # shows up when it's due tomorrow (a new one, like a check-in Fail, shows right away)
                late = bool(due and due < today)
                out.append(Task(f"step:{s.id}", dept, f"{dept}: {car.label}",
                                (f"Due {fmt_date(due)}{' (late)' if late else ''}. " if due else "Ready to start. ")
                                + _run(car, s),
                                [("done", "Done")], urgent=late))
    # driver moves
    if p in transport.dispatch_targets(j, snap):
        for jb in j.db.jobs():
            c = snap.car(jb["car_id"])
            if not c:
                continue
            due = date.fromisoformat(jb["due"])
            picked = jb["status"] == "picked_up"
            flagged = json.loads(j.db.get(f"move_flag:{jb['id']}") or "{}")
            if flagged:
                out.append(Task(f"job:{jb['id']}", "Moves", f"Check: {c.label}",
                                f"Move not saved: {flagged.get('why', '')}. Tap again at the car, or confirm.",
                                [(flagged.get("action", "delivered"), "Try again"), ("confirm_move", "I'm at the car")],
                                urgent=True))
                continue
            out.append(Task(f"job:{jb['id']}", "Moves", f"{c.label}",
                            f"{jb['from_loc']} to {jb['to_loc']}, by {fmt_date(due)}" + (" (picked up)" if picked else ""),
                            [("delivered", "Delivered")] if picked else [("picked_up", "Picked up"),
                                                                         ("delivered", "Delivered")],
                            urgent=due < today))
    # steps this person manages that are off track
    for car in snap.cars:
        if car.status == SOLD:
            continue
        for s in car.open_steps():
            if s.owner != p.name or j.is_dept(s):
                continue
            tid = f"own:{s.id}"
            if _seen(j, p, tid):
                continue
            if not s.vendor:
                from . import assign
                picks = assign.suggest(j, snap, s)
                if picks:
                    detail = f"{s.type}, no vendor yet. Jimmy's picks:\n" + "\n".join(
                        f"{i + 1}. {x['vendor']}: {x['why']}" for i, x in enumerate(picks)) + "\n" + _run(car, s)
                    out.append(Task(tid, "Pick a vendor", f"{car.label}", detail,
                                    [(f"pick={picks[0]['vendor']}", f"Use {picks[0]['vendor']}")]
                                    + [(f"pick={x['vendor']}", x["vendor"]) for x in picks[1:]]
                                    + [("seen", "Later")]))
                    continue
            if s.vendor and s.status == NOT_SCHEDULED:  # picked but never sent: one tap tells the vendor
                out.append(Task(tid, "Your cars", f"Send to {s.vendor}: {car.label}",
                                f"{s.type}. {s.vendor} is picked but hasn't been told yet. " + _run(car, s),
                                [("start", f"Send to {s.vendor}"), ("seen", "Later")]))
                continue
            if s.vendor and s.due is None and (s.status == SCHEDULED or (
                    A.needs_estimate(j, s) and s.estimate_status != EST_APPROVED)):
                continue  # sent to the vendor: the due date follows the drop-off and the approval, nothing to schedule
            if s.status == NOT_SCHEDULED or not s.vendor or not s.due:
                out.append(Task(tid, "Your cars", f"Needs scheduling: {car.label}",
                                f"{s.type}{'' if s.vendor else ', no vendor yet'}", [("seen", "Got it")]))
            elif s.due < today:
                out.append(Task(tid, "Your cars", f"Late: {car.label}",
                                f"{s.type} at {s.vendor}, due {fmt_date(s.due)} ({(today - s.due).days}d late). "
                                + _run(car, s),
                                [("seen", "Got it")], urgent=True))
            elif s.waiting_on == "Glenside" and s.estimate_status != A.EST_PENDING:
                out.append(Task(tid, "Your cars", f"Vendor waiting on us: {car.label}", f"{s.type} at {s.vendor}",
                                [("seen", "Got it")], urgent=True))
    # cars off their Target Run Date where this person manages a step
    no_date: list[Any] = []
    for car in snap.cars:
        if car.status == SOLD or car.off_track != "Yes":
            continue
        if not any(s.owner == p.name for s in car.open_steps()) and not (
                p.name == j.cfg.escalation_owner and not any(s.owner for s in car.open_steps())):
            continue
        if needs_run_date(j, car):
            no_date.append(car)  # one item for all of them, below
            continue
        tid = f"off:{car.id}"
        if _seen(j, p, tid) or any(t.id == f"own:{s.id}" for s in car.steps for t in out):
            continue
        out.append(Task(tid, "Off track", f"{car.label}", car.off_track_reason or "Behind its Target Run Date",
                        [("seen", "Got it")], urgent=True))
    if no_date and not _seen(j, p, "rundates"):
        out.append(run_dates_task(no_date))
    # cars waiting for a check-in or final inspection (Check-in Inspector / Final Inspector roles)
    from . import inspections
    out.extend(inspections.tasks(j, snap, p))
    # cars flagged for arbitration, on the buyer's list until submitted (jimmy/arbitration.py)
    from . import arbitration
    out.extend(arbitration.tasks(j, snap, p))
    # a buyer arbitrated a car we sold: Pending claims on the assignee's list (jimmy/salearb.py, Dec 21)
    from . import salearb
    out.extend(salearb.tasks(j, snap, p))
    # sold cars still without a title, and title follow ups due, for the title clerk (jimmy/titles.py, Dec 21)
    from . import titles
    out.extend(titles.tasks(j, snap, p))
    # pending and sold cars due for their weekly follow-up, one item (jimmy/carstatus.py, Dec 22)
    from . import carstatus
    out.extend(carstatus.tasks(j, snap, p))
    # cars from the last sale with no result yet: they hold up the results email (jimmy/auctionresults.py, Dec 22)
    from . import auctionresults
    out.extend(auctionresults.tasks(j, snap, p))
    # cars graded lower for the sale than when we bought them: fight the CR (jimmy/crdrop.py, Dec 18)
    from . import crdrop
    out.extend(crdrop.tasks(j, snap, p))
    # cars on the next run without a good CR, one item for whoever manages CRs (jimmy/crtrack.py, Dec 21)
    from . import crtrack
    out.extend(crtrack.tasks(j, snap, p))
    # Carfax and condition reports a person should look at (jimmy/carreports.py, Dec 22)
    from . import carreports
    out.extend(carreports.tasks(j, snap, p))
    # cars Jimmy flagged as may need pulling from this week's run: Rob decides (jimmy/pulled.py, Dec 21)
    from . import pulled
    out.extend(pulled.tasks(j, snap, p))
    # forwarded invoices with cars Jimmy couldn't match, and bills over the estimate (jimmy/bills.py)
    from . import bills
    out.extend(bills.tasks(j, snap, p))
    # emails about our cars that aren't invoices, for whoever checks them (jimmy/inbox.py, Dec 19)
    from . import inbox
    out.extend(inbox.tasks(j, snap, p))
    # weekdays: upload today's Manheim and NextGear files (jimmy/statements.py, Marc Dec 17)
    from . import statements
    out.extend(statements.tasks(j, snap, p))
    # the day before a sale: Billing's cost review of every car on it (jimmy/costreview.py, Marc Dec 21)
    from . import costreview
    out.extend(costreview.tasks(j, snap, p))
    # notices Jimmy held instead of texting
    from . import speed
    from . import bundles  # old notices, and ones the live list already covers, don't pile up (Marc, Dec 22)
    for m in speed.rows("held", j.db.held):
        if m["person"] == p.name and m["provider_id"] not in COVERED_KINDS and bundles.note_live(j, snap, m):
            out.append(Task(f"note:{m['id']}", "Updates", _first_line(m["body"]), _rest(m["body"]),
                            [("seen", "Got it")], urgent=bool(set((m["provider_id"] or "").split("+")) & bundles.MUST_SEE)))
    return out


def vendor_tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list[Task]:
    from .billcom import inbox_address
    from .util import step_name
    today = j.today()
    out: list[Task] = []
    for car in snap.cars:
        if car.status == SOLD:
            continue
        for s in car.steps:
            if s.vendor != p.name:
                continue
            tid = f"step:{s.id}"
            needs_est = A.needs_estimate(j, s)
            if s.is_open and needs_est and s.estimate_status in (A.EST_AWAITING, A.EST_SECOND, "") \
                    and s.status in (SCHEDULED, AT_VENDOR):
                acts = [("estimate", "Send estimate")]
                if s.status == SCHEDULED:  # one tap when the car shows up (vendor job status)
                    acts.append(("status=here", "Car's here"))
                out.append(Task(tid, "Send estimate", f"{car.label}, {step_name(s.type)}",
                                ("The car isn't with you yet: our driver will bring it. " if s.status == SCHEDULED
                                 and transport.off_site(snap, p.name) and car.current_location != p.name else "")
                                + "Send the estimate and a few BEFORE photos. No work until Glenside approves. "
                                + _vneed(s, today), acts, form="estimate"))
            elif s.is_open and needs_est and s.estimate_status == A.EST_PHOTOS:
                out.append(Task(tid, "Before photos needed", f"{car.label}, {step_name(s.type)}",
                                "We have your estimate. Add a few BEFORE photos of the car: Glenside can't approve "
                                "it without them. No work until it's approved.",
                                [("before", "Send before photos")], form="before", urgent=True))
            elif s.is_open and needs_est and s.estimate_status == A.EST_PENDING:
                out.append(Task(tid, "Waiting on Glenside", f"{car.label}, {step_name(s.type)}",
                                "Estimate received. Please don't start until it's approved."))
            elif s.is_open and not s.done_reported and (not needs_est or s.estimate_status == EST_APPROVED):
                late = bool(s.due and s.due < today)
                detail = f"Due {fmt_date(s.due)}{' (LATE)' if late else ''}" if s.due else "No due date yet"
                if s.approved_estimate:
                    detail += f". Approved {_m(s.approved_estimate)}"
                if s.planned_due and s.planned_due < today:
                    detail += ". Behind for its sale date: as soon as you can"
                elif s.planned_due and (not s.due or s.planned_due < s.due):
                    detail += f". Glenside needs it by {fmt_date(s.planned_due)}"
                if j.needs_photos(s) and s.before_photos == 0 and s.status == AT_VENDOR:
                    detail += ". Before photos still needed"
                st = JS.current(j, car, s)
                part_late = st.label == JS.PARTS and st.eta is not None and st.eta < today
                if part_late:
                    detail += f". The part was due {fmt_date(st.eta)}: still waiting? Update your status"
                out.append(Task(tid, "Jobs", f"{car.label}, {step_name(s.type)}", detail,
                                [("done", "Done (add completed photos)"), ("newdate", "New date"),
                                 ("invoice", "Send final invoice")],
                                form="job", urgent=late or part_late, status=st.label, status_line=JS.line(j, st),
                                status_tone=st.tone))
            elif s.done_reported and s.status != DONE and j.needs_photos(s) and s.after_photos == 0:
                out.append(Task(tid, "Completed photos needed", f"{car.label}, {step_name(s.type)}",
                                "You marked this done. Add completed photos so it can be paid.",
                                [("after", "Send photos"), ("invoice", "Send final invoice")], form="photos", urgent=True))
            elif (s.status == DONE or s.done_reported) and s.invoice_expected and not _invoiced(j, car, s):
                # Marc, Dec 15: vendors send the final invoice from the car's card; Jimmy files it and sends it to Bill.com
                out.append(Task(tid, "Final invoices", f"{car.label}, {step_name(s.type)}",
                                "Work done. Send your final invoice for this car here (photo or PDF), or email it to "
                                f"{inbox_address(j)} with the stock number on it. Jimmy files it and sends it to "
                                "Glenside's Bill.com for payment.",
                                [("invoice", "Send final invoice")], form="invoice"))
    return out


def _invoiced(j: "Jimmy", car: Any, s: Any) -> bool:
    """This step already has its invoice: on the step in Kintone, or filed in Jimmy (bills.py)."""
    if s.bill_status == BILL_RECEIVED or s.has_invoice_file:
        return True
    from . import bills
    from .speed import active, memo
    vk = bills.vendor_key(s.vendor or "")
    if not active():
        return any(x["doc_type"] == "invoice" for x in bills.lines(j, car_id=car.id, vendor_key=vk)
                   if x["status"] in ("filed", "duplicate", "review"))
    have = memo("invoiced", lambda: {(str(x["car_id"]), x["vendor_key"]) for x in bills.lines(j, doc_type="invoice")
                                     if x["status"] in ("filed", "duplicate", "review")})
    return (str(car.id), vk) in have


def _vneed(s: Any, today: date | None = None) -> str:
    if not s.planned_due:
        return ""
    if today and s.planned_due < today:
        return "This car is behind for its sale date, so please send it today."
    return f"Glenside needs it done by {fmt_date(s.planned_due)}."


def _task_car(j: "Jimmy", snap: Snapshot, t: Task):
    kind, _, ref = t.id.partition(":")
    if kind == "appr":
        e = next(iter(j.db.estimates(id=[int(ref)])), None) if ref.isdigit() else None
        found = snap.step(e["step_id"]) if e else None
        return found[0] if found else None
    if kind in ("step", "own"):
        found = snap.step(ref)
        return found[0] if found else None
    if kind == "off":
        return snap.car(ref)
    if kind == "ask":
        from . import teamasks
        a = next(iter(teamasks.asks(j, ids=[int(ref)])), None) if ref.isdigit() else None
        return snap.car(a["car_id"]) if a and a["car_id"] else None
    if kind == "insp":
        return snap.car(ref.rpartition(":")[0])
    if kind == "arb":
        from . import arbitration
        a = arbitration.get(j, int(ref)) if ref.isdigit() else None
        return snap.car(a["car_id"]) if a else None
    if kind == "sarb":
        from . import salearb
        a = salearb.get(j, int(ref)) if ref.isdigit() else None
        return (snap.car(a["car_id"]) if a["car_id"] else None) if a else None
    if kind == "crd":
        from . import crdrop
        d = crdrop.get(j, int(ref)) if ref.isdigit() else None
        return snap.car(d["car_id"]) if d else None
    if kind == "note":  # a held notice: the car it was about, if just one
        m = next((x for x in j.db.held() if str(x["id"]) == ref), None)
        ids = sorted(set(m["car_ids"] or [])) if m else []
        return snap.car(ids[0]) if len(ids) == 1 else None
    return _car_for(j, snap, t.id)


def _first_line(body: str) -> str:
    from .teamtexts import _strip
    return _strip(body).split("\n", 1)[0][:160]


def _rest(body: str) -> str:
    from .teamtexts import _strip
    b = _strip(body)
    first = b.split("\n", 1)
    return (first[1] if len(first) > 1 else b[160:]).strip()


# ---- actions --------------------------------------------------------------------------
def act(j: "Jimmy", p: Person, tid: str, action: str, form: dict[str, str],
        files_by: dict[str, list[tuple[bytes, str]]] | None = None) -> str:
    """Do one tap from the page. Returns a short result line."""
    snap = j.k.snapshot()
    j.db.log("page_action", person=p.name, task=tid, action=action,
             fields={k: v for k, v in form.items() if k != "sig"},
             files={k: len(v) for k, v in (files_by or {}).items()})
    j._in_reply_to = p.name
    try:
        return _act(j, snap, p, tid, action, form, files_by or {})
    finally:
        j._in_reply_to = None


def _act(j: "Jimmy", snap: Snapshot, p: Person, tid: str, action: str, form: dict[str, str],
         files_by: dict[str, list[tuple[bytes, str]]]) -> str:
    kind, _, ref = tid.partition(":")
    verdict = _record_gps(j, snap, p, tid, action, form)
    if verdict:
        return verdict  # a move whose GPS doesn't match: not applied, flagged for review
    from . import cover
    names = {p.name} | set(cover.covering(j, p.name)) if p.kind == "team" else {p.name}
    if kind in ("bill", "billflag", "billpaid") and p.kind == "team":
        from . import bills
        return bills.todo_act(j, p, kind, ref, action)
    if kind == "stmt" and p.kind == "team":
        from . import statements
        return statements.todo_act(j, p, ref, action)
    if kind == "all" and action == "seenall" and p.kind == "team":  # "Got it, clear all" on a pile (bundles.py)
        from . import bundles
        return bundles.clear_all(j, snap, p, form.get("ids", ""), lambda t, f: _act(j, snap, p, t, "seen", f, {}))
    if action == "seen":
        if kind == "note":
            j.db.release([int(ref)])
        who = form.get("for") if form.get("for") in names else p.name
        j.db.mark_sent(f"seen:{who}:{tid}:{j.today()}")
        if who != p.name:
            j.db.log("covered_task_cleared", person=p.name, for_person=who, task=tid)
        return "Cleared."
    if kind in ("ask", "newask") and p.kind == "team":
        from . import teamasks
        if kind == "ask":
            return teamasks.answer(j, snap, p, int(ref) if ref.isdigit() else 0, form.get("answer", ""),
                                   done=action == "done")
        to = snap.person(form.get("to", ""))
        if to is None or to.kind != "team":
            return "Pick who you need."
        car = None
        stock = (form.get("stock") or "").strip().lstrip("#")
        if stock:
            car = next((c for c in snap.cars if c.stock == stock), None)
            if car is None:
                return f"No car with stock {stock}. Nothing sent."
        return teamasks.post(j, snap, p, car, form.get("body", ""), form.get("due", ""), to=[to])
    if kind == "appr":
        out = A.handle_decision(j, snap, p, f"{action}{ref}")
        return " ".join(out or ["Nothing waiting."])
    if kind == "job":
        if action == "confirm_move":  # driver says GPS is wrong and they really are at the car
            pending = json.loads(j.db.get(f"move_flag:{ref}") or "{}")
            action = pending.get("action", "delivered")
            j.db.log("move_override", job_id=int(ref), person=p.name, flagged=pending)
            j._send(snap.person(j.cfg.escalation_owner), f"Jimmy: {p.name} confirmed a move the phone's GPS "
                    f"didn't match ({pending.get('why', '')}). Please check it.", kind="move_review")
        out = transport.apply_job(j, snap, p, int(ref), "picked_up" if action == "picked_up" else "dropped_off",
                                  None)
        j.db.put(f"move_flag:{ref}", "{}")
        return " ".join(out) or "Done."
    found = snap.step(ref)
    if not found:
        return "That job isn't open any more."
    car, s = found
    mine = s.vendor == p.name if p.kind == "vendor" else (
        s.owner in names or (j.is_dept(s) and j.dept_doer(snap, s, car) in names))
    if not mine:
        return "That job isn't on your list."
    if action == "vnote" and p.kind == "vendor":
        from . import teamasks
        return teamasks.vendor_note(j, snap, p, car, s, form.get("vnote", ""))
    today = j.today()
    if action == "ordered":
        try:
            eta = date.fromisoformat(form.get("date", ""))
        except ValueError:
            return "Pick the date the parts should arrive."
        j._write_step(car, s, {"status": SCHEDULED, "due": eta, "waiting_on": "Parts",
                               "notes": (s.notes + " | " if s.notes else "") + (form.get("note") or "ordered")},
                      p.name, "parts ordered (page)")
        return f"{car.label}: parts ordered, due {fmt_date(eta)}."
    if action.startswith("pick=") and p.kind == "team":
        from . import assign
        return assign.assign(j, snap, p, car, s, action.removeprefix("pick="), "picked on Jimmy page")
    if action == "start" and p.kind == "team":
        from . import assign
        return assign.start(j, snap, p, car, s)
    if action in ("arrived", "done") and p.kind == "team":
        return " ".join(j._mark_done(car, s, p.name, today))
    if p.kind != "vendor":
        return "Unknown action."
    if action.startswith("status="):
        label = JS.KEYS.get(action.removeprefix("status="))
        if not label:
            return "Unknown action."
        eta = None
        if form.get("eta"):
            try:
                eta = date.fromisoformat(form["eta"])
            except ValueError:
                return "Pick the date the part should arrive."
        return JS.set_status(j, snap, p, car, s, label, form.get("what", ""), eta, via="page")
    if action == "problem":
        note = (form.get("more_note") or "").strip()
        if not note:
            return "Say what the problem is, then tap Report a problem."
        from .brain import Action, Reading
        return " ".join(j._apply(snap, p, Reading(actions=[Action("problem", s.id, note=note)]))) or "Noted."
    if action == "more_work":
        return _act(j, snap, p, tid, "estimate",
                    {"amount": form.get("more_amount", ""), "note": "Extra work: " + (form.get("more_note") or "")},
                    {"files": files_by.get("more_files", [])})
    pics = [f for f in files_by.get("files", []) if f[1].startswith("image/")]
    invs = [f for f in files_by.get("invoice_file", []) if f[1].startswith("image/") or f[1] == "application/pdf"]
    if action == "invoice" or invs:  # final invoice sent from this car's card (bills.py, then billcom.py)
        if not invs:
            if action == "invoice":
                return "Add a photo or PDF of the final invoice."
        else:
            from . import bills
            got = []
            for blob, ctype in invs:
                res = bills.ingest(j, snap, source="page", blob=blob, ctype=ctype, sender=p, by=p.name, car=car)
                got.append(res["reply"][:1].upper() + res["reply"][1:])
            j.db.log("vendor_invoice_page", car_id=car.id, step_id=s.id, person=p.name, files=len(invs))
            if action == "invoice":
                return " ".join(got)
            snap = j.k.snapshot()
            car, s = snap.step(ref) or (car, s)
            return " ".join(got) + " " + _act(j, snap, p, tid, action, form, {k: v for k, v in files_by.items()
                                                                               if k != "invoice_file"})
    if action == "estimate":
        lines = []
        try:
            amount = float((form.get("amount") or "").replace("$", "").replace(",", ""))
        except ValueError:
            return "Please enter the estimate total."
        key = ""
        docs = files_by.get("estimate_file") or []
        if docs:
            blob, ctype = docs[0]
            n = len(j.db.estimates(step_id=s.id)) + 1
            key = f"estimates/{car.stock}/{s.type}-{s.id}/{n:02d}-page.{'pdf' if ctype == 'application/pdf' else 'jpg'}"
            j.photo_store.put(key, blob, ctype)
            j.db.log("estimate_file", car_id=car.id, step_id=s.id, key=key, sha256=hashlib.sha256(blob).hexdigest())
        if pics:
            lines.append(j._handle_photos(snap, p, f"{car.stock} before", pics).removeprefix("ok:").strip())
            snap = j.k.snapshot()
            car, s = snap.step(ref)
        lines.append(A.receive(j, snap, p, car, s, amount, form.get("note", ""), key))
        return " ".join(lines)
    if action == "before":
        if not pics:
            return "Please add at least one photo."
        return j._handle_photos(snap, p, f"{car.stock} before", pics).removeprefix("ok:").strip()
    if action in ("done", "after"):
        if pics:
            return j._handle_photos(snap, p, f"{car.stock} after", pics).removeprefix("ok:").strip()
        j._write_step(car, s, {"done_reported": today, "waiting_on": "Vendor"}, p.name, "done reported (page)")
        return f"{car.label}: marked done. Please add completed photos so it can be paid."
    if action == "newdate":
        try:
            new = date.fromisoformat(form.get("date", ""))
        except ValueError:
            return "Pick the new date."
        reason = form.get("reason") or "Other"
        out = j.handle_inbound("web", "", f"{car.stock} new date {new.strftime('%m/%d')}, {reason}", as_person=p)
        return " ".join(out) or f"{car.label}: new date {fmt_date(new)} noted."
    return "Unknown action."


GPS_ACTIONS = {"picked_up", "delivered", "confirm_move", "done", "after", "estimate", "arrived"}
MOVE_ACTIONS = {"picked_up", "delivered"}  # the only taps that can change where a car is
MATCH_METERS = 300


def _car_for(j: "Jimmy", snap: Snapshot, tid: str):
    kind, _, ref = tid.partition(":")
    if kind == "job":
        jb = next((x for x in j.db.jobs() if x["id"] == int(ref)), None) if ref.isdigit() else None
        return snap.car(jb["car_id"]) if jb else None
    if kind == "step":
        found = snap.step(ref)
        return found[0] if found else None
    return None


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    import math
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def _record_gps(j: "Jimmy", snap: Snapshot, p: Person, tid: str, action: str, form: dict[str, str]) -> str:
    """Marc, Dec 10: a manager tapping a car from the main shop must never move
    it there. So:
    * only a driver's Picked up / Delivered can move a car;
    * that move's GPS must be within 300 m of where the car should be (the
      pickup place, or the drop-off place). If not, the move isn't applied and
      is flagged; the driver can retry at the car, or confirm and the owner
      is told;
    * every other tap (approvals, done, estimates) logs the person's GPS with
      the event only; it never touches the car's location.
    Returns a message when the move is held back, else ""."""
    if action not in GPS_ACTIONS:
        return ""
    car = _car_for(j, snap, tid)
    if car is None:
        return ""
    try:
        here = (float(form.get("lat", "")), float(form.get("lng", "")))
        acc = float(form.get("acc") or 0)
        if not (-90 <= here[0] <= 90 and -180 <= here[1] <= 180):
            raise ValueError
    except ValueError:
        j.db.log("gps_missing", car_id=car.id, person=p.name, action=action)
        return ""
    is_move = tid.startswith("job:") and action in MOVE_ACTIONS
    j.db.log("gps", car_id=car.id, person=p.name, action=action, lat=here[0], lng=here[1], accuracy_m=acc,
             moves_car=is_move)
    if not is_move:
        return ""
    from .carmap import _match, locations
    jb = next(x for x in j.db.jobs() if x["id"] == int(tid.split(":")[1]))
    place_name = jb["from_loc"] if action == "picked_up" else jb["to_loc"]
    place = _match([x for x in locations(j) if x.get("lat") is not None], place_name)
    if place is not None:
        d = meters(here, (place["lat"], place["lng"]))
        if d > MATCH_METERS + min(acc, 200):
            why = f"phone was {d / 1609:.1f} mi from {place['name']}"
            j.db.put(f"move_flag:{jb['id']}", json.dumps({"action": action, "why": why, "lat": here[0],
                                                          "lng": here[1]}))
            j.db.log("move_flagged", car_id=car.id, job_id=jb["id"], person=p.name, action=action, why=why)
            return (f"Not saved: your phone is {d / 1609:.1f} miles from {place['name']}. Tap again when you're "
                    f"at the car. If you are at the car, tap \"I'm at the car\" and a manager will check it.")
    j._write_car(car, {"gps_lat": round(here[0], 6), "gps_lng": round(here[1], 6), "gps_at": j.now(),
                       "gps_by": f"{p.name} ({action.replace('_', ' ')})"}, p.name, "gps")
    return ""


GPS_JS = """<script>
document.querySelectorAll('form[data-gps]').forEach(function(f){
  f.addEventListener('submit',function(e){
    if(f.dataset.done||!navigator.geolocation)return;
    e.preventDefault();var b=e.submitter;
    function go(){f.dataset.done=1;if(b){var h=document.createElement('input');h.type='hidden';h.name=b.name;h.value=b.value;f.appendChild(h);}f.submit();}
    navigator.geolocation.getCurrentPosition(function(p){
      f.lat.value=p.coords.latitude;f.lng.value=p.coords.longitude;f.acc.value=p.coords.accuracy;go();
    },go,{enableHighAccuracy:true,timeout:6000,maximumAge:60000});
  });
});
</script>"""


# ---- page -----------------------------------------------------------------------------
from .teamasks import CSS as TEAMASK_CSS, GROUP as ASK_GROUP  # noqa: E402

CSS = """body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d1d1f}
header{background:#14365d;color:#fff;padding:14px 16px}header h1{font-size:19px;margin:0}
header p{margin:4px 0 0;font-size:13px;opacity:.85}main{padding:10px;max-width:640px;margin:auto}
h2{font-size:14px;text-transform:uppercase;letter-spacing:.04em;color:#555;margin:18px 4px 6px}
.card{background:#fff;border-radius:10px;padding:12px;margin:8px 0;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.card.urgent{border-left:4px solid #c62828}.t{font-weight:600}.d{font-size:14px;color:#444;margin:4px 0 8px;white-space:pre-line}
button{font-size:15px;padding:9px 12px;margin:3px 4px 3px 0;border-radius:8px;border:1px solid #14365d;background:#fff;color:#14365d}
button.go{background:#14365d;color:#fff}input,select{font-size:15px;padding:7px;margin:3px 0;width:100%;box-sizing:border-box}
.pics img{height:64px;margin:2px;border-radius:4px}.flash{background:#e8f5e9;padding:10px;border-radius:8px}
.empty{text-align:center;color:#666;padding:40px 0}
a.btn{display:flex;align-items:center;justify-content:center;box-sizing:border-box;text-align:center;font-size:16px;font-weight:600;padding:11px;margin:6px 0 2px;border-radius:8px;text-decoration:none}
a.btn.go{background:#14365d;color:#fff}
summary{font-size:15px;color:#14365d;font-weight:600;padding:6px 0;cursor:pointer}
.counts{display:flex;flex-wrap:wrap;gap:6px;margin:10px 4px}.counts span{background:#fff;border-radius:14px;padding:3px 9px;font-size:12px;white-space:nowrap}
.counts .u{background:#fdecea;color:#c62828}
.tag{font-size:12px;color:#666;margin-bottom:2px}.tag b{color:#14365d;font-size:13px}
.why{font-size:13px;font-weight:600;color:#1b5e20;background:#e8f5e9;border-radius:6px;padding:3px 7px;margin:5px 0 2px;display:inline-block}
.why.z{color:#666;background:#eee;font-weight:400}
.card.waits{border-left:4px solid #ef6c00}.wait{font-size:13px;font-weight:700;color:#8a3b00;background:#fff3e0;border-radius:6px;padding:3px 7px;margin:5px 4px 2px 0;display:inline-block}
details.more{margin-top:14px}summary.morebtn{display:block;text-align:center;background:#fff;border:1px solid #14365d;color:#14365d;border-radius:10px;padding:12px;font-size:16px;list-style:none}
summary.morebtn::-webkit-details-marker{display:none}details.more[open] summary.morebtn{margin-bottom:6px}.how{font-size:12px;color:#666;margin:0 4px 6px}
.js{margin:6px 0 4px;font-size:13px;color:#555}.segs{display:flex;gap:6px;margin:4px 0 2px}.segs button{flex:1;margin:2px 0}
button.on{background:#1a4fb5;border-color:#1a4fb5;color:#fff}button.big{display:block;width:100%;font-size:17px;padding:13px;
font-weight:600;margin:8px 0 4px}details.act>summary{display:block;text-align:center;background:#14365d;color:#fff;
border-radius:10px;padding:13px;font-size:17px;margin:8px 0 4px;list-style:none}details.act>summary::-webkit-details-marker{display:none}
details.act[open]>summary{background:#fff;color:#14365d;border:1px solid #14365d}""" + JS.TAG_CSS


def _card(j: "Jimmy", snap: Snapshot, p: Person, base: str, t: Task, n_tasks: int, car_key: str = "") -> list[str]:
    """One task card. car_key: the card is on the one-car view (/t/<code>/car/<stock>), so its
    form posts back there and the person returns to their list once nothing is left on that car."""
    from . import blocking
    from .priority import minutes_text
    html: list[str] = []
    from . import listfind
    car = _task_car(j, snap, t) if p.kind == "team" or t.id.startswith("step:") else None
    find = listfind.attrs(car, f"{t.group} {t.title} {t.detail[:300]}", p.kind == "team", t.group)
    if p.kind != "team":
        car = None  # (vendors: only for the words above, never a link to the car page)
    html.append(f"<div class='card{' urgent' if t.urgent else ' waits' if blocking.tag(t, p) else ''}'{find}><div class=tag>"
                f"{'<b>#' + str(t.rank) + '</b> · ' if t.to_do and t.rank else ''}{escape(t.group)}"
                f"{' · ' + minutes_text(t.minutes) if t.minutes and t.actions else ''}</div>"
                f"<div class=t>{escape(t.title)}</div>")
    if t.status:
        rest = t.status_line.removeprefix(t.status).strip(" ·")
        html.append(f"<div class=js><span class='tg{' ' + t.status_tone if t.status_tone else ''}'>"
                    f"{escape(t.status)}</span> <small>{escape(rest)}</small></div>")
    waits = blocking.tag(t, p)  # someone else is waiting on this (Marc, Dec 13)
    if waits:
        html.append(f"<div class=wait>&#9203; {escape(waits)}</div>")
    why = t.why if p.kind == "team" else t.when  # vendors never see Glenside's dollars
    if why:
        html.append(f"<div class='why{' z' if not t.score else ''}'>{escape(why)}</div>")
    if t.detail:
        html.append(f"<div class=d>{escape(t.detail)}</div>")
    if t.photos:
        html.append("<div class=pics>")
        for ph in t.photos[:8]:
            src = j.photo_store.url(ph["storage_key"]) or f"{base}/photo/{ph['id']}"
            html.append(f"<a href='{escape(src)}'><img src='{escape(src)}' alt='{ph['phase']}'></a>")
        html.append("</div>")
    if t.images:
        html.append("<div class=pics>" + "".join(
            f"<a href='{escape(u)}'><img src='{escape(u)}' alt='the paper'></a>" for u in t.images[:4]) + "</div>")
    if car is not None and not t.href:
        from . import carpage
        html.append(f"<div style='font-size:13px;margin:2px 0 6px'><a href='{escape(carpage.path(j.cfg, car))}"
                    f"?me={escape(code(j.cfg, p.name, j.db))}'>Car page ›</a></div>")
    for label, ref in t.files:
        html.append(f"<div><a href='{base}/file/{escape(ref)}'>{escape(label)}</a></div>")
    if t.href:  # done on the car page (inspections)
        html.append(f"<a class='btn go' href='{escape(t.href)}'>{escape(t.actions[0][1] if t.actions else 'Open')} ›</a>")
    elif t.actions:
        gps = any(a in GPS_ACTIONS for a, _ in t.actions) and t.id.split(":")[0] in ("job", "step")
        html.append(f"<form method=post action='{base}/act' enctype='multipart/form-data'"
                    f"{' data-gps=1' if gps else ''}><input type=hidden name=task value='{escape(t.id)}'>"
                    + (f"<input type=hidden name=for value='{escape(t.for_name)}'>" if t.for_name else "")
                    + (f"<input type=hidden name=car value='{escape(car_key)}'>" if car_key else "")
                    + ("<input type=hidden name=lat><input type=hidden name=lng><input type=hidden name=acc>"
                       if gps else ""))
        if t.form == "job":
            html += _job_form(j, snap, t)
        elif t.form == "answer":
            html.append("<textarea name=answer placeholder='Your answer (goes back to them"
                        + (" and on the car" if car is not None else "") + ")'></textarea>")
        elif t.form:
            label = {"estimate": "Send estimate", "done": "Done, new date or invoice", "photos": "Add photos or invoice",
                     "before": "Add before photos", "order": "Mark ordered", "invoice": "Send final invoice"}[t.form]
            vend = p.kind == "vendor"  # vendors: the main action is a big button, the #1 card already open (Dec 17)
            html.append(f"<details{' class=act' if vend else ''}{' open' if n_tasks <= 3 or (vend and t.rank == 1) else ''}>"
                        f"<summary>{label}</summary>")
        if t.form == "estimate":
            html.append("<input name=amount inputmode=decimal placeholder='Estimate total $' required>"
                        "<input name=note placeholder='Work to be done'>"
                        "<label>Estimate (PDF or photo)</label>"
                        "<input type=file name=estimate_file accept='image/*,application/pdf'>"
                        "<label>Before photos</label>"
                        "<input type=file name=files accept='image/*' multiple>")
        elif t.form == "before":
            html.append("<label>Before photos</label>"
                        "<input type=file name=files accept='image/*' multiple required>")
        elif t.form in ("done", "photos"):
            html.append("<label>Completed photos</label>"
                        "<input type=file name=files accept='image/*' multiple>")
            if t.form == "done":
                html.append("<input type=date name=date><select name=reason><option value=''>Reason for new "
                            "date</option><option>Parts</option><option>Waiting on Glenside</option>"
                            "<option>Backlog</option><option>Other</option></select>")
            html.append("<label>Final invoice (photo or PDF)</label>"
                        "<input type=file name=invoice_file accept='image/*,application/pdf'>")
        elif t.form == "invoice":
            html.append("<label>Final invoice (photo or PDF)</label>"
                        "<input type=file name=invoice_file accept='image/*,application/pdf' required>")
        elif t.form == "order":
            html.append("<label>Arrives</label><input type=date name=date><input name=note "
                        "placeholder='Supplier / order # (optional)'>")
        for i, (a, label) in enumerate(t.actions if t.form != "job" else []):
            nv = " formnovalidate" if a.startswith("status=") else ""
            html.append(f"<button name=action value='{escape(a)}' class='{'go' if i == 0 else ''}'{nv}>{escape(label)}"
                        f"</button>")
        if t.form and t.form not in ("answer", "job"):
            html.append("</details>")
        if p.kind == "vendor" and t.id.startswith("step:"):  # Marc, Dec 18: vendors can leave Glenside a note
            html.append("<details><summary>Note to Glenside</summary>"
                        "<textarea name=vnote maxlength=1000 placeholder='Anything Glenside should know about this car'>"
                        "</textarea><button name=action value=vnote formnovalidate>Send note</button></details>")
        html.append("</form>")
    html.append("</div>")
    return html


def _job_form(j: "Jimmy", snap: Snapshot, t: Task) -> list[str]:
    """A vendor's job card (Marc, Dec 17: fewer choices): one big button for the next step (Car's here, then
    Working on it, then Done with completed photos), and everything else under "Something else"."""
    now = t.status
    started = now in (JS.WORKING, JS.PARTS, JS.GLENSIDE)

    def seg(key: str, label: str, words: str, cls: str = "") -> str:
        return (f"<button name=action value='status={key}' formnovalidate class='{cls}{' on' if now == label else ''}'>"
                f"{escape(words)}</button>")
    out = []
    if not started:
        out.append(seg("working", JS.WORKING, "Working on it", "go big") if now == JS.CAR_HERE
                   else seg("here", JS.CAR_HERE, "Car's here", "go big"))
    out.append(
        f"<details class=act{' open' if started else ''}><summary>Done: add completed photos</summary>"
        "<label>Completed photos</label><input type=file name=files accept='image/*' multiple>"
        "<label>Final invoice (photo or PDF, optional)</label>"
        "<input type=file name=invoice_file accept='image/*,application/pdf'>"
        "<button name=action value=done class='go big'>Done</button>"
        "<button name=action value=invoice>Send just the final invoice</button></details>")
    primary = "" if started else ("working" if now == JS.CAR_HERE else "here")
    others = "".join(seg(k, lbl, w) for k, lbl, w in (("here", JS.CAR_HERE, "Car's here"), ("working", JS.WORKING, "Working on it"))
                     if k != primary and lbl != now)
    out.append(
        "<details><summary>Something else</summary>"
        + (f"<div class=segs>{others}</div>" if others else "")
        + "<p class=how style='margin:8px 0 2px'><b>Waiting on something?</b></p>"
        "<input name=what maxlength=200 placeholder='What? (which part, keys, title, an answer...)'>"
        "<label>Part arrives (if you know)</label><input type=date name=eta>"
        f"<button name=action value='status=parts' formnovalidate{' class=on' if now == JS.PARTS else ''}>"
        "Waiting on parts</button>"
        f"<button name=action value='status=glenside' formnovalidate{' class=on' if now == JS.GLENSIDE else ''}>"
        "Waiting on Glenside</button>"
        "<p class=how style='margin:10px 0 2px'><b>Need a new date?</b></p>"
        "<input type=date name=date><select name=reason><option value=''>Reason for new date</option>"
        "<option>Parts</option><option>Waiting on Glenside</option><option>Backlog</option><option>Other</option>"
        "</select><button name=action value=newdate>New date</button>"
        "<p class=how style='margin:10px 0 2px'><b>Found more work or a problem?</b></p>"
        "<input name=more_amount inputmode=decimal placeholder='Extra work $ (needs approval first)'>"
        "<input name=more_note maxlength=300 placeholder='What you found, or the problem'>"
        "<label>Photos</label><input type=file name=more_files accept='image/*' multiple>"
        "<button name=action value=more_work>Send extra-work estimate</button>"
        "<button name=action value=problem>Report a problem</button></details>")
    return out


def render(j: "Jimmy", snap: Snapshot, p: Person, base: str, flash: str = "", preview: bool = False) -> str:
    """base is the page's own path, /t/<code>. preview: an owner or manager looking at it through
    "View as vendor" (vendorview.py): nothing is written (no page_opened, the tour isn't marked seen)."""
    from . import blocking, bundles, priority
    every = priority.rank(j, snap, tasks_for(j, snap, p), p)  # most money first (automatic prioritization)
    nxt = [t for t in every if t.actions][:1]
    tasks = bundles.wrap(every, p)  # a pile of the same work is one card (Marc, Dec 22)
    html = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=apple-mobile-web-app-capable content=yes><meta name=mobile-web-app-capable content=yes>"
            f"<meta name=apple-mobile-web-app-title content='Jimmy'><title>Jimmy: {escape(p.name)}</title><style>{CSS}{TEAMASK_CSS}</style></head><body>"
            f"<header>{AVATAR}<h1>{escape(p.name)}: today's list</h1><p>Glenside Auto Sales · {fmt_date(j.today())} · "
            f"{len(tasks)} item{'s' if len(tasks) != 1 else ''}</p></header><main>"]
    from . import listfind  # pinned: filter this list, find any car (team only), the run list (Dec 22)
    html.append(listfind.bar(j, snap, p, base, len(tasks)))
    if flash:
        html.append(f"<p class=flash>{escape(flash)}</p>")
    from . import training as _training  # the video link at the top (Marc, Dec 16)
    html.append(_training.top_link(p, j))
    if p.kind == "team":
        html.append(_training.list_link(p).replace("margin:6px 0 10px", "margin:0 0 10px;text-align:center"))
    if p.kind == "team":
        from . import cover
        html.append(cover.banner(j, p))
    else:  # vendors: proof of insurance, until a current certificate is on file (agreement.py)
        from . import agreement
        html.append(agreement.todo_card(j, p, base))
        # where final invoices go is on each Final invoice card (Marc, Dec 17: no wall of text on top)
    if tasks and p.kind == "team":  # vendors: "Start here" already says it (Marc, Dec 17)
        html.append(listfind.chips(every, sum(1 for t in tasks if t.urgent)))
    if not tasks:
        from . import training as _tr
        html.append(shell.empty("check", "All done", "Nothing on your list right now. Jimmy "
                                + ("emails" if _tr.email_only(p, j) else "texts") + " you if something new needs you.", good=True))
    html.append(f"<style>{priority.NEXT_CSS}{bundles.CSS}</style><div class=lflist>" +
                priority.next_html(j, p, nxt + [t for t in tasks if t.to_do and t is not nxt[0]
                                                and nxt[0] not in getattr(t, 'items', ())] if nxt else []))
    if p.kind == "team":  # their role profile (People page)
        from . import people
        ft = people.focus_text(j, p)
        html.append(f"<p class=how>Your role: <b>{escape(people.profile(j, p)['title'])}</b>"
                    + (f". You watch for {escape(ft)}, so those move up your list." if ft else ".") + "</p>")  # "Do this next" for their role
    if any(t.id.startswith("job:") for t in every):
        html.append("<p class=flash style='background:#fff4e5'>Tap <b>Picked up</b> or <b>Delivered</b> only when "
                    "you're at the car. Your phone's location is checked against the pickup or drop-off spot.</p>")
    # one list in Jimmy's order: what costs the most if it waits, per minute of your time, comes first
    # (items with nothing to tap stay at the bottom)
    from .priority import minutes_text
    groups = {"Do these in order, top first": [t for t in tasks if t.to_do], "For your info": [t for t in tasks if not t.to_do]}
    # Marc, Dec 11: a long list is daunting. Show the top few; the rest wait at the bottom behind one button
    # (search still finds any car). Finish one and the next moves up the next time the page opens.
    top_n = max(int(j.cfg.page_top_tasks or 0), 1)
    acts = groups["Do these in order, top first"]
    hidden = len(acts) - top_n if len(acts) > top_n else 0
    more_open = False
    for g, ts in groups.items():
        if not ts:
            continue
        if g == "For your info" and hidden and not more_open:
            more_open = True
            html.append(_more_summary(hidden, len(ts), p))
        html.append(f"<h2>{escape(g)} ({len(ts)})</h2>")
        if g == "Do these in order, top first":
            html.append("<p class=how><b>Your most important task is always #1 at the top.</b> Jimmy re-sorts this "
                        "list every time you open it" + (" by what it costs us if it waits (every day a car sits is "
                        f"{_m(priority.day_cost(j.cfg))}, a missed sale is a week) for the time it takes you." if p.kind == "team"
                        else " by what Glenside needs first.") + "</p>")
            nw = sum(1 for t in ts if blocking.tag(t, p) and t.group != ASK_GROUP)
            if nw:
                html.append(f"<p class=how><b>{nw} {'item has' if nw == 1 else 'items have'} someone waiting on "
                            f"{'it' if nw == 1 else 'them'}</b>, so {'it sits' if nw == 1 else 'they sit'} at the top"
                            + (", most dollars first." if p.kind == "team" else ".") + "</p>")
        if g == "Do these in order, top first" and hidden:
            html.append(f"<p class=how>Showing your top {top_n}. Finish one and the next moves up. "
                        f"The other {hidden} are at the bottom.</p>")
        for t in ts:
            if g == "Do these in order, top first" and t.rank == top_n + 1:
                more_open = True
                html.append(_more_summary(hidden, len(groups["For your info"]), p))
            html.extend(bundles.card(j, snap, p, base, t, len(tasks)) if isinstance(t, bundles.Bundle)
                        else _card(j, snap, p, base, t, len(tasks)))
    if more_open:
        html.append("</details>")
    html.append("</div>")  # .lflist
    if p.kind == "team":  # asks between teammates (vendors never see these)
        from . import teamasks
        html.append(teamasks.waiting_html(j, snap, p) + teamasks.ask_form(j, snap, p, base))
    from . import assign
    if assign.can_manage(j, p):
        offn = sum(1 for c in snap.cars if c.off_track == "Yes" and c.status != SOLD)
        html.append(f"<p style='text-align:center'><a href='{base}/board'>Recon board: {offn} car"
                    f"{'s' if offn != 1 else ''} off track</a></p>")
        from . import cover
        nout = len(cover.active(j))
        html.append(f"<p style='text-align:center'><a href='{base}/cover'>Who's covering"
                    f"{f': {nout} out today' if nout else ''}</a> (sick day, vacation, new role)</p>")
    from . import costs  # small recon costs and receipts (Dec 17): Costs duty, managers, owners
    html.append(costs.link_line(j, p, base))
    from . import fixloc  # move a car whose location is wrong (Dec 21): the whole team
    html.append(fixloc.link_line(p, base))
    from . import tofinish  # cars missing a location, run date or check (Dec 31): the whole team
    html.append(tofinish.link_line(j, snap, p, base))
    if p.kind in ("team", "vendor"):  # "how do I ...?" (help.py; vendors too since Dec 17)
        from . import help as help_
        html.append(help_.staff_box(base, p))
    from . import training  # the 2-minute "how Jimmy works" video, for staff and vendors (Dec 15)
    html.append(training.link_card(p, j))
    from . import overview  # "What Jimmy does": every feature in plain words (Dec 16)
    html.append(overview.link_line(p))
    if p.kind == "team":
        from . import auction, notthere  # cars due at the auction that aren't there yet (Dec 21)
        away = notthere.link_text(j, snap)
        html.append(f"<p style='text-align:center'><a href='{base}/auction'>Auction list for "
                    f"{fmt_date(auction.sale_for(j))}</a>"
                    + (f" · <a href='{base}/auction/missing'>{escape(away)}</a>" if away else "") + "</p>")
    from . import onboarding  # first-time walkthrough for the person's role (Dec 16); reopens from #tour
    html.append(onboarding.again_link())
    html.append("<p style='font-size:12px;color:#777;text-align:center;margin:24px 0'>This link is just for you. "
                "This page always has the same address: bookmark it or add it to your home screen. "
                + ("Replying to Jimmy's emails works too." if training.email_only(p, j) else "Texting Jimmy still works too.")
                + "</p></main>" + FOOTER + GPS_JS + SPEECH_JS + bundles.JS + listfind.JS + shell.staff_extras()
                + onboarding.html(j, onboarding.kind_for(p), p.name, f"{base}/tour", mark=not preview,
                                  email=training.email_only(p, j)) + "</body></html>")
    if not preview:
        j.db.log("page_opened", person=p.name, tasks=len(tasks))
    return "".join(html)


def car_tasks(j: "Jimmy", snap: Snapshot, p: Person, car: Any) -> list[Task]:
    """This person's items on one car that still need a tap (vendors: only their own steps)."""
    from . import priority
    ts = [t for t in tasks_for(j, snap, p) if t.actions and getattr(_task_car(j, snap, t), "id", None) == car.id]
    return priority.rank(j, snap, ts, p) if ts else []


def render_car(j: "Jimmy", snap: Snapshot, p: Person, base: str, car: Any, tasks: list[Task], flash: str = "",
               preview: bool = False) -> str:
    """The one-car view a car text links to: just this person's items on this car, then back to their list.
    base is the person's page, /t/<code>."""
    key = car_key(car)
    n_all = len(tasks_for(j, snap, p))
    html = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=apple-mobile-web-app-title content='Jimmy'><title>Jimmy: {escape(car.label)}</title>"
            f"<style>{CSS}{TEAMASK_CSS}</style></head><body>"
            f"<header>{AVATAR}<h1>{escape(car.label)}</h1><p>{escape(p.name)} · Glenside Auto Sales · "
            f"{fmt_date(j.today())}</p></header><main>"
            f"<p><a href='{base}'>&lsaquo; Back to my list ({n_all} item{'s' if n_all != 1 else ''})</a></p>"]
    if flash:
        html.append(f"<p class=flash>{escape(flash)}</p>")
    html.append(f"<p class=how>Just your item{'s' if len(tasks) != 1 else ''} on this car (stock {escape(car.stock or '')}, "
                "the last 6 of the VIN). When you finish, Jimmy takes you back to your list.</p>")
    for t in tasks:
        html.extend(_card(j, snap, p, base, t, len(tasks), key))
    html.append(f"<a class=btn style='margin-top:14px;background:#fff;border:1px solid #14365d;color:#14365d' href='{base}'>"
                "Back to my list</a></main>" + FOOTER + GPS_JS + SPEECH_JS + shell.staff_extras() + "</body></html>")
    if not preview:
        j.db.log("page_opened", person=p.name, tasks=len(tasks), car_id=car.id, view="car")
    return "".join(html)


def _more_summary(hidden: int, info: int, p: Person) -> str:
    """The one button that opens the rest of the list (lower priority tasks, then FYIs)."""
    parts = [f"{hidden} more task{'s' if hidden != 1 else ''}"] if hidden else []
    if info:
        parts.append(f"{info} for your info")
    return ("<details class=more><summary class=morebtn>Show " + " and ".join(parts) + "</summary>"
            "<p class=how>Lower on Jimmy's list for now." + (" Looking for a certain car? Use Find a car at the top."
                                                              if p.kind == "team" else "") + "</p>")


def summary(j: "Jimmy", snap: Snapshot, p: Person) -> tuple[int, int]:
    from . import bundles
    return bundles.summary(j, snap, p)
