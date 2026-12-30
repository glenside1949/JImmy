"""Check-in and final inspections (Marc, Dec 11).

Built into each car's Jimmy page, phone first, with the same mic and photo
upload as the rest of Jimmy, using the categories of Glenside's Kintone
Check-In Inspection form: Body Damage, PDR, Glass, Upholstery, Mechanical,
Fluids, Wheels and Detail, each Pass or Fail with details and photos, plus
Parts (Yes/No) and Inventory Review Notes.

Rules kept from the Kintone form:
* Every Fail needs details. Body Damage, PDR, Glass and Wheels Fails also need a photo unless the car
  isn't here; the other photos are optional (Dec 21).
* At check-in every Fail also needs who does it (a vendor or our own people) and a due date, or it can't be
  saved. A car that may go back (arbitration, major mechanical) can be saved without them (Dec 22).
* A major mechanical issue goes to the buyer, who decides whether the car goes
  back (Jimmy texts them; it counts as urgent).

What Jimmy does with it:
* Check-in. Next to each Fail is a vendor box, filled in with Jimmy's top pick
  for that kind of work (assign.suggest). On save each Fail becomes a recon
  step on the car with that vendor, the details and the photos, and the steps
  are planned back from the Target Run Date right away. The vendor is told when
  the form is saved, unless the car may go back (arbitration, major mechanical):
  then its manager sends the step with one tap. Parts = Yes becomes a
  Parts step for the Parts department (Joey). A Fail whose kind of step is
  already open on the car is added to that step's notes instead.
* Final check, done when recon is finished, before the Manheim run. Same form,
  plus the walkaround video (required): recorded or picked on the phone and
  sent straight to Cloudflare Stream (jimmy/walkaround.py), or a YouTube link. The check can be saved
  while the phone is still sending: it then counts as a pass only once the video is in. Any Fail adds a redo step
  (the vendor who did that work first is filled in) and puts the car off
  track until a new final check passes.

Waiting lists: a car newly stocked in Kintone is "Waiting for check-in
inspection" until someone does it; a car whose recon is all done is "Waiting
for final inspection". Both show on the recon board and the dashboard, and on
the list of whoever has the Check-in Inspector / Final Inspector role (Team
tab Role, or the Team tab "Inspects" column, or ticked on the People page).
Both are ranked by Automatic Prioritization like everything else.

Inspections live in Jimmy's database (table `inspections`, photos in the
photos table). Kintone gets only the new recon step rows, plus one-line
results and the video link once those fields are added there (lean Kintone:
fields checkin_inspection, final_inspection, walkaround_video).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select

from . import photos as P
from . import templates as T
from .db import _row, metadata
from .models import DONE, IN_STOCK, LOC_AUCTION, NOT_SCHEDULED, PENDING, Car, Person, Snapshot, Step
from .util import fmt_date, local

if TYPE_CHECKING:
    from .engine import Jimmy

CHECKIN, FINAL = "checkin", "final"
NAMES = {CHECKIN: "Check-in inspection", FINAL: "Final inspection"}
ROLE_NAMES = {CHECKIN: "Check-in Inspector", FINAL: "Final Inspector"}
# (form key, label) in the order of the Kintone form
CATEGORIES = [("body", "Body Damage"), ("pdr", "PDR"), ("glass", "Glass"), ("upholstery", "Upholstery"),
              ("mechanical", "Mechanical"), ("fluids", "Fluids"), ("wheels", "Wheels"), ("detail", "Detail")]
LABEL = dict(CATEGORIES)
# where new steps go in the car's list: parts first, detail last
STEP_RANK = {"parts": 0, "detail": 2}
MAX_PHOTOS = 12  # per category
# a Fail here needs a photo (damage you can see); the rest are optional (Marc's inspector, Dec 21:
# "body work yes, detail doesn't need a photo")
PHOTO_REQUIRED = {"body", "pdr", "glass", "wheels"}

inspections = Table(
    "inspections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("car_id", String(64), index=True),
    Column("kind", String(16), index=True),  # checkin / final
    Column("inspector", String(200)),
    Column("outcome", String(8)),  # pass / fail / sending (all passed, walkaround video
    # still on its way from the phone: not a pass yet) / replaced (a newer check came before its video did)
    Column("car_present", Integer),
    Column("results", Text),  # JSON: key -> {result, details, vendor, photos, step_id}
    Column("parts", String(4)),  # Yes / No
    Column("notes", Text),  # Inventory Review Notes
    Column("video_url", String(400)),
    Column("major_mech", Integer),
)


# ---- storage ----------------------------------------------------------------------
def all_rows(j: "Jimmy", car_id: str | None = None) -> list[dict]:
    from . import speed
    return _all_rows(j, car_id) if car_id else speed.rows("inspections", lambda: _all_rows(j))


def _all_rows(j: "Jimmy", car_id: str | None = None) -> list[dict]:
    q = select(inspections).order_by(inspections.c.id)
    if car_id:
        q = q.where(inspections.c.car_id == car_id)
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(q)]
    for r in rows:
        r["results"] = json.loads(r["results"] or "{}")
    return rows


def _by_car(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(str(r.get("car_id")), []).append(r)
    return out


def latest(j: "Jimmy") -> dict[str, dict[str, dict]]:
    """car_id -> {"checkin": newest row, "final": newest row}."""
    from . import cameback
    out: dict[str, dict[str, dict]] = {}
    for r in cameback.still_counts(j, all_rows(j)):  # not the ones from before an undone sale
        out.setdefault(r["car_id"], {})[r["kind"]] = r
    return out


# ---- who does them ------------------------------------------------------------------
def does(j: "Jimmy", p: Person | None, kind: str) -> bool:
    """Has the Check-in Inspector / Final Inspector role (Team tab Role or Inspects
    column, or ticked on the People page)."""
    if p is None or p.kind != "team" or p.contact_status == "Inactive":
        return False
    if p.tags:  # role tags set on People (jimmy/roles.py, Dec 17): one role covers both checks
        return "Check In / Final Check" in p.tags
    role = (p.role or "").lower().replace("checkin", "check-in")
    if role == "inspector" or role == f"{'check-in' if kind == CHECKIN else 'final'} inspector":
        return True
    col = (p.inspects or "").lower().replace("checkin", "check-in")
    if "both" in col or "all" in col or (("check" in col) if kind == CHECKIN else ("final" in col)):
        return True
    from . import people
    return kind in (people.profile(j, p).get("inspects") or [])


def inspectors(j: "Jimmy", snap: Snapshot, kind: str) -> list[Person]:
    return [p for p in snap.team if does(j, p, kind)]


def can_inspect(j: "Jimmy", p: Person | None, kind: str) -> bool:
    """Inspectors, plus managers and owners (anyone can cover a check-in)."""
    if p is None or p.kind != "team":
        return False
    return does(j, p, kind) or (p.role or "").lower() in ("manager", "owner")


# ---- who's waiting ------------------------------------------------------------------
def _start(j: "Jimmy") -> date | None:
    try:
        return date.fromisoformat(j.cfg.inspections_start.strip()) if j.cfg.inspections_start.strip() else None
    except ValueError:
        return None


def _ts_date(j: "Jimmy", ts: Any) -> date | None:
    return local(j.cfg, ts).date() if ts else None


def needs_checkin(j: "Jimmy", car: Car, last: dict[str, dict] | None = None) -> bool:
    """Newly stocked: in stock, never checked in (here or in Kintone), and either no
    recon steps yet or stocked on/after JIMMY_INSPECTIONS_START."""
    last = last or {}
    if car.status != IN_STOCK or car.location_type == LOC_AUCTION:
        return False
    if last.get(CHECKIN) or last.get(FINAL):
        return False
    from . import cameback
    if cameback.last(j, car.id):  # its sale was undone: checked in again, whatever was done before
        return True
    if car.checkin_inspection:
        return False
    start = _start(j)
    return not car.steps or bool(start and car.purchase_date and car.purchase_date >= start)


def needs_final(j: "Jimmy", car: Car, last: dict[str, dict] | None = None) -> bool:
    """Recon all done and no passing final check since the last step finished."""
    last = last or {}
    if car.status not in (IN_STOCK, PENDING) or car.location_type == LOC_AUCTION:
        return False
    if car.open_steps() or needs_checkin(j, car, last):
        return False
    if not car.steps and not last.get(CHECKIN) and not car.checkin_inspection:
        return False
    fin = last.get(FINAL)
    if not fin or fin["outcome"] != "pass":
        return True
    passed = _ts_date(j, fin["ts"])
    return any(s.completed and passed and s.completed > passed for s in car.steps)


def waiting(j: "Jimmy", snap: Snapshot, kind: str) -> list[Car]:
    last = latest(j)
    test = needs_checkin if kind == CHECKIN else needs_final
    cars = [c for c in snap.cars if test(j, c, last.get(c.id, {}))]
    if kind == CHECKIN:
        return sorted(cars, key=lambda c: (c.purchase_date or date.max, c.stock))
    return sorted(cars, key=lambda c: (c.target_sale or date.max, c.stock))


def final_fail(j: "Jimmy", car: Car) -> str:
    """Why the car is off track because of its final check, or ''."""
    from .speed import active, memo
    mine = memo("inspections_by_car", lambda: _by_car(all_rows(j))).get(str(car.id), []) if active() \
        else all_rows(j, car.id)
    from . import cameback
    rows = [r for r in cameback.still_counts(j, mine) if r["kind"] == FINAL and r["outcome"] in ("pass", "fail")]  # not one still waiting for its video
    if not rows or rows[-1]["outcome"] != "fail":
        return ""
    r = rows[-1]
    bad = [LABEL.get(k, k) for k, v in r["results"].items() if v.get("result") == "fail"]
    return f"failed final check {fmt_date(_ts_date(j, r['ts']))}: {', '.join(bad)}"


# ---- YouTube link ---------------------------------------------------------------------
_YT = re.compile(r"^(?:https?://)?(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/|v/)"
                 r"|youtu\.be/)([A-Za-z0-9_-]{11})(?:[?&#/].*)?$")


def youtube_id(url: str) -> str:
    """The 11-character video id of a YouTube link, or '' if it isn't one."""
    m = _YT.match((url or "").strip())
    return m.group(1) if m else ""


def youtube_url(url: str) -> str:
    vid = youtube_id(url)
    return f"https://www.youtube.com/watch?v={vid}" if vid else ""


# ---- vendor box ------------------------------------------------------------------------
LEAVE = "__manager__"
DEPT = "__dept__"  # whoever does this kind of work in-house at the car's location


def step_type(j: "Jimmy", key: str) -> str:
    return j.cfg.inspection_step_types.get(LABEL[key], LABEL[key])


def vendor_choices(j: "Jimmy", snap: Snapshot, car: Car, key: str, kind: str) -> tuple[str, list[tuple[str, str]]]:
    """(the value to preselect, [(value, label)]) for a Fail's vendor box. Check-in:
    Jimmy's top pick. Final: the vendor who did that work on this car first."""
    from . import assign
    typ = step_type(j, key)
    picks = assign.suggest(j, snap, Step(id="", car_id=car.id, type=typ), limit=0)
    opts: list[tuple[str, str]] = []
    from . import roles
    dept = roles.dept_doer(j, snap, typ, car) if roles.is_dept_type(j, snap, typ) else ""
    for i, x in enumerate(picks):
        opts.append((x["vendor"], f"{'Jimmy picks ' if i == 0 else ''}{x['vendor']} ({x['why']})"))
    if dept:
        opts.append((DEPT, f"In-house: {typ} ({dept})"))
    if typ.lower() != "parts":  # our in-house people at this car's location, any step type (Marc, Dec 17)
        opts += [(v, f"In-house: {lbl}") for v, lbl in roles.inhouse_options(j, snap, car)]
    opts.append((LEAVE, "Leave it for the manager to pick" if kind == FINAL else
                 "Leave it for the manager (only if the car may go back)"))
    prior = next((s.vendor for s in reversed(car.steps) if s.type == typ and s.vendor), "")
    if kind == FINAL and prior:
        if prior not in [v for v, _ in opts]:
            opts.insert(0, (prior, prior))
        opts = [(v, (f"{prior} (did this work)" if v == prior else lbl)) for v, lbl in opts]
        return prior, opts
    if picks:
        return picks[0]["vendor"], opts
    return DEPT if dept else LEAVE if kind == FINAL else "", opts


def other_vendors(snap: Snapshot, opts: list[tuple[str, str]]) -> list[str]:
    """Every other active vendor, so an inspector can always pick one: a vendor whose kind of work isn't
    filled in on the Vendors tab isn't among Jimmy's picks (Marc's inspector, Dec 22, saw no vendors at all)."""
    have = {v for v, _ in opts}
    return sorted((v.name for v in snap.vendors if v.contact_status != "Inactive" and v.name not in have), key=str.lower)


# ---- Target Run Date at check-in (Marc, Dec 22: "I would like him to pick the actual run date") ---------
NO_RUN = "back"  # the car may go back to the seller, so it may never run


def may_go_back(form: dict[str, str]) -> bool:
    """Flagged for arbitration or a major mechanical issue: the car may never run, so a check-in can be
    saved without a run date, and its Fails without a vendor or due date."""
    return form.get("arb") == "1" or (form.get("r_mechanical") == "fail" and form.get("major_mech") == "1")


def slots(form: dict[str, str], key: str, kind: str = CHECKIN) -> list[str]:
    """The problems written under one failed category, by the ending of their form fields: 'mechanical', then
    'mechanical_2', 'mechanical_3'... Loud exhaust and a bad transmission are two jobs for two shops (Marc's
    inspector, Dec 29), so at check-in each has its own details, photos, vendor and due date."""
    if form.get(f"r_{key}") != "fail":
        return []
    more = sorted({int(m[1]) for f in form if (m := re.fullmatch(rf"d_{key}_(\d{{1,3}})", f))}) if kind == CHECKIN else []
    return [key] + [f"{key}_{n}" for n in more]


def named_slots(form: dict[str, str], key: str, kind: str = CHECKIN) -> list[tuple[str, str]]:
    """(slot, what to call it): 'Mechanical', 'Mechanical problem 2'."""
    return [(s, LABEL[key] if i == 1 else f"{LABEL[key]} problem {i}") for i, s in enumerate(slots(form, key, kind), 1)]


def problems(v: dict) -> list[dict]:
    """Every problem saved under one category's result (the first is the result itself)."""
    return [v, *(v.get("more") or [])]


def due_date(form: dict[str, str], key: str) -> date | None:
    """The due date picked for one Fail."""
    try:
        return date.fromisoformat(form.get(f"due_{key}", "").strip())
    except ValueError:
        return None


def _who_when(j: "Jimmy", form: dict[str, str]) -> list[str]:
    """Every Fail at check-in needs who does it and a due date (Marc, Dec 22), unless the car may go back."""
    from . import roles
    errs = []
    snap = None
    back = may_go_back(form)
    for key, label in [x for k, _ in CATEGORIES for x in named_slots(form, k)]:
        who = form.get(f"v_{key}", "")
        if not back:
            if who not in ("", LEAVE, DEPT) and not who.startswith(roles.INHOUSE):
                snap = snap or j.k.snapshot()
                who = who if snap.person(who) else ""
            if who in ("", LEAVE):
                errs.append(f"{label}: pick who does it")
        due = due_date(form, key)
        if due is None:
            if not back or form.get(f"due_{key}", "").strip():
                errs.append(f"{label}: pick a due date")
        elif due < j.today():
            errs.append(f"{label}: that due date has passed")
    return errs


def run_date(j: "Jimmy", car: Car | None, form: dict[str, str]) -> tuple[date | None, str]:
    """(date picked on the check-in form or None, what's wrong with it). Required, unless the car may go
    back: flagged for arbitration or a major mechanical issue."""
    from . import salecal
    v = form.get("run_date", "").strip()
    back = may_go_back(form)
    if v == NO_RUN:
        return None, "" if back else ("Target Run Date: pick a sale. No date is only for a car flagged with "
                                             "'Arbitrate this car' or a major mechanical issue")
    if not v:
        cur = salecal.effective(car.target_sale, j) if car is not None else None
        return None, "" if back or (cur and cur >= j.today()) else "Target Run Date: pick the sale"
    try:
        d = date.fromisoformat(v)
    except ValueError:
        return None, "Target Run Date: pick one from the list"
    if d < j.today():
        return None, "Target Run Date: that sale has passed"
    return d, salecal.bad_target(d, j)


def run_date_box(j: "Jimmy", car: Car) -> str:
    """The next sales to pick from; Jimmy never fills one in. A date already on the car shows and can be changed; else the inspector
    has to pick (Marc, Dec 22). Managers can change it later on the car page."""
    from . import salecal
    cur = salecal.effective(car.target_sale, j)
    if cur and cur < j.today():
        cur = None
    days: list[date] = []
    d = j.today()
    while len(days) < 6:
        s = salecal.sale_for(d, j=j)
        days.append(s)
        d = s
    if cur and cur not in days:
        days = sorted(days + [cur])
    opts = ("" if cur else "<option value='' disabled selected>Pick a sale</option>") + "".join(
        f"<option value='{x.isoformat()}' data-cut='{j.cutoff_for(x).isoformat()}'{' selected' if x == cur else ''}>{salecal.label(x)} "
        f"(done by {salecal.label(j.cutoff_for(x))} 6 PM)</option>" for x in days) + \
        f"<option value={NO_RUN}>No date: the car may go back to the seller</option>"
    return (f"<label class=lb>Target Run Date (the sale this car is aimed at)</label><select name=run_date required>{opts}"
            "</select><div class=note>Pick the actual sale. Jimmy plans every step back from it, and a manager can change it later. "
            "No date is only for a car you flag for arbitration or a major mechanical issue.</div>")


# ---- saving ----------------------------------------------------------------------------
def _recon_manager(j: "Jimmy", snap: Snapshot, inspector: Person) -> str:
    """Who manages a new vendor step: JIMMY_RECON_MANAGER, else whoever manages most
    open vendor steps now, else the inspector if they're a manager, else the owner."""
    import os
    name = os.environ.get("JIMMY_RECON_MANAGER", "").strip()
    if name and snap.person(name):
        return name
    owners = Counter(s.owner for c in snap.cars for s in c.open_steps() if s.owner and s.vendor)
    if owners:
        return owners.most_common(1)[0][0]
    if (inspector.role or "").lower() in ("manager", "owner"):
        return inspector.name
    return j.cfg.escalation_owner


def validate(j: "Jimmy", kind: str, form: dict[str, str], files: dict[str, list], car: Car | None = None) -> list[str]:
    errs = []
    absent = form.get("car_absent") == "1"
    for key, label in CATEGORIES:
        r = form.get(f"r_{key}", "")
        if r not in ("pass", "fail"):
            errs.append(f"{label}: pick Pass or Fail")
        elif r == "fail":
            for slot, name in named_slots(form, key, kind):
                if not form.get(f"d_{slot}", "").strip():
                    errs.append(f"{name}: say what failed" + (" (or remove it)" if slot != key else ""))
                if not absent and key in PHOTO_REQUIRED and not files.get(f"p_{slot}"):
                    errs.append(f"{name}: add a photo (or tick 'The car isn't here')")
    if kind == CHECKIN:
        errs += _who_when(j, form)
    if form.get("parts") not in ("Yes", "No"):
        errs.append("Parts: pick Yes or No")
    if kind == CHECKIN and form.get("arb") == "1" and not form.get("arb_reason", "").strip():
        errs.append("Arbitration: say why we're arbitrating it")
    if kind == CHECKIN and run_date(j, car, form)[1]:
        errs.append(run_date(j, car, form)[1])
    if kind == FINAL:
        from . import walkaround as W
        uid = form.get("video_uid", "").strip()
        if uid:
            row = W.by_uid(j, uid, car.id) if car is not None else None
            if row is None:
                errs.append("Walkaround video: that upload wasn't found. Pick the video again")
            elif not any(form.get(f"r_{k}") == "fail" for k, _ in CATEGORIES):
                if row["state"] == W.BROKEN or W.arrived(j, row["ref"]) == "error":
                    errs.append("Walkaround video: it can't be played. Film it again")
                elif row["inspection_id"] and any(r["id"] == row["inspection_id"] and r["outcome"] == "fail"
                                                  for r in all_rows(j, car.id)):
                    errs.append("Walkaround video: that clip is from a failed check. Film the full walkaround")
        elif not youtube_id(form.get("video", "")) and (form.get("video", "").strip() or not any(
                form.get(f"r_{k}") == "fail" for k, _ in CATEGORIES)):
            # a failed final check can be saved without the walkaround (car smoking, can't film it;
            # Marc, Dec 21); a passing one always needs it
            errs.append("Walkaround video: record or pick the video" if W.enabled(j.cfg) else
                        "Walkaround video: paste the YouTube link (youtube.com or youtu.be)")
        if car is not None:  # every known issue (CR, purchase info, check-in, arbitration) settled (Marc, Dec 17)
            from . import knownissues
            errs += knownissues.validate(j, car, form)
    return errs


def save(j: "Jimmy", snap: Snapshot, car: Car, p: Person, kind: str, form: dict[str, str],
         files: dict[str, list[tuple[bytes, str]]]) -> tuple[bool, str]:
    """Save one inspection from the car page. Returns (saved?, message to show)."""
    if kind not in (CHECKIN, FINAL):
        return False, "Unknown inspection."
    if not can_inspect(j, p, kind):
        return False, f"Only a {ROLE_NAMES[kind]} or a manager can save this."
    errs = validate(j, kind, form, files, car)
    if errs:
        j.db.log("inspection_rejected", car_id=car.id, person=p.name, kind=kind, problems=errs)
        if kind == FINAL and form.get("video_uid"):
            from . import walkaround as W
            if W.ok_uid(j, car, form["video_uid"].strip()):
                W.keep_for_form(j, form["video_uid"].strip())  # all in: kept on the form for the next try
        return False, "Not saved yet. " + "; ".join(errs)
    with j.db.engine.begin() as c:
        before = c.execute(select(inspections.c.id).order_by(inspections.c.id.desc()).limit(1)).scalar() or 0
    try:
        return _save(j, snap, car, p, kind, form, files)
    except Exception as e:  # noqa: BLE001
        # never leave half a check behind (Marc, Dec 21): undo it, keep the video, say so plainly
        with j.db.engine.begin() as c:
            ids = [r[0] for r in c.execute(select(inspections.c.id).where(inspections.c.id > before)
                                           .where(inspections.c.car_id == car.id))]
            if ids:
                c.execute(inspections.delete().where(inspections.c.id.in_(ids)))
        from . import walkaround as W
        for i in ids:
            W.detach(j, i)
        j.db.log("page_error", where=f"inspection save {car.stock}", error=f"{type(e).__name__}: {e}"[:800],
                 car_id=car.id, person=p.name, kind=kind, undone=ids)
        return False, (f"Not saved: Jimmy hit a problem ({type(e).__name__}). Nothing was kept, and your video is "
                       "still uploaded. Please try Save again; if it happens again, tell Marc.")


def undo_half_saved(j: "Jimmy") -> list[int]:
    """Once (Dec 21): checks saved before the KeyError 'recon_steps' crash have Fails with no step and
    no inspection_saved record. Remove them so the car shows as plainly waiting again; video kept."""
    flag = "fix:half_saved_inspections_dec21"
    if j.db.get(flag):
        return []
    done_ids = {(e.get("data") or {}).get("inspection") for e in j.db.events("inspection_saved")}
    gone = []
    for r in all_rows(j):
        fails = [v for v in r["results"].values() if v.get("result") == "fail"]
        if r["outcome"] == "fail" and fails and all(not v.get("step_id") for v in fails) and r["id"] not in done_ids:
            gone.append(r["id"])
    if gone:
        with j.db.engine.begin() as c:
            c.execute(inspections.delete().where(inspections.c.id.in_(gone)))
        from . import walkaround as W
        for i in gone:
            W.detach(j, i)
    j.db.log("half_saved_inspections_removed", ids=gone)
    j.db.put(flag, "1")
    return gone


def _save(j: "Jimmy", snap: Snapshot, car: Car, p: Person, kind: str, form: dict[str, str],
          files: dict[str, list[tuple[bytes, str]]]) -> tuple[bool, str]:
    absent = form.get("car_absent") == "1"
    from . import knownissues
    known = knownissues.issues(j, car) if kind == FINAL else []  # before this inspection is saved
    fails = [k for k, _ in CATEGORIES if form.get(f"r_{k}") == "fail"]
    major = "mechanical" in fails and form.get("major_mech") == "1"
    video_uid = form.get("video_uid", "").strip() if kind == FINAL else ""
    yt = youtube_id(form.get("video", "")) if kind == FINAL and not video_uid else ""
    # a passing check whose video isn't all in and playable yet is stored as "sending", not as a pass (Dec 22)
    from . import walkaround as W
    vdetails: dict | None = None
    if video_uid:
        video_uid = W.by_uid(j, video_uid, car.id)["ref"]
        vstate, d = W.probe(j, video_uid)
        vdetails = d if vstate == "ready" else None
    waits = bool(video_uid) and vdetails is None and not fails
    results = {k: {"result": form.get(f"r_{k}"), "details": form.get(f"d_{k}", "").strip()[:2000],
                   "vendor": "", "photos": 0, "step_id": ""} for k, _ in CATEGORIES}
    # each problem by its slot; a category's second and later problems are kept under its result's "more"
    found: dict[str, dict] = {k: results[k] for k in results}
    for k in fails:
        for slot in slots(form, k, kind)[1:]:
            found[slot] = {"details": form.get(f"d_{slot}", "").strip()[:2000], "vendor": "", "photos": 0, "step_id": ""}
            results[k].setdefault("more", []).append(found[slot])
    with j.db.engine.begin() as c:
        iid = c.execute(insert(inspections).values(
            ts=j.now(), car_id=car.id, kind=kind, inspector=p.name, outcome="fail" if fails else W.SENDING if waits else "pass",
            car_present=0 if absent else 1, results=json.dumps(results), parts=form.get("parts"),
            notes=form.get("notes", "").strip()[:4000], video_url="", major_mech=int(major))).inserted_primary_key[0]
    marked = knownissues.save(j, car, iid, p.name, form, known) if known else []
    n_dis = sum(1 for m in marked if m["mark"] == knownissues.DISCLOSE)
    # the car's walkaround: one public link per car for buyers at the sale (<public url>/v/<stock>)
    video = ""
    if video_uid or yt:
        # a failed check's clip (smoke, damage) is kept with it but never becomes the walkaround (Marc, Dec 21)
        video = W.attach(j, car, p.name, iid, uid=video_uid, youtube=yt, failed=bool(fails), details=vdetails)
        if video:
            with j.db.engine.begin() as c:
                c.execute(inspections.update().where(inspections.c.id == iid).values(video_url=video))

    if kind == CHECKIN:  # processing location (jimmy/procloc.py): set before the steps, so work routes by it
        from . import procloc
        procloc.stamp(j, car, form.get("checkin_loc", "") or procloc.checkin_default(j, car, p), p.name,
                      "checked in", force=bool(form.get("checkin_loc")))
        picked, _ = run_date(j, car, form)
        from . import salecal
        if picked and picked != salecal.effective(car.target_sale, j):
            from .search import write_car  # straight to Kintone, like the edit on the car page
            write_car(j, car, {"target_sale": picked}, p.name, "set at the check-in inspection")
    # each Fail becomes a recon step (several Fails of one kind of work share one step)
    tag = "Check-in" if kind == CHECKIN else "Final check"
    # at check-in each Fail names who does it, so the same work for two shops is two steps; a problem added
    # under the same category is always its own step (Dec 29)
    groups: dict[tuple[str, str, str], list[str]] = {}
    label: dict[str, str] = {}
    for k in fails:
        for slot in slots(form, k, kind):
            label[slot] = LABEL[k]
            groups.setdefault((step_type(j, k), form.get(f"v_{slot}", "") if kind == CHECKIN else "",
                               slot if slot != k else ""), []).append(slot)
    taken: set[str] = set()
    manager = _recon_manager(j, snap, p)
    made: list[str] = []
    to_vendor: list[str] = []  # steps with a vendor picked on the form: sent to them once everything is saved
    for (typ, _who, _slot), keys in groups.items():
        note = f"{tag} {fmt_date(j.today())} ({p.name}): " + " / ".join(
            f"{label[k]}: {found[k]['details']}" for k in keys)
        pick = next((form.get(f"v_{k}", "") for k in keys if form.get(f"v_{k}", "") not in ("",)), "")
        pick = "" if pick in (LEAVE, DEPT) else pick
        due = min((d for d in (due_date(form, k) for k in keys) if d), default=None) if kind == CHECKIN else None
        from . import roles
        inhouse = pick[len(roles.INHOUSE):] if pick.startswith(roles.INHOUSE) else ""
        if inhouse:
            pick = ""
        if pick and not snap.person(pick):
            pick = ""
        existing = next((s for s in car.open_steps() if s.type == typ and s.id not in taken
                         and (not s.vendor or not (pick or inhouse) or s.vendor == pick)), None) if kind == CHECKIN else None
        if existing is not None:
            taken.add(existing.id)
            if due and existing.due and existing.due != due:  # a date already promised stands
                note += f" (check-in asked for {fmt_date(due)})"
            elif due and not existing.due:
                j._write_step(car, existing, {"due": due}, p.name, f"{kind} inspection: due date")
            j._write_step(car, existing, {"notes": (existing.notes + "\n" if existing.notes else "") + note},
                          p.name, f"{kind} inspection")
            if pick and not existing.vendor:
                j._write_step(car, existing, {"vendor": pick}, p.name, f"{kind} inspection: vendor")
                to_vendor.append(existing.id)
            elif inhouse and not existing.vendor:
                roles.mark_inhouse(j, existing.id, inhouse, p.name, prev_owner=existing.owner)
                j._write_step(car, existing, {"owner": inhouse}, p.name, f"{kind} inspection: in-house {inhouse}")
            sid = existing.id
        else:
            dept = roles.dept_doer(j, snap, typ, car) if roles.is_dept_type(j, snap, typ) else ""
            owner = inhouse or (dept if (dept and not pick) else manager)
            sid = j.k.add_step(car.id, {"type": typ, "vendor": pick, "owner": owner, "notes": note,
                                        "status": NOT_SCHEDULED, **({"due": due} if due else {})})
            made.append(sid)
            taken.add(sid)
            if pick:
                to_vendor.append(sid)
            if inhouse:  # given to one in-house person by name (jimmy/roles.py)
                roles.mark_inhouse(j, sid, inhouse, p.name, prev_owner=manager)
            j.db.log("step_added", car_id=car.id, step_id=sid, actor=p.name, type=typ, vendor=pick, owner=owner,
                     source=f"{kind}_inspection", inspection=iid, notes=note,
                     due=due.isoformat() if due else "")
        for k in keys:
            found[k].update(vendor=pick, step_id=sid)
            if kind == CHECKIN and due_date(form, k):
                found[k]["due"] = due_date(form, k).isoformat()
    if form.get("parts") == "Yes":
        which = form.get("parts_notes", "").strip()[:2000] or form.get("notes", "").strip()
        parts_note = f"Parts needed ({tag.lower()} {fmt_date(j.today())}, {p.name})" + (f": {which}" if which else "")
        existing = next((s for s in car.open_steps() if s.type == "Parts"), None)
        if existing is not None:
            j._write_step(car, existing, {"notes": (existing.notes + "\n" if existing.notes else "") + parts_note},
                          p.name, f"{kind} inspection: parts")
        else:
            from . import roles
            parts_by = roles.dept_doer(j, snap, "Parts", car)  # Parts at this car's location (Dec 17)
            sid = j.k.add_step(car.id, {"type": "Parts", "vendor": "", "owner": parts_by,
                                        "notes": parts_note, "status": NOT_SCHEDULED})
            made.append(sid)
            j.db.log("step_added", car_id=car.id, step_id=sid, actor=p.name, type="Parts", vendor="",
                     owner=parts_by, source=f"{kind}_inspection", inspection=iid,
                     notes=parts_note)

    # photos: kept with the step they became (so the vendor sees them) or with the inspection
    n_photos = 0
    for k, name in [x for c, _ in CATEGORIES for x in (named_slots(form, c, kind) or [(c, LABEL[c])])]:
        for i, (blob, ctype) in enumerate(files.get(f"p_{k}", [])[:MAX_PHOTOS]):
            sid = found[k]["step_id"] or f"insp{iid}:{k}"
            key = P.key_for(car.stock, name.replace(" ", ""), f"insp{iid}", kind, i + 1, ctype)
            j.photo_store.put(key, blob, ctype)
            j.db.add_photo(car_id=car.id, step_id=sid, phase=kind, storage_key=key, content_type=ctype,
                           size=len(blob), from_person=p.name)
            found[k]["photos"] += 1
            n_photos += 1
    with j.db.engine.begin() as c:
        c.execute(inspections.update().where(inspections.c.id == iid).values(results=json.dumps(results)))

    # steps in a sensible order: parts first, detail last
    if made:
        fresh = j.k.snapshot()
        car2 = fresh.car(car.id) or car
        opened = car2.open_steps()
        want = sorted(opened, key=lambda s: (STEP_RANK.get(s.type.lower(), 1), s.order))
        if [s.id for s in want] != [s.id for s in opened] and hasattr(j.k, "reorder_steps"):
            done = [s for s in sorted(car2.steps, key=lambda s: s.order) if not s.is_open]
            try:
                j.k.reorder_steps(car2.id, [s.id for s in done + want])
            except NotImplementedError:
                pass

    # one-line result (and the video) on the car; Kintone gets them once the fields exist there
    summary = (f"Passed all {len(CATEGORIES)}" if not fails else
               f"{len(fails)} Fail{'s' if len(fails) != 1 else ''}: " + ", ".join(
                   LABEL[k] + (f" ({len(problems(results[k]))} problems)" if results[k].get("more") else "") for k in fails))
    if n_dis:
        summary += f"; {n_dis} known issue{'s' if n_dis != 1 else ''} to disclose"
    summary += f" ({fmt_date(j.today())}, {p.name})"
    if waits:  # what the car gets once the video is in (video_arrived)
        j.db.put(f"final_summary:{iid}", summary)
        summary = f"Checked, waiting for the walkaround video ({fmt_date(j.today())}, {p.name})"
    changes: dict[str, Any] = {"checkin_inspection" if kind == CHECKIN else "final_inspection": summary}
    if video:
        changes["walkaround_video"] = video
    j._write_car(car, changes, p.name, f"{kind} inspection")
    if kind == FINAL:  # an earlier check still waiting for its video no longer counts
        with j.db.engine.begin() as c:
            c.execute(inspections.update().where(inspections.c.car_id == car.id).where(inspections.c.id < iid)
                      .where(inspections.c.outcome == W.SENDING).values(outcome="replaced"))
    j.db.log("inspection_saved", car_id=car.id, person=p.name, actor=p.name, kind=kind, inspection=iid,
             outcome="fail" if fails else W.SENDING if waits else "pass", fails=[LABEL[k] for k in fails], parts=form.get("parts"),
             parts_notes=form.get("parts_notes", "").strip()[:2000],
             car_present=not absent, photos=n_photos, steps_added=made, video=video, major_mechanical=major,
             results=results, notes=form.get("notes", "").strip()[:4000],
             arbitrate=form.get("arb_reason", "").strip()[:2000] if kind == CHECKIN and form.get("arb") == "1" else "")  # the full record, for the nightly backup

    snap2 = j.k.snapshot()
    car2 = snap2.car(car.id) or car
    # "Arbitrate this car" box (Marc, Dec 15): onto the Arbitration list, buyer texted
    arb_new = None
    if kind == CHECKIN and form.get("arb") == "1":
        from . import arbitration
        _aid, arb_new = arbitration.flag(j, snap2, car2, p.name, form.get("arb_reason", ""), "check-in inspection", iid,
                                         photos=files.get(arbitration.PHOTO_FIELD, []),
                                         video_uid=form.get(arbitration.VIDEO_FIELD, ""))
    if major:
        _tell_buyer(j, snap2, car2, p, " / ".join(x["details"] for x in problems(results["mechanical"])))
    told = knownissues.alert(j, snap2, car2, p, marked, manager) if n_dis else []
    if car2.status == IN_STOCK:  # plan the new steps back from the Target Run Date now, not at the next run
        j._friday_target(car2, snap2)
    # the vendors picked on the form get the job now (before Dec 22 the steps sat at Not scheduled: no vendor was
    # told and no driver move was set up). A car that may go back (arbitration, major mechanical) waits: its
    # manager sends each step with one tap on their list.
    hold = kind == CHECKIN and (major or form.get("arb") == "1")
    sent: list[str] = []
    if not hold:
        from . import assign
        for sid in to_vendor:
            st = next((x for x in car2.steps if x.id == sid), None)
            if st is not None and st.status == NOT_SCHEDULED and st.vendor:
                assign.start(j, snap2, p, car2, st, f"picked at the {NAMES[kind].lower()}")
                sent.append(st.vendor)

    if kind == CHECKIN:
        msg = ("Check-in saved: everything passed." if not fails else
               f"Check-in saved. {len(made)} recon step{'s' if len(made) != 1 else ''} added"
               + (", planned back from the Target Run Date." if car2.target_sale else
                  ". No Target Run Date, because the car may go back. If it stays, a manager sets it on the car page."))
        if form.get("parts") == "Yes":
            from . import roles
            who = roles.dept_doer(j, snap, "Parts", car)
            msg += f" Parts is on {who.split()[0]}'s list." if who else " Parts is on the list."
    else:
        still = car2.open_steps()
        msg = ((f"Final check passed. Still open: {', '.join(x.type for x in still)}." if still else
                "Final check passed. Ready for the Manheim run.") if not fails else
               f"Final check failed: {', '.join(LABEL[k] for k in fails)}. Redo step"
               f"{'s' if len(made) != 1 else ''} added and the car is marked off track.")
        if waits:
            msg = ("Final check saved. The car passes as soon as its walkaround video is in. You can go to the next car: "
                   "just keep Jimmy open on this phone until the video is sent."
                   + (f" Still open: {', '.join(x.type for x in still)}." if still else ""))
    if sent:
        msg += f" Sent to {', '.join(dict.fromkeys(sent))}."
    elif to_vendor and hold:
        msg += " The vendors haven't been told yet, because the car may go back: the manager sends each job from their list."
    if kind == FINAL and fails:  # at the auction or past the cutoff: flagged as pulled from this run (pulled.py)
        from . import pulled
        try:
            msg += pulled.on_final_fail(j, snap2, car2, p, [LABEL[k] for k in fails])
        except Exception as e:  # noqa: BLE001  (the check itself is saved; the flag must not undo it)
            j.db.log("pulled_flag_failed", car_id=car.id, error=repr(e)[:500])
    if major:
        msg += " The buyer was told about the major mechanical issue."
    if n_dis:
        msg += (f" {n_dis} known issue{'s' if n_dis != 1 else ''} not fixed: disclosed at the sale"
                + (f", and {' and '.join(told)} {'were' if len(told) > 1 else 'was'} told." if told else "."))
    if arb_new is not None:
        from . import arbitration
        who = (arbitration.for_car(j, car.id) or {}).get("assigned_to") or "the person who handles arbitration"
        msg += (f" It's on the Arbitration list and {who} was texted." if arb_new else
                " It was already on the Arbitration list; your reason was added as a note.")
    return True, msg


def video_arrived(j: "Jimmy", row: dict, look: dict[str, str]) -> bool:
    """All of a saved check's walkaround is at Cloudflare and plays: the check now passes, and the car gets
    its public link. False = couldn't be written just now; it's put back and tried again."""
    from . import walkaround as W
    mine = all_rows(j, row["car_id"])
    r = next((x for x in mine if x["id"] == row["inspection_id"]), None)
    if r is None:
        W._update(j, row["id"], state="uploaded", inspection_id=None)
        return True
    if r["outcome"] == "fail":
        W._update(j, row["id"], state=W.FAIL_CLIP, **look)
        return True
    newer = any(x["kind"] == FINAL and x["id"] > r["id"] for x in mine)

    def flip(was: str, now: str, vstate: str) -> bool:
        with j.db.engine.begin() as c:
            n = c.execute(inspections.update().where(inspections.c.id == r["id"]).where(inspections.c.outcome == was)
                          .values(outcome=now, video_url=W.public_link(j.cfg, row["stock"]) if now == "pass" else "")).rowcount
            if n:
                c.execute(W.videos.update().where(W.videos.c.id == row["id"]).values(state=vstate, **look))
        return bool(n)
    if newer:  # a newer check stands: this video is only that old check's record
        W._update(j, row["id"], state=W.FAIL_CLIP, **look)
        return True
    if not flip(W.SENDING, "pass", "attached"):  # the phone and the hourly run at the same moment: done once
        return True
    try:
        car = j.k.snapshot().car(row["car_id"])
        if car is not None:
            j._write_car(car, {"final_inspection": j.db.get(f"final_summary:{r['id']}") or "Passed",
                               "walkaround_video": W.public_link(j.cfg, row["stock"])}, r["inspector"], "walkaround video arrived")
    except Exception as e:  # noqa: BLE001  (Kintone didn't take it)
        flip("pass", W.SENDING, W.SENDING)
        j.db.log("walkaround_finish_failed", car_id=row["car_id"], uid=row["ref"], error=repr(e)[:300])
        return False
    j.db.log("final_video_arrived", car_id=row["car_id"], person=r["inspector"], actor=r["inspector"], inspection=r["id"])
    return True


def waiting_video(rows: list[dict]) -> dict | None:
    """The car's newest final check when all it lacks is its walkaround video."""
    fin = [r for r in rows if r["kind"] == FINAL]
    return fin[-1] if fin and fin[-1]["outcome"] == "sending" else None


def _tell_buyer(j: "Jimmy", snap: Snapshot, car: Car, p: Person, details: str) -> None:
    """Kintone form: 'If a car has major mechanical issues upon inspection, you need to post
    the comment to the buyer ... so that they can advise on whether we should return it.'"""
    from . import carpage
    buyer = snap.person(car.buyer) if car.buyer else None
    if buyer is None or buyer.kind != "team":
        buyer = snap.person(j.cfg.escalation_owner)
    body = (f"{T.SIGN}: MAJOR MECHANICAL at check-in on {car.label}"
            + (f" (you bought it{' at ' + car.source if car.source else ''})" if car.buyer else "")
            + f": {details[:300]}. Found by {p.name}. Should we return it? Car page: {carpage.link(j.cfg, car)}")
    j._send(buyer, body, kind="major_mechanical", cars=[car])
    j.db.log("major_mechanical", car_id=car.id, person=buyer.name if buyer else None, actor=p.name, details=details)


# ---- page parts ------------------------------------------------------------------------
CSS = """.insp .ic{border-top:1px solid #eee;padding:10px 0}.insp .ich{display:flex;justify-content:space-between;
align-items:center;gap:8px}.insp .ich b{font-size:16px}.pf{display:flex;gap:6px}.pf label{display:block;border:1px solid #ccd;
border-radius:8px;padding:8px 12px;font-size:15px;cursor:pointer;background:#fff}.pf input{display:none}
.pf label.on.pass{background:#2e7d32;border-color:#2e7d32;color:#fff}.pf label.on.fail{background:#c62828;border-color:#c62828;color:#fff}
.icf{display:none;margin-top:8px;background:#fff7f6;border-radius:8px;padding:8px}.ic.failing .icf{display:block}
.icf label,.insp .lb{display:block;font-size:13px;color:#555;margin:6px 0 2px;font-weight:600}.insp textarea{width:100%;box-sizing:border-box;
font-size:15px;font-family:inherit;padding:7px;border:1px solid #ccd;border-radius:6px}.insp .rule{color:#c62828;font-weight:600;
font-size:13px;margin:4px 0 8px}.insp .note{font-size:12px;color:#666}.insp .vend{background:#fff;border:1px solid #f0c8c4}
.insp .due{font-size:16px;padding:7px;border:1px solid #f0c8c4;border-radius:6px;background:#fff}.insp .duew{color:#a15c00}
.insp .prob+.prob,.insp .more .prob{border-top:2px solid #f0c8c4;margin-top:12px;padding-top:8px}.insp .ph{display:flex;
justify-content:space-between;align-items:center;font-size:15px}.insp .ph button,.insp .addp{border:1px solid #c62828;background:#fff;color:#c62828;
border-radius:8px;font-size:14px;padding:7px 10px;cursor:pointer}.insp .addp{display:block;width:100%;margin-top:12px;font-size:15px;padding:10px}
.insp .miss{border:2px solid #c62828}
.insp button.save{width:100%;font-size:17px;padding:12px;margin-top:12px}.ires td{font-size:13px}
.ires .pass{color:#2e7d32;font-weight:600}.ires .fail{color:#c62828;font-weight:600}.yt{display:flex;gap:10px;align-items:center;margin:6px 0}
.yt img{width:160px;border-radius:6px}.ierr{background:#fdecea;color:#c62828;border-radius:8px;padding:8px;font-size:14px;display:none}"""

JS = """<script>(function(){document.querySelectorAll('form.insp').forEach(function(f){
function paint(){f.querySelectorAll('.ic').forEach(function(ic){var v=(ic.querySelector('input[type=radio]:checked')||{}).value;
ic.classList.toggle('failing',v=='fail');ic.querySelectorAll('.pf label').forEach(function(l){
l.classList.toggle('on',l.querySelector('input').checked)})});
f.querySelectorAll('.pf2 label').forEach(function(l){l.classList.toggle('on',l.querySelector('input').checked)});
var py=f.querySelector('input[name=parts][value=Yes]'),pn=f.querySelector('.pnotes');if(py&&pn)pn.style.display=py.checked?'block':'none';
var ab=f.querySelector('input[name=arb]'),aw=f.querySelector('.arbwhy');if(ab&&aw)aw.style.display=ab.checked?'block':'none';
var mm=f.querySelector('.majr');if(mm){var mf=f.querySelector('input[name=r_mechanical][value=fail]');mm.style.display=mf&&mf.checked?'block':'none'}
var ro=(f.querySelector('select[name=run_date]')||{}).selectedOptions,cut=ro&&ro[0]&&ro[0].dataset.cut;
f.querySelectorAll('.due').forEach(function(d){var late=cut&&d.value&&d.value>cut;if(d.value)d.classList.remove('miss');
d.parentNode.querySelector('.duew').textContent=late?'That is after '+cut.slice(5).replace('-','/').replace(/\\b0/g,'')+', when this car has to be done to make its sale.':''});
f.querySelectorAll('.vend.miss').forEach(function(v){if(v.value&&v.value!='__manager__')v.classList.remove('miss')})}
f.addEventListener('change',paint);paint();
function count(ic){var ps=ic.querySelectorAll('.prob');ps.forEach(function(p,i){p.dataset.n=i?ic.dataset.label+' problem '+(i+1):ic.dataset.label;
var t=p.querySelector('.ph b');if(t)t.textContent=p.dataset.n});var a=ic.querySelector('.addp');if(a)a.style.display=ps.length<6?'block':'none'}
f.querySelectorAll('.ic').forEach(function(ic){if(ic.dataset.label)count(ic);var a=ic.querySelector('.addp'),n=1;if(!a)return;
a.addEventListener('click',function(){n++;var d=document.createElement('div');d.innerHTML=ic.querySelector('template').innerHTML.replace(/__N__/g,n);
var p=d.firstElementChild;ic.querySelector('.more').appendChild(p);count(ic);
p.querySelector('.ph button').addEventListener('click',function(){p.remove();count(ic)});
document.dispatchEvent(new Event('jimmy:added'));p.scrollIntoView({behavior:'smooth',block:'center'})})});
function goback(){var a=f.querySelector('input[name=arb]'),m=f.querySelector('input[name=major_mech]'),r=f.querySelector('input[name=r_mechanical][value=fail]');
return !!((a&&a.checked)||(m&&m.checked&&r&&r.checked))}
f.addEventListener('submit',function(e){var bad=[],abs=f.querySelector('input[name=car_absent]').checked;
f.querySelectorAll('.ic').forEach(function(ic){var n=ic.dataset.label,ph=ic.dataset.photo;if(!n)return;var v=(ic.querySelector('input[type=radio]:checked')||{}).value;
if(!v){bad.push(n+': pick Pass or Fail');return}if(v!='fail')return;
ic.querySelectorAll('.prob').forEach(function(ic,i){n=ic.dataset.n;
if(!ic.querySelector('textarea').value.trim())bad.push(n+': say what failed'+(i?' (or remove it)':''));
if(!abs&&ph&&!ic.querySelector('input[type=file]').files.length)bad.push(n+': add a photo');
var du=ic.querySelector('.due'),ve=ic.querySelector('.vend');if(du){var bk=goback(),nv=!bk&&(!ve.value||ve.value=='__manager__'),nd=du.value?du.value<du.dataset.min:!bk;
ve.classList.toggle('miss',nv);du.classList.toggle('miss',nd);
if(nv)bad.push(n+': pick who does it');if(nd)bad.push(n+(du.value?': that due date has passed':': pick a due date'))}})});
if(!f.querySelector('input[name=parts]:checked'))bad.push('Parts: pick Yes or No');
var ab=f.querySelector('input[name=arb]');if(ab&&ab.checked&&!f.querySelector('textarea[name=arb_reason]').value.trim())bad.push('Arbitration: say why we are arbitrating it');
var rd=f.querySelector('select[name=run_date]');
if(rd&&rd.value=='back'&&!goback())
bad.push('Target Run Date: pick a sale. No date is only for a car you flag for arbitration or a major mechanical issue');
var vid=f.querySelector('input[name=video]'),vu=f.querySelector('input[name=video_uid]');var anyF=!!f.querySelector('.ic input[type=radio][value=fail]:checked:not([name=parts])');if(vu&&!vu.value&&!vid.value.trim()){if(!anyF)bad.push('Walkaround video: record or pick the video (not needed if something fails)')}
else if(vid&&!(vu&&vu.value)&&!/^(https?:\\/\\/)?((www|m)\\.)?(youtube\\.com\\/(watch\\?(.*&)?v=|shorts\\/|live\\/|embed\\/)|youtu\\.be\\/)[A-Za-z0-9_-]{11}/.test(vid.value.trim()))
bad.push('Walkaround video: paste the YouTube link');
var kq=f.querySelector('.kq');if(kq&&kq.style.display!='none'){var ka=(kq.querySelector('input[name=ki_any]:checked')||{}).value;
if(!ka)bad.push('Known issues: say if any are still on the car');
else if(ka=='some'&&![].some.call(kq.querySelectorAll('.kt'),function(k){return k.style.display!='none'&&k.querySelector('input').checked}))
bad.push('Known issues: tick the ones still on the car')}
var box=f.querySelector('.ierr');if(bad.length){e.preventDefault();box.innerHTML=bad.join('<br>');box.style.display='block';
box.scrollIntoView({behavior:'smooth',block:'center'})}else{f.querySelector('button.save').textContent='Saving...'}})})})();</script>"""


def _radio(name: str, value: str, label: str, cls: str = "") -> str:
    return f"<label class='{cls or value}'><input type=radio name={name} value='{value}'>{label}</label>"


def form_html(j: "Jimmy", snap: Snapshot, car: Car, kind: str, action: str, me: str) -> str:
    """The inspection form (mobile first). action = where it posts (multipart)."""
    need = ("<div class=rule>Every Fail also needs who does it and a due date, unless the car may go back "
            "(arbitration or a major mechanical issue).</div>" if kind == CHECKIN else "")
    h = [f"<form class=insp method=post action='{escape(action)}' enctype='multipart/form-data'>"
         f"<input type=hidden name=me value='{escape(me)}'><input type=hidden name=kind value='{kind}'>"
         "<label class=lb style='font-weight:400'><input type=checkbox name=car_absent value=1 style='width:auto'> "
         "The car isn't here (photos not required)</label>"
         "<div class=rule>Every Fail needs details. Body Damage, PDR, Glass and Wheels also need a photo "
         "(unless the car isn't here); other photos are optional.</div>" + need]
    # what was known at purchase: light, CR, Carfax, pre-existing conditions (Marc, Dec 14)
    from . import purchase
    h.append(purchase.form_box(car, action.rsplit("/inspect", 1)[0]))
    if kind == FINAL:  # what we already knew about the car, to read (Marc, Dec 17; no buttons, Dec 22)
        from . import knownissues
        h.append(knownissues.form_box(j, car))
    if kind == CHECKIN:  # the old Kintone record, separate and read only (Marc, Dec 17)
        from . import checkinimport
        h.append(checkinimport.history_html(car))
    from . import walkaround as W
    if kind == CHECKIN:  # which of our locations checked it in: its processing location (Marc, Dec 17)
        from . import procloc
        cur = procloc.saved(j, car.id).get("loc") or procloc.of(j, car)
        h.append("<label class=lb>Checked in at (our location)</label>"
                 + procloc.select(j, "checkin_loc", cur).replace("<select ", "<select required ", 1)
                 + "<div class=note>This car's processing location from now on. Location stats count it here.</div>"
                 + run_date_box(j, car))
    if kind == FINAL and W.enabled(j.cfg):
        h.append(W.form_html(j, action.rsplit("/inspect", 1)[0] + "/video/start", car))
    elif kind == FINAL:
        h.append("<label class=lb>Walkaround video (YouTube link, required to pass)</label>"
                 "<input type=url name=video inputmode=url placeholder='https://youtu.be/...'>"
                 "<div class=note>Upload the walkaround to YouTube (Unlisted is fine), then paste its link here. "
                 "It goes on the car page and the auction list.</div>")
    for key, label in CATEGORIES:
        pick, opts = vendor_choices(j, snap, car, key, kind)
        blank = "<option value='' disabled selected>Pick who does it</option>"
        rest = other_vendors(snap, opts)
        others = ("<optgroup label='Other vendors'>" + "".join(f"<option>{escape(n)}</option>" for n in rest) + "</optgroup>"
                  if rest else "")

        def choices(chosen: str) -> str:
            return (blank if kind == CHECKIN and not chosen else "") + "".join(
                f"<option value='{escape(v)}'{' selected' if v == chosen else ''}>{escape(lbl)}</option>" for v, lbl in opts) + others
        typ = step_type(j, key)

        def problem(slot: str, chosen: str) -> str:
            """One problem's boxes. The first comes with the category; the rest are added with the button."""
            first = slot == key
            return ("<div class=prob>" + ("" if first else "<div class=ph><b></b><button type=button>Remove</button></div>")
                    + f"<label>{escape(label)} details</label>"
                    f"<textarea name=d_{slot} rows=2 placeholder='What failed (type or tap the mic)'></textarea>"
                    f"<label>{escape(label)} photos{' (required)' if key in PHOTO_REQUIRED else ' (optional)'}</label>"
                    f"<input type=file name=p_{slot} accept='image/*' multiple>"
                    + ("<label class='lb majr' style='font-weight:400;color:#c62828'><input type=checkbox name=major_mech "
                       "value=1 style='width:auto'> Major issue: tell the buyer so they can decide whether to return it</label>"
                       if first and key == "mechanical" else "")
                    + f"<label>Who does this ({escape(typ)} step){' (required)' if kind == CHECKIN else ''}</label>"
                    f"<select class=vend name=v_{slot}>{choices(chosen)}</select>"
                    + (f"<label>Due date (required)</label><input type=date class=due name=due_{slot} data-min='{j.today().isoformat()}'>"
                       "<div class='note duew'></div>" if kind == CHECKIN else "") + "</div>")
        h.append(f"<div class=ic data-label='{escape(label)}'{' data-photo=1' if key in PHOTO_REQUIRED else ''}><div class=ich><b>{escape(label)}</b><span class=pf>"
                 + _radio(f"r_{key}", "pass", "Pass") + _radio(f"r_{key}", "fail", "Fail") + "</span></div>"
                 f"<div class=icf>{problem(key, pick)}"
                 # another, separate problem in the same category, for another shop (Marc's inspector, Dec 29)
                 + (f"<div class=more></div><template>{problem(key + '___N__', '')}</template>"
                    f"<button type=button class=addp>+ Add another {escape(label)} problem</button>" if kind == CHECKIN else "")
                 + "</div></div>")
    if kind == FINAL:
        h.append(knownissues.question(j, car))
    if kind == CHECKIN:  # Marc, Dec 15: flag cars that aren't what we thought we were buying
        from . import arbitration
        h.append(arbitration.form_box(j, action.rsplit("/inspect", 1)[0]))
    from . import roles  # who orders parts for this car: Parts at its location (Dec 17), not always Joey
    parts_by = roles.dept_doer(j, snap, "Parts", car)
    parts_note = (f"Yes puts a Parts task on {escape(parts_by.split()[0])}'s list (Parts at this car's location)."
                  if parts_by else "Yes puts a Parts task on the list of whoever has Parts at this car's location.")
    h.append("<div class=ic style='border-top:1px solid #eee;padding-top:10px'><div class=ich><b>Parts needed?</b>"
             "<span class='pf pf2'>" + _radio("parts", "Yes", "Yes", "fail") + _radio("parts", "No", "No", "pass")
             + f"</span></div><div class=note>{parts_note}</div>"
             "<div class=pnotes style='display:none'><label class=lb>Which parts?</label><textarea name=parts_notes rows=2 "
             "placeholder='Part, side, part number if you have it (type or tap the mic)'></textarea>"
             "<div class=note>Goes on the Parts task.</div></div></div>"
             "<label class=lb>Inventory Review Notes</label><textarea name=notes rows=3 "
             "placeholder='Anything else the team should know (type or tap the mic)'></textarea>"
             "<div class=ierr></div>"
             f"<button class='go save'>Save {NAMES[kind].lower()}</button>"
             "<div class=note style='margin-top:6px'>Each Fail becomes a recon step for whoever you picked, planned back "
             "from the Target Run Date. A vendor you pick gets the job when you save. Saved with your name and the time.</div></form>")
    return "".join(h)


def _photos_for(j: "Jimmy", car: Car, r: dict) -> dict[str, list[dict]]:
    """A saved inspection's photos by problem: 'mechanical', 'mechanical_2' (its second problem)..."""
    out: dict[str, list[dict]] = {}
    names = {k if i == 1 else f"{k}_{i}": LABEL.get(k, k).replace(" ", "") + ("" if i == 1 else f"problem{i}")
             for k, v in r["results"].items() for i, _ in enumerate(problems(v), 1)}
    for ph in j.db.photos(car_id=car.id):
        if ph["phase"] != r["kind"]:
            continue
        for k, name in names.items():
            if f"/{name}-insp{r['id']}/" in ph["storage_key"]:
                out.setdefault(k, []).append(ph)
    return out


def result_html(j: "Jimmy", car: Car, r: dict, base: str, when: Any) -> str:
    pics = _photos_for(j, car, r)
    rows = []
    for k, label in CATEGORIES:
        cat = r["results"].get(k, {})
        res = cat.get("result", "")
        for i, v in enumerate(problems(cat), 1):
            extra = escape(v.get("details", ""))
            if res == "fail" and v.get("vendor"):
                extra += f" <span class=note>→ step for {escape(v['vendor'])}</span>"
            elif res == "fail" and v.get("step_id"):
                extra += " <span class=note>→ step added</span>"
            if res == "fail" and v.get("due"):
                extra += f" <span class=note>due {fmt_date(date.fromisoformat(v['due']))}</span>"
            imgs = "".join(f"<a href='{base}/photo/{ph['id']}'><img src='{base}/photo/{ph['id']}'></a>"
                           for ph in pics.get(k if i == 1 else f"{k}_{i}", []))
            rows.append(f"<tr><td>{escape(label)}{f' (problem {i})' if i > 1 else ''}</td>"
                        f"<td class={escape(res)}>{escape(res.capitalize())}</td>"
                        f"<td>{extra}{'<div class=pics>' + imgs + '</div>' if imgs else ''}</td></tr>")
    cls, word = {"pass": ("pass", "Passed"), "fail": ("fail", "Failed"), "sending": ("note", "Waiting for its video"),
                 "replaced": ("note", "Replaced by a newer check")}.get(r["outcome"], ("note", r["outcome"]))
    head = (f"<div class=t>{NAMES[r['kind']]}: <span class={cls}>{word}</span></div>"
            f"<div class=note>{when(r['ts'])} · {escape(r['inspector'] or '')}"
            f"{' · car was not here' if not r['car_present'] else ''} · Parts: {escape(r['parts'] or '?')}"
            f"{' · major mechanical, buyer told' if r['major_mech'] else ''}</div>")
    notes = f"<div class=d style='margin-top:6px'><b>Inventory Review Notes:</b> {escape(r['notes'])}</div>" if r["notes"] else ""
    from . import knownissues
    known = knownissues.result_html(j, r["id"], car.id) if r["kind"] == FINAL else ""
    return (f"<div class='card ires'>{head}{video_html(j, r['video_url'])}"
            f"<table style='margin-top:6px'>{''.join(rows)}</table>{notes}{known}</div>")


def video_link(j: "Jimmy", url: str) -> tuple[str, str]:
    """(link to open, thumbnail) for a walkaround: Jimmy's own /v/<stock> page or a YouTube link."""
    from . import walkaround as W
    stock = W.is_link(j.cfg, url)
    if stock:
        r = W.current(j, stock=stock)
        if r is None:  # no full walkaround from a passing check behind the link
            return "", ""
        return W.public_link(j.cfg, stock), r.get("thumb") or ""
    vid = youtube_id(url)
    if vid:
        return f"https://www.youtube.com/watch?v={vid}", f"https://img.youtube.com/vi/{vid}/mqdefault.jpg"
    return "", ""


def video_html(j: "Jimmy", url: str) -> str:
    href, thumb = video_link(j, url)
    if not href:
        return ""
    img = (f"<a href='{escape(href)}' target=_blank rel=noopener><img src='{escape(thumb)}' alt='Walkaround video'></a>"
           if thumb else "")
    return (f"<div class=yt>{img}<a href='{escape(href)}' target=_blank rel=noopener><b>▶ Walkaround video</b></a>"
            f"<span class=note>{escape(href.split('://', 1)[-1])}</span></div>")


def car_section(j: "Jimmy", snap: Snapshot, car: Car, base: str, viewer: Person | None, me: str, when: Any) -> str:
    """The Inspections block on the car page."""
    from . import cameback
    rows = all_rows(j, car.id)
    last = {r["kind"]: r for r in cameback.still_counts(j, rows)}
    need = CHECKIN if needs_checkin(j, car, last) else FINAL if needs_final(j, car, last) else ""
    sold = car.status not in (IN_STOCK, PENDING)
    if sold:  # nothing waits for a check any more
        need = ""
    h = [f"<h2 id=inspect>Inspections</h2>"]
    wait = waiting_video(rows)
    if wait:  # checked; only the walkaround video is missing (Dec 22)
        from . import walkaround as W
        note, bad = W.waiting_note(j, wait)
        h.append(f"<div class=card style='border-left:4px solid {'#c62828' if bad else '#a15c00'}'><div class=t>Final check saved, "
                 f"waiting for its video</div><div class=note{' style=color:#c62828;font-weight:600' if bad else ''}>{escape(note)}</div>"
                 "<div class=note>The car passes, and buyers get the video, once all of it is in.</div>")
        if not sold and can_inspect(j, viewer, FINAL):
            h.append(f"<details{' open' if bad else ''} style='margin-top:8px'><summary>Film it again</summary>"
                     f"{W.refilm_html(j, f'{base}/video/start', car, me, wait['id'])}</details>"
                     "<details style='margin-top:8px'><summary>Do the whole final check again</summary>"
                     f"{form_html(j, snap, car, FINAL, f'{base}/inspect', me)}</details>")
        h.append("</div>")
    elif need:
        who = ", ".join(p.name for p in inspectors(j, snap, need)) or f"nobody has the {ROLE_NAMES[need]} role yet"
        since = (f" since {fmt_date(car.purchase_date)}" if need == CHECKIN and car.purchase_date else "")
        h.append(f"<div class=card style='border-left:4px solid #a15c00'><div class=t>Waiting for "
                 f"{NAMES[need].lower()}{since}</div><div class=note>{escape(ROLE_NAMES[need])}: {escape(who)}</div>")
        if can_inspect(j, viewer, need):
            h.append(form_html(j, snap, car, need, f"{base}/inspect", me))
        if need == CHECKIN and viewer is not None and can_inspect(j, viewer, FINAL):
            # car going straight to the sale: skip the check-in, just do the final check (Marc, Dec 21).
            # A saved final check stops it waiting for a check-in (needs_checkin).
            h.append(_final_anyway(j, snap, car, base, me, "Skip the check-in and do the final check"))
        elif viewer is None:
            h.append("<div class=note style='margin-top:6px'>Inspectors: open this car from your Jimmy list to do it.</div>")
        h.append("</div>")
    vid = car.walkaround_video or next((r["video_url"] for r in reversed(rows) if r["video_url"]), "")
    if sold and not vid:  # its video stays with the car even when its Kintone link was never written
        from . import walkaround as W
        got = W.current(j, car_id=car.id)
        vid = "" if got is None else f"https://youtu.be/{got['ref']}" if got["source"] == "youtube" else W.public_link(j.cfg, car.stock)
    if vid and not any(r["video_url"] == vid for r in rows[-1:]):
        h.append(f"<div class=card>{video_html(j, vid)}</div>")
    for r in reversed(rows if sold else rows[-4:]):  # sold: the whole record
        h.append(result_html(j, car, r, base, when))
    from . import checkinimport, purchase
    if checkinimport.old_checkin(car) and purchase.visible(viewer) and not any(r["kind"] == CHECKIN for r in rows):
        # checked in on Kintone before Jimmy: the imported check-in, ARB fields left out, labeled (Marc, Dec 17)
        redo = ""
        if viewer is not None and can_inspect(j, viewer, CHECKIN):
            redo = (f"<details{'' if rows else ' id=newcheckin'} style='margin-top:8px'><summary>Re-do this check-in in Jimmy</summary>"
                    f"{form_html(j, snap, car, CHECKIN, f'{base}/inspect', me)}</details>")
        h.append(f"<div class=card style='border-left:4px solid #1a4fb5'><div class=t>Check-in inspection "
                 f"<span style='background:#e8f0fe;color:#1a4fb5;border-radius:999px;padding:2px 9px;font-size:13px'>"
                 f"Imported</span></div><div class=note>Imported from the old Kintone records, not done in Jimmy. "
                 f"Check it as you work the car; a check-in done in Jimmy replaces it.</div>"
                 f"{checkinimport.history_html(car, open_=True) or purchase.form_box(car, base)}{redo}</div>")
    elif not rows and not need:
        h.append("<div class=card>No inspections in Jimmy yet." + (f" Kintone: {escape(car.checkin_inspection)}"
                                                                  if car.checkin_inspection else "") + "</div>")
    if not need and viewer is not None:
        if rows and can_inspect(j, viewer, CHECKIN):
            h.append(f"<details id=newcheckin><summary>Do a new {NAMES[CHECKIN].lower()}</summary>"
                     f"<div class=card>{form_html(j, snap, car, CHECKIN, f'{base}/inspect', me)}</div></details>")
        if not wait and can_inspect(j, viewer, FINAL) and car.status in (IN_STOCK, PENDING):
            # a final check is always there for whoever does them, open steps or not (Marc, Dec 21)
            h.append(_final_anyway(j, snap, car, base, me, f"Do a {'new ' if rows else ''}final check"))
    return "".join(h)


def _final_anyway(j: "Jimmy", snap: Snapshot, car: Car, base: str, me: str, label: str) -> str:
    """A final check form that's there even when the car isn't waiting for one, with why."""
    why = []
    if car.open_steps():
        why.append("Recon steps still open: " + ", ".join(
            f"{s.type}{' (' + s.vendor + ')' if s.vendor else ''}" for s in car.open_steps())
            + ". Saving the final check doesn't close them.")
    if car.location_type == LOC_AUCTION:
        why.append("The car shows as at the auction.")
    note = "".join(f"<div class=note style='color:#a15c00'>{escape(w)}</div>" for w in why)
    return (f"<details id=finalcheck style='margin-top:10px'><summary><b>{escape(label)}</b></summary>{note}"
            "<div class=note>Once a final check is saved, the car stops waiting for a check-in.</div>"
            f"<div class=card>{form_html(j, snap, car, FINAL, f'{base}/inspect', me)}</div></details>")


def start_links(j: "Jimmy", car: Car, viewer: Person | None) -> list[tuple[str, str]]:
    """The checks this person can start on this car, as (button label, place on the car page): the same choices
    car_section offers, for a Find a car result (Marc's inspector, Dec 22)."""
    from . import checkinimport, purchase
    if viewer is None or car.status not in (IN_STOCK, PENDING):
        return []
    last = latest(j).get(car.id, {})
    does_in, does_fin = can_inspect(j, viewer, CHECKIN), can_inspect(j, viewer, FINAL)
    if needs_checkin(j, car, last):
        return ([("Start check-in", "inspect")] if does_in else []) + (
            [("Skip to final check", "finalcheck")] if does_fin else [])
    if needs_final(j, car, last):
        return [("Start final check", "inspect")] if does_fin else []
    out = [("Start final check", "finalcheck")] if does_fin else []
    if does_in and (last or (checkinimport.old_checkin(car) and purchase.visible(viewer))):
        out.append(("Do a new check-in", "newcheckin"))
    return out


# a link to a closed form (#finalcheck, #newcheckin) opens it
OPEN_JS = """<script>(function(){function o(){var d=/^#(finalcheck|newcheckin)$/.test(location.hash)&&document.querySelector(location.hash);
if(d&&d.tagName=='DETAILS'){d.open=true;d.scrollIntoView()}}addEventListener('hashchange',o);o()})();</script>"""


# ---- lists, board, auction ------------------------------------------------------------
def tasks(j: "Jimmy", snap: Snapshot, p: Person) -> list:
    """Waiting inspections on an inspector's list (ranked like everything else)."""
    from . import carpage, todo
    out = []
    for kind in (CHECKIN, FINAL):
        if not does(j, p, kind):
            continue
        from . import roles, walkaround
        last = latest(j) if kind == FINAL else {}
        for car in waiting(j, snap, kind):
            if not roles.covers_car(j, p, "Check In / Final Check", car):  # their locations only (Dec 17)
                continue
            if kind == CHECKIN:
                since = (f"Stocked {fmt_date(car.purchase_date)}" if car.purchase_date else "Newly stocked") + \
                    f"{', at ' + car.current_location if car.current_location else ''}."
                detail = since + " Inspect it: each Fail becomes a recon step with a vendor. " + todo._run(car)
            else:
                done = max((s.completed for s in car.steps if s.completed), default=None)
                from . import knownissues
                n_known = len(knownissues.issues(j, car))
                detail = (f"Recon done{' ' + fmt_date(done) if done else ''}. Final check and walkaround video before "
                          f"the {j.cfg.auction_location} run. "
                          + (f"{n_known} known issue{'s' if n_known != 1 else ''} to check. " if n_known else "")
                          + todo._run(car))
            fin = last.get(car.id, {}).get(FINAL)
            button = f"Start {NAMES[kind].lower()}"
            if fin and fin["outcome"] == walkaround.SENDING:  # checked; nothing to do unless the video is stuck
                detail, button = "Check saved. " + walkaround.waiting_note(j, fin)[0], "See this car's video"
            href = f"{carpage.path(j.cfg, car)}?me={todo.code(j.cfg, p.name, j.db)}#inspect"
            out.append(todo.Task(f"insp:{car.id}:{kind}", NAMES[kind], car.label, detail,
                                 [("open", button)], href=href,
                                 urgent=bool(kind == FINAL and car.target_sale
                                             and j.cutoff_for(car.target_sale) <= j.today() + timedelta(days=1))))
    return out


def board_html(j: "Jimmy", snap: Snapshot, q: str = "") -> str:
    """Recon board / dashboard: the two waiting lists."""
    from . import carpage
    out = []
    today = j.today()
    from . import walkaround
    last = latest(j)
    for kind in (CHECKIN, FINAL):
        cars = waiting(j, snap, kind)
        who = ", ".join(p.name for p in inspectors(j, snap, kind))
        out.append(f"<h3>Waiting for {NAMES[kind].lower()} ({len(cars)})</h3>"
                   f"<p style='font-size:13px;color:#555;margin:0'>{escape(ROLE_NAMES[kind])}: "
                   + (escape(who) if who else "<b style='color:#c62828'>nobody yet. Set the role on the Team tab or "
                      "the People page</b>") + "</p>")
        if not cars:
            out.append("<p>None waiting.</p>")
            continue
        rows = []
        for c in cars:
            link = f"<a href='{escape(carpage.path(j.cfg, c))}{q}#inspect'><b>{escape(c.stock)}</b></a>"
            ymm = escape(f"{c.year} {c.make} {c.model}")
            if kind == CHECKIN:
                days = (today - c.purchase_date).days if c.purchase_date else None
                rows.append(f"<tr><td>{link}<br><small>{ymm}</small></td><td>{fmt_date(c.purchase_date) if c.purchase_date else '?'}"
                            f"</td><td>{'' if days is None else days}</td><td>{escape(c.current_location or 'Unknown')}</td>"
                            f"<td>{fmt_date(c.target_sale) if c.target_sale else '<b>none</b>'}</td></tr>")
            else:
                done = max((s.completed for s in c.steps if s.completed), default=None)
                failed = final_fail(j, c)
                fin = last.get(c.id, {}).get(FINAL)
                if fin and fin["outcome"] == walkaround.SENDING:
                    failed = "Check saved. " + walkaround.waiting_note(j, fin)[0]
                rows.append(f"<tr><td>{link}<br><small>{ymm}</small></td><td>{fmt_date(done) if done else ''}</td>"
                            f"<td>{fmt_date(c.target_sale) if c.target_sale else '<b>none</b>'}</td>"
                            f"<td>{fmt_date(j.cutoff_for(c.target_sale)) + ' 6 PM' if c.target_sale else ''}</td>"
                            f"<td>{escape(failed[:1].upper() + failed[1:]) if failed else ''}</td></tr>")
        head = ("<tr><th>Car</th><th>Stocked</th><th>Days waiting</th><th>Where</th><th>Target run</th></tr>"
                if kind == CHECKIN else
                "<tr><th>Car</th><th>Recon done</th><th>Target run</th><th>Drive by</th><th>Last result</th></tr>")
        out.append(f"<table>{head}{''.join(rows)}</table>")
    return "".join(out)


def auction_cell(j: "Jimmy", car: Car, last: dict[str, dict] | None = None) -> tuple[str, str]:
    """(html, css class) for the auction list's Final check / video column."""
    from . import cameback
    last = last if last is not None else {r["kind"]: r for r in cameback.still_counts(j, all_rows(j, car.id))}
    fin = last.get(FINAL)
    vid = car.walkaround_video or (fin or {}).get("video_url") or ""
    href, _ = video_link(j, vid)
    link = f" <a href='{escape(href)}'>{escape(href.split('://', 1)[-1].replace('www.', ''))}</a>" if href else ""
    from . import knownissues
    dis = knownissues.auction_note(j, car) if fin else ""
    if fin and fin["outcome"] == "pass" and not needs_final(j, car, last):
        return f"Passed {fmt_date(_ts_date(j, fin['ts']))}.{link}{dis}", "yes"
    if fin and fin["outcome"] == "sending":
        from . import walkaround
        return f"Checked {fmt_date(_ts_date(j, fin['ts']))}. {escape(walkaround.waiting_note(j, fin)[0])}{dis}", "no"
    if fin and fin["outcome"] == "fail":
        return f"Failed {fmt_date(_ts_date(j, fin['ts']))}, redo in progress.{link}{dis}", "no"
    if car.open_steps():
        return "After recon", ""
    return "Final check needed", "no"


# the walkaround video button on the final inspection (jimmy/walkaround.py)
from .walkaround import CSS as _VIDEO_CSS  # noqa: E402  (its script, static/videoqueue.js, is on every staff page)

CSS += _VIDEO_CSS
from .knownissues import CSS as _KNOWN_CSS, JS as _KNOWN_JS  # noqa: E402

CSS += _KNOWN_CSS
JS += _KNOWN_JS
