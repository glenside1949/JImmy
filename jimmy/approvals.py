"""Estimate approval: no vendor work starts until a named person approves the
estimate by text (estimate approval flow doc + Marc's rules, Dec 10).

  * The vendor sends an estimate with before photos when the car arrives.
  * Over $1,000 (total for the step): a second quote is requested from another
    vendor first; after 1 business day the quotes go to the approver.
  * Approver (Owner settings > Estimate approvals, approvalrules.py): a set
    person for small estimates if one is set (e.g. Joey up to $1,000), else
    the car's buyer (Kintone Buyer, matched to the Team tab; Marc, Dec 14) up
    to their limit ($1,000 default); the step's manager if the car has no
    buyer on the Team tab. Rules can differ per buyer. Over the limit: Ben (owner), Marc if Ben
    doesn't answer. A buyer who is out is covered like anyone else (cover.py). Also the owner if the estimate is
    more than 10% over the vendor's standard price, the car's approved recon
    would pass $2,500, or the vendor is Flagged.
  * No before photos, no approval (Marc, Dec 14): an estimate that comes in
    without the vendor's before photos is held ("Waiting on before photos"),
    the vendor is asked for them (again each business day), and it goes to
    the approver the moment they arrive. Approving (Y, A/B, page button) is
    refused while the step has none.
  * Replies: Y / N / CALL / 2 (second quote), or A / B to pick between two
    quotes, with the code number when several are waiting.
  * Any change to an approved estimate (supplement) needs approval before the
    extra work, at the tier for the new step total.
  * Silence is never a yes: nudge after 2 working hours, Ben after 4, Marc
    after 2 more. Hours count only inside texting hours and from when the
    approver actually got it (their approval round), see approvalwait.py.
  * Ready to Pay (Net 15 starts) only when the approved estimate, before photos
    and completed photos are all in.

Jimmy never approves anything himself; every decision row names the person.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from . import approvalwait as W
from . import photos as P
from . import templates as T
from .models import (
    AT_VENDOR, DONE, EST_APPROVED, EST_AWAITING, EST_DECLINED, EST_PENDING, EST_PHOTOS, EST_SECOND, SCHEDULED,
    Car, Person, Snapshot, Step,
)
from .util import business_days_between, business_hours_between, fmt_date, local, norm_phone

if TYPE_CHECKING:
    from .engine import Jimmy

DECISION_RE = re.compile(r"^\s*(y|yes|n|no|call|q|2|a|b)\s*#?\s*(\d+)?\s*[.!]?\s*$", re.I)
YALL_RE = re.compile(r"^\s*y(es)?\s+all\s*$", re.I)
_W = r"(?:yes|y|no|n|call|q|a|b)"
_TOKEN = rf"(?:{_W}\s*#?\s*\d+|\d+\s*-?\s*{_W})"
MULTI_RE = re.compile(rf"^\s*{_TOKEN}(?:[\s,;]+{_TOKEN})*\s*[.!]?\s*$", re.I)


def multi_decisions(text: str) -> list[tuple[str, str]]:
    """'12Y 13N', 'Y12, N13', '12-y' -> [('y', '12'), ('n', '13')]. Empty if it isn't that."""
    if not MULTI_RE.match(text or ""):
        return []
    out = []
    for m in re.finditer(rf"({_W})\s*#?\s*(\d+)|(\d+)\s*-?\s*({_W})", text, re.I):
        word = (m.group(1) or m.group(4)).lower()
        out.append(({"yes": "y", "no": "n"}.get(word, word), m.group(2) or m.group(3)))
    return out


def needs_estimate(j: "Jimmy", s: Step) -> bool:
    return bool(s.vendor) and s.type not in j.cfg.no_estimate_types


def money(x: float | None) -> str:
    return f"${x:,.0f}" if x is not None else "?"


def missing_before_photos(j: "Jimmy", s: Step) -> bool:
    """True when this step's work needs before photos and none are in yet."""
    return j.needs_photos(s) and not (s.before_photos or 0)


def buyer_of(j: "Jimmy", snap: Snapshot, car: Car) -> Person | None:
    """The car's buyer as a Team tab person. Kintone often has a first name only
    ("Danny", "Ben"): a full-name match wins, then a first name that fits
    exactly one teammate. None if it can't be pinned to one person."""
    name = (car.buyer or "").strip()
    if not name:
        return None
    p = snap.person(name)
    if p is not None:
        return p if p.kind == "team" else None
    first = name.split()[0].lower()
    hits = [t for t in snap.team if t.name.strip().lower().split()[:1] == [first]
            and (len(name.split()) == 1 or t.name.strip().lower().startswith(name.lower()))]
    return hits[0] if len(hits) == 1 else None


def first_approver(j: "Jimmy", snap: Snapshot, car: Car, s: Step, step_total: float = 0.0
                   ) -> tuple[Person | None, str, float]:
    """Who approves below the owner tier, and up to what (Owner settings >
    Estimate approvals, approvalrules.py): the small-estimate person when the
    step total is within their amount, else the buyer, else the step's manager."""
    from . import approvalrules as R
    b = buyer_of(j, snap, car)
    rule = R.rule_for(j, b.name if b else None)
    if rule.get("first") and rule.get("first_upto") is not None and step_total <= rule["first_upto"]:
        f = snap.person(rule["first"])
        if f is not None and f.kind == "team":
            return f, "small-estimate approver", float(rule["first_upto"])
    if b is not None:
        lim = rule.get("buyer_upto")
        if lim is None:
            lim = b.approval_limit or j.cfg.default_manager_limit
        return b, "buyer", float(lim)
    mgr = snap.person(s.owner) if s.owner else None
    if mgr is not None and mgr.kind == "team":
        return mgr, "step manager", float(mgr.approval_limit or j.cfg.default_manager_limit)
    return None, "", j.cfg.default_manager_limit


# ---------------------------------------------------------------------------
def tier_for(j: "Jimmy", snap: Snapshot, car: Car, s: Step, step_total: float, vendor: str
             ) -> tuple[str, Person | None, list[str]]:
    """One pure decision, logged with its inputs so it can be replayed."""
    reasons: list[str] = []
    mgr, role, limit = first_approver(j, snap, car, s, step_total)
    who = "buyer" if role == "buyer" else "manager"
    v = snap.person(vendor)
    book = v.standard_price.get(s.type) if v else None
    others = sum(x.approved_estimate or 0 for x in car.steps if x.id != s.id)
    car_total = others + step_total
    if mgr is None:
        reasons.append("no buyer or manager for the car")
    elif step_total > limit:
        reasons.append(f"over the {who}'s {money(limit)} limit")
    if book and step_total > book * (1 + j.cfg.over_book_pct_owner / 100):
        reasons.append(f"{(step_total / book - 1) * 100:.0f}% over book")
    if car_total > j.cfg.car_total_owner_limit:
        reasons.append(f"car recon would be {money(car_total)}")
    if v and v.flag == "Flagged":
        reasons.append("vendor is flagged")
    if reasons:
        return "Owner", snap.person(j.cfg.escalation_owner), reasons
    return "Manager", mgr, []


def second_vendor(snap: Snapshot, s: Step, exclude: str) -> Person | None:
    cands = [v for v in snap.vendors if v.name != exclude and v.flag != "Flagged"
             and (s.type in v.turnaround_days or s.type in v.standard_price)]
    return min(cands, key=lambda v: v.turnaround_days.get(s.type, 99)) if cands else None


# ---------------------------------------------------------------------------
def receive(j: "Jimmy", snap: Snapshot, p: Person, car: Car, s: Step, amount: float | None,
            description: str, file_key: str = "") -> str:
    """An estimate from a vendor (by text, photo or PDF). Returns the ack line."""
    now = j.now()
    if amount is None:
        return f"{car.label}: got your estimate but couldn't read the total. Please text the amount."
    is_second = p.name != s.vendor
    if is_second:
        first = next((e for e in reversed(j.db.estimates(step_id=s.id)) if e["status"] == "second_quote"), None)
        eid = j.db.add_estimate(ts=now, car_id=car.id, step_id=s.id, vendor=p.name, amount=amount,
                                description=description, kind="second_quote",
                                second_quote_of=first["id"] if first else None, file_key=file_key, status="received")
        j.db.log("estimate_received", car_id=car.id, step_id=s.id, person=p.name, estimate_id=eid, amount=amount,
                 kind="second_quote")
        j.db.close_asks(p.name, s.id)
        if first:
            send_for_approval(j, snap, car, s, [first["id"], eid])
        return f"{car.label}: quote {money(amount)} received, thank you. We'll let you know."
    kind = "supplement" if s.estimate_status == EST_APPROVED else "original"
    # a new estimate replaces any earlier one still waiting
    for e in j.db.estimates(step_id=s.id, status=["received", "pending", "second_quote", "needs_photos"]):
        if e["vendor"] == p.name:
            j.db.update_estimate(e["id"], status="superseded")
    eid = j.db.add_estimate(ts=now, car_id=car.id, step_id=s.id, vendor=p.name, amount=amount,
                            description=description, kind=kind, file_key=file_key, status="received")
    j.db.log("estimate_received", car_id=car.id, step_id=s.id, person=p.name, estimate_id=eid, amount=amount,
             kind=kind, description=description)
    j.db.close_asks(p.name, s.id)
    if missing_before_photos(j, s):
        hold_for_photos(j, car, s, [eid], "estimate received without before photos")
        what = "extra work" if kind == "supplement" else "estimate"
        return (f"{car.label}: {what} {money(amount)} received. Please text a few BEFORE photos of the car "
                f"for {s.type}; we can't approve it without them. Please don't start yet.")
    return route(j, snap, car, s, eid)


def route(j: "Jimmy", snap: Snapshot, car: Car, s: Step, eid: int) -> str:
    """An estimate (with its before photos in) goes for a second quote or for approval."""
    e = j.db.estimates(id=eid)[0]
    amount, kind, description = float(e["amount"]), e["kind"], e["description"] or ""
    now = j.now()
    step_total = amount + (s.approved_estimate or 0 if kind == "supplement" else 0)
    ch: dict[str, Any] = {"waiting_on": "Glenside"}
    if kind == "original":
        ch["estimate"] = amount
    if (step_total > j.cfg.second_quote_over and kind == "original"
            and not j.db.estimates(step_id=s.id, kind="second_quote")):
        other = second_vendor(snap, s, s.vendor)
        if other:
            j.db.update_estimate(eid, status="second_quote")
            ch["estimate_status"] = EST_SECOND
            j._write_step(car, s, ch, "jimmy", "second quote needed")
            link = P.page_link(j.cfg, car.id)
            j._send(other, T.second_quote_request(car, s, description, link), kind="second_quote", cars=[car],
                    steps=[s])
            j.db.open_ask(other.name, "quote", car.id, s.id, f"quote for {car.label}", ts=now)
            j.db.log("second_quote_requested", car_id=car.id, step_id=s.id, vendor=other.name, estimate_id=eid)
            return (f"{car.label}: estimate {money(amount)} received. Please don't start yet; "
                    f"we'll text you once it's approved.")
        j.db.log("second_quote_skipped", car_id=car.id, step_id=s.id, reason="no other vendor for this step type")
    j._write_step(car, s, ch, "jimmy", "estimate received")
    send_for_approval(j, snap, car, s, [eid])
    if kind == "supplement":
        return (f"{car.label}: extra work {money(amount)} received. Please hold that extra work "
                f"until it's approved; carry on with the approved work.")
    return f"{car.label}: estimate {money(amount)} received. Please don't start until we text the approval."


def hold_for_photos(j: "Jimmy", car: Car, s: Step, est_ids: list[int], why: str) -> None:
    """Park estimates until the vendor's before photos are in (Marc, Dec 14)."""
    for i in est_ids:
        j.db.update_estimate(i, status="needs_photos")
    j.db.log("estimate_held_photos", car_id=car.id, step_id=s.id, estimates=est_ids, vendor=s.vendor, reason=why)
    ch: dict[str, Any] = {"estimate_status": EST_PHOTOS, "waiting_on": "Vendor"}
    first = j.db.estimates(id=est_ids[0])
    if first and first[0]["kind"] == "original":
        ch["estimate"] = float(first[0]["amount"])
    j._write_step(car, s, ch, "jimmy", why)


def photos_in(j: "Jimmy", snap: Snapshot, car: Car, s: Step) -> list[str]:
    """Before photos arrived: estimates held for them go on (second quote or approval)."""
    if missing_before_photos(j, s):
        return []
    held = j.db.estimates(step_id=s.id, status="needs_photos")
    if not held:
        return []
    groups = _groups(held)
    out = []
    for g in groups.values():
        j.db.log("estimate_released_photos", car_id=car.id, step_id=s.id, estimates=[e["id"] for e in g])
        if len(g) > 1 or g[0]["approver"]:  # was already in front of an approver: back to them
            j.db.update_estimate(g[0]["id"], status="received")
            for e in g[1:]:
                j.db.update_estimate(e["id"], status="received")
            send_for_approval(j, snap, car, s, [e["id"] for e in g],
                              snap.person(g[0]["approver"]) if g[0]["approver"] else None, g[0]["tier"] or None,
                              note="before photos are in")
            out.append(f"{car.label}: estimate sent for approval")
        else:
            j.db.update_estimate(g[0]["id"], status="received")
            route(j, snap, car, s, g[0]["id"])
            out.append(f"{car.label}: estimate sent for approval")
    return out


def send_for_approval(j: "Jimmy", snap: Snapshot, car: Car, s: Step, est_ids: list[int],
                      approver: Person | None = None, tier: str | None = None, note: str = "") -> None:
    ests = [e for e in j.db.estimates(id=est_ids)]
    if not ests:
        return
    if missing_before_photos(j, s):
        hold_for_photos(j, car, s, est_ids, "no before photos yet")
        return
    first = ests[0]
    base = (s.approved_estimate or 0) if first["kind"] == "supplement" else 0
    step_total = base + max(float(e["amount"]) for e in ests)
    t, who, reasons = tier_for(j, snap, car, s, step_total, first["vendor"])
    if len(ests) > 1:  # two quotes: always the owner (second quotes only happen over the manager's limit)
        t, who = "Owner", snap.person(j.cfg.escalation_owner)
        reasons = reasons or ["two quotes"]
    if approver is not None:
        who, t = approver, tier or t
    if who is None:
        who = snap.person(j.cfg.escalation_backup)
    role = ""
    if t == "Manager" and who is not None:
        b, role, _lim = first_approver(j, snap, car, s, step_total)
        role = role if b is not None and b.name == who.name else ""
    j.db.log("approval_tier", car_id=car.id, step_id=s.id, estimates=est_ids, tier=t,
             approver=who.name if who else None, approver_is=role or None, buyer=car.buyer or None,
             reasons=reasons, step_total=step_total)
    now = j.now()
    # With approval rounds on, the approver gets it at their next round: their clock starts then.
    held = bool(j.cfg.team_batching and who and who.kind == "team")
    for e in ests:
        j.db.update_estimate(e["id"], status="pending", tier=t, approver=who.name if who else None, asked_ts=now,
                             nudged_ts=None, reason_log=reasons, ready_ts=e.get("ready_ts") or now,
                             shown_ts=None if held else now)
    j._write_step(car, s, {"estimate_status": EST_PENDING, "approval_tier": t, "waiting_on": "Glenside"},
                  "jimmy", "sent for approval")
    v = snap.person(first["vendor"])
    book = v.standard_price.get(s.type) if v else None
    recon_so_far = sum(x.approved_estimate or 0 for x in car.steps if x.id != s.id) + base
    j._send(who, T.approval_request(car, s, ests, book, recon_so_far, reasons, note, base,
                                    P.page_link(j.cfg, car.id)), kind="approval", cars=[car], steps=[s])


# ---------------------------------------------------------------------------
def pending_for(j: "Jimmy", name: str, covered: bool = True) -> list[dict]:
    """Estimates waiting on name, plus (covered=True) those waiting on anyone
    name is covering for today."""
    from . import speed
    if speed.active():  # a page asks person by person: read the pending estimates once (speed.py)
        every = speed.rows("pending_estimates", lambda: j.db.estimates(status="pending"))
        def mine(who: str) -> list[dict]:
            return [e for e in every if e["approver"] == who]
    else:
        def mine(who: str) -> list[dict]:
            return j.db.estimates(status="pending", approver=who)
    out = mine(name)
    if covered:
        from . import cover
        for other in cover.covering(j, name):
            out += mine(other)
    return out


def handle_decision(j: "Jimmy", snap: Snapshot, p: Person, text: str) -> list[str] | None:
    """Y/N/CALL/2/A/B replies from an approver. None if the text isn't one."""
    if p.kind != "team":
        return None
    pend = pending_for(j, p.name)
    if not pend:
        return None
    if YALL_RE.match(text):
        groups = _groups(pend)
        out = []
        for g in groups.values():
            if len(g) == 1:
                out += _decide(j, snap, p, "y", g[0], g)
        return out or ["Nothing to approve with Y ALL (two-quote items need A or B)."]
    m = DECISION_RE.match(text)
    if not m:
        many = multi_decisions(text)
        if not many:
            return None
        out = []
        for word, code in many:
            out += _one(j, snap, p, word, code, pending_for(j, p.name)) if pending_for(j, p.name) else \
                [f"#{code}: nothing waiting."]
        return out
    return _one(j, snap, p, m.group(1).lower(), m.group(2), pend)


def _one(j: "Jimmy", snap: Snapshot, p: Person, word: str, code: str | None, pend: list[dict]) -> list[str]:
    groups = _groups(pend)
    if code:
        target = next((g for g in groups.values() if any(e["id"] == int(code) for e in g)), None)
        if target is None:
            return [f"I don't have a pending estimate #{code} for you."]
    elif len(groups) == 1:
        target = next(iter(groups.values()))
    else:
        codes = ", ".join(str(g[0]["id"]) for g in groups.values())
        return [f"You have {len(groups)} estimates waiting ({codes}). Reply with the number, e.g. Y{groups and next(iter(groups.values()))[0]['id']}."]
    est = target[0]
    if word in ("a", "b"):
        if len(target) < 2:
            return ["That one has a single quote: reply Y, N, CALL or Q (second quote)."]
        est = target[0] if word == "a" else target[1]
        word = "y"
    return _decide(j, snap, p, word, est, target)


def _groups(pend: list[dict]) -> dict[int, list[dict]]:
    g: dict[int, list[dict]] = {}
    for e in pend:
        root = e["second_quote_of"] or e["id"]
        g.setdefault(root, []).append(e)
    for k in g:
        g[k].sort(key=lambda e: (e["kind"] == "second_quote", e["id"]))
    return g


def _decide(j: "Jimmy", snap: Snapshot, p: Person, word: str, est: dict, group: list[dict]) -> list[str]:
    found = snap.step(est["step_id"])
    if not found:
        return []
    car, s = found
    now = j.now()
    vendor = snap.person(est["vendor"])
    if word in ("y", "yes") and missing_before_photos(j, s):
        j.db.log("approval_refused_no_photos", car_id=car.id, step_id=s.id, estimate_id=est["id"], by=p.name)
        hold_for_photos(j, car, s, [e["id"] for e in group], f"{p.name} tried to approve; no before photos")
        if vendor is not None:
            j._send(vendor, T.vendor_before_photos([(car, s)]), kind="before_photos", cars=[car], steps=[s],
                    ask=True)
        return [f"{car.label}: can't approve yet, {est['vendor']} hasn't sent before photos. I've asked them; "
                f"it comes back to you when they're in."]
    j.db.log("estimate_decision", car_id=car.id, step_id=s.id, estimate_id=est["id"], decision=word,
             by=p.name, tier=est["tier"], amount=est["amount"])
    W.log_wait(j, group[0] if group else est, {"y": "approved", "yes": "approved", "n": "declined", "no": "declined",
                                               "call": "call", "q": "second_quote", "2": "second_quote",
                                               "a": "approved", "b": "approved"}.get(word, word), by=p.name)
    if word in ("y", "yes"):
        amount = float(est["amount"])
        total = (s.approved_estimate or 0) + amount if est["kind"] == "supplement" else amount
        ch: dict[str, Any] = {"estimate_status": EST_APPROVED, "approved_estimate": total,
                              "estimate_approved_by": p.name, "estimate_approved_at": now, "waiting_on": ""}
        if est["kind"] != "supplement":
            ch["estimate"] = amount
        if est["vendor"] != s.vendor:  # the approver picked the second quote
            old = s.vendor
            ch["vendor"] = est["vendor"]
            ch["status"] = SCHEDULED
            ch["due"] = None
            j._send(snap.person(old), T.vendor_not_chosen(car, s), kind="not_chosen", cars=[car], steps=[s])
            j._send(snap.person(s.owner) or snap.person(j.cfg.escalation_owner),
                    f"{T.SIGN}: {p.name} picked {est['vendor']} for {car.label} ({s.type}). "
                    f"The car is at {old}; I've set up the move.", kind="vendor_switch", cars=[car], steps=[s])
        if not s.due and ch.get("vendor") is None:
            ch["due"] = j.today() + timedelta(days=j.turnaround(snap, s))
        j._write_step(car, s, ch, p.name, "estimate approved")
        j.db.update_estimate(est["id"], status="approved", decided_by=p.name, decided_ts=now)
        for e in group:
            if e["id"] != est["id"]:
                j.db.update_estimate(e["id"], status="not_chosen", decided_by=p.name, decided_ts=now)
        if est["vendor"] == s.vendor:
            j._send(vendor, T.vendor_approved(car, s, amount, est["kind"], s.due), kind="approved",
                    cars=[car], steps=[s], queue_if_closed=True)
        if ch.get("vendor"):
            from . import transport
            if transport.off_site(snap, old) or transport.off_site(snap, est["vendor"]):
                for jb in j.db.jobs(car_id=car.id):
                    j.db.update_job(jb["id"], status="cancelled")
                jid = j.db.add_job(ts=now, car_id=car.id, step_id=s.id, kind="vendor_switch", from_loc=old,
                                   to_loc=est["vendor"], due=j.today().isoformat())
                j.db.log("transport_job_created", car_id=car.id, job_id=jid, kind="vendor_switch",
                         from_loc=old, to_loc=est["vendor"])
        return [f"{car.label}: approved {money(amount)}, {est['vendor']} told to start"]
    if word in ("n", "no"):
        j._write_step(car, s, {"estimate_status": EST_DECLINED, "waiting_on": "Glenside"}, p.name, "declined")
        for e in group:
            j.db.update_estimate(e["id"], status="declined", decided_by=p.name, decided_ts=now)
        j._send(vendor, T.vendor_hold(car, s), kind="declined", cars=[car], steps=[s])
        mgr = snap.person(s.owner) or snap.person(j.cfg.escalation_owner)
        if mgr:
            j._send(mgr, f"{T.SIGN}: {p.name} declined {est['vendor']}'s {money(float(est['amount']))} on "
                         f"{car.label} ({s.type}). Choose another vendor or skip the step.",
                    kind="declined_mgr", cars=[car], steps=[s])
        return [f"{car.label}: declined; {est['vendor']} told to hold off"]
    if word == "call":
        for e in group:
            j.db.update_estimate(e["id"], status="call", decided_by=p.name, decided_ts=now)
        j._send(vendor, T.vendor_hold(car, s), kind="call", cars=[car], steps=[s])
        num = vendor.mobile if vendor else ""
        return [f"{car.label}: {est['vendor']} told you'll call{(' at ' + num) if num else ''}"]
    if word in ("q", "2"):
        other = second_vendor(snap, s, est["vendor"])
        if not other:
            return [f"{car.label}: no other vendor on file for {s.type}; reply Y, N or CALL"]
        j.db.update_estimate(est["id"], status="second_quote")
        j._write_step(car, s, {"estimate_status": EST_SECOND}, p.name, "second quote asked")
        j._send(other, T.second_quote_request(car, s, est["description"] or "", P.page_link(j.cfg, car.id)),
                kind="second_quote", cars=[car], steps=[s])
        j.db.open_ask(other.name, "quote", car.id, s.id, f"quote for {car.label}", ts=now)
        return [f"{car.label}: asked {other.name} for a second quote"]
    return []


# ---------------------------------------------------------------------------
def chase(j: "Jimmy", snap: Snapshot) -> dict[str, list]:
    """Hourly: ask for estimates, nudge, escalate approvals, second-quote timeouts.
    Returns {vendor: [(car, step)]} estimate requests to fold into each vendor's text."""
    today, now = j.today(), j.now()
    asks: dict[str, list] = {}
    for car in snap.cars:
        for s in car.steps:
            if needs_estimate(j, s) and s.estimate_status == EST_AWAITING:
                req = j.db.events("estimate_requested", step_id=s.id)
                if req and business_days_between(j.cfg, local(j.cfg, req[0]["ts"]).date(), today) >= 1:
                    k = f"estimate_nudge:{s.id}"
                    if not j.db.already_sent(k):
                        asks.setdefault(s.vendor, []).append((car, s))
                        j.db.mark_sent(k)
                continue
            if not needs_estimate(j, s) or s.status not in (AT_VENDOR,) or s.estimate_status:
                continue
            recent = s.drop_off is None or (today - s.drop_off).days <= 2
            if not recent:
                continue  # already under way before Jimmy started: not asked mid-job
            k = f"estimate:{s.id}"
            if not j.db.already_sent(k):
                j._write_step(car, s, {"estimate_status": EST_AWAITING, "waiting_on": "Vendor"}, "jimmy",
                              "estimate requested")
                j.db.log("estimate_requested", car_id=car.id, step_id=s.id, vendor=s.vendor)
                asks.setdefault(s.vendor, []).append((car, s))
                j.db.mark_sent(k)
    # estimates held for before photos: go on once photos are in (also when added in Kintone), else
    # ask the vendor again each business day
    for e in j.db.estimates(status="needs_photos"):
        found = snap.step(e["step_id"])
        if not found or (e["kind"] == "second_quote" and e["second_quote_of"]):
            continue
        car, s = found
        if not missing_before_photos(j, s):
            photos_in(j, snap, car, s)
            continue
        if business_days_between(j.cfg, local(j.cfg, e["ts"]).date(), today) >= 1:
            k = f"est_photos:{s.id}:{today}"
            v = snap.person(s.vendor)
            if v is not None and not j.db.already_sent(k):
                j.db.mark_sent(k)
                j._send(v, T.vendor_before_photos([(car, s)]), kind="before_photos", cars=[car], steps=[s],
                        ask=True)
    # pending approvals: nudge / escalate (working hours since the approver got it)
    from . import learn
    nudge_at = learn.value(j, "nudge", float(j.cfg.manager_nudge_hours))
    nudges: dict[str, list[tuple[dict, Car, Step, float]]] = {}
    for e in j.db.estimates(status="pending"):
        found = snap.step(e["step_id"])
        if not found or not e["asked_ts"]:
            continue
        if e["kind"] == "second_quote" and e["second_quote_of"]:
            continue  # handled with its first quote
        start = W.clock_start(e)
        if start is None:
            continue  # not in front of the approver yet (waiting for their approval round)
        car, s = found
        hrs = W.working_hours(j.cfg, start, now)
        group = [x for x in j.db.estimates(status="pending") if (x["second_quote_of"] or x["id"]) ==
                 (e["second_quote_of"] or e["id"])]
        if e["tier"] == "Manager":
            # a buyer who is also the escalation owner (Ben) goes up to the backup (Marc)
            up = (j.cfg.escalation_backup if (e["approver"] or "").lower() == j.cfg.escalation_owner.lower()
                  else j.cfg.escalation_owner)
            if hrs >= j.cfg.manager_escalate_hours:
                W.log_wait(j, e, "escalated")
                j.db.log("approval_escalated", car_id=car.id, step_id=s.id, estimate_id=e["id"], frm=e["approver"],
                         to=up, after_hours=hrs)
                send_for_approval(j, snap, car, s, [x["id"] for x in group], snap.person(up),
                                  "Owner", note=f"{e['approver']} didn't answer in {j.cfg.manager_escalate_hours:.0f} hours")
            elif hrs >= nudge_at and not e["nudged_ts"] and e["approver"]:
                nudges.setdefault(e["approver"], []).append((e, car, s, hrs))
        elif e["tier"] == "Owner" and e["approver"] == j.cfg.escalation_owner and hrs >= j.cfg.owner_escalate_hours:
            W.log_wait(j, e, "escalated")
            j.db.log("approval_escalated", car_id=car.id, step_id=s.id, estimate_id=e["id"], frm=e["approver"],
                     to=j.cfg.escalation_backup, after_hours=hrs)
            send_for_approval(j, snap, car, s, [x["id"] for x in group], snap.person(j.cfg.escalation_backup),
                              "Owner", note=f"{e['approver']} didn't answer in {j.cfg.owner_escalate_hours:.0f} hours")
    for name, items in nudges.items():
        from . import teamtexts as TT
        if TT.approval_nudge(j, snap, name, items):
            for e, *_ in items:
                j.db.update_estimate(e["id"], nudged_ts=now)
    # second quotes that didn't come back in time
    for e in j.db.estimates(status="second_quote"):
        found = snap.step(e["step_id"])
        if not found:
            continue
        car, s = found
        if business_days_between(j.cfg, local(j.cfg, e["ts"]).date(), today) >= j.cfg.second_quote_wait_business_days:
            j.db.log("second_quote_timeout", car_id=car.id, step_id=s.id, estimate_id=e["id"])
            send_for_approval(j, snap, car, s, [e["id"]], note="the second vendor didn't send a quote in time")
    return asks


def morning_lines(j: "Jimmy", snap: Snapshot) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in j.db.estimates(status="pending"):
        found = snap.step(e["step_id"])
        if found and e["approver"]:
            car, s = found
            out.setdefault(e["approver"], []).append(
                f"#{e['id']} {car.label}: {s.type} at {e['vendor']}, {money(float(e['amount']))}")
    return out


def ready_to_pay(j: "Jimmy", car: Car, s: Step) -> None:
    """Stamp Ready to Pay (Net 15 starts) once approved estimate + before photos
    + completed photos are all in."""
    if not needs_estimate(j, s) or s.status != DONE:
        return
    if s.estimate_status == EST_APPROVED and s.before_photos > 0 and s.after_photos > 0:
        k = f"ready_to_pay:{s.id}"
        if not j.db.already_sent(k):
            j.db.mark_sent(k)
            day = j.today()
            j.db.log("ready_to_pay", car_id=car.id, step_id=s.id, vendor=s.vendor, amount=s.approved_estimate,
                     ready=day, pay_by=day + timedelta(days=j.cfg.payment_terms_days))
            j._write_step(car, s, {"ready_to_pay": day, "pay_by": day + timedelta(days=j.cfg.payment_terms_days)},
                          "jimmy", "estimate, before and completed photos all in")
