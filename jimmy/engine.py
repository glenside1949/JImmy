"""Jimmy's rules: the hourly run and the handling of every reply.

The run follows the loop in the build outline:
  1. read Kintone
  2. (replies are handled as they arrive, see handle_inbound)
  3. update the fields Jimmy owns (original due, bill status, recon totals,
     location, Friday target)
  4. work out what is coming due, late or missing
  5. send texts/emails, one message per person
  6. log everything

Every change Jimmy makes to Kintone is first written to the events log with
the old value, the new value and who or what caused it.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable

from . import help as help_
from . import templates as T
from . import transport
from . import carpage
from . import photos as P
from . import approvals as A
from . import teamtexts as TT
from .brain import Brain, Reading
from .channels import Outbox, RecipientRejected, SendCapReached
from .config import Config
from .db import DB
from .kintone import KintoneStore
from .models import (
    AT_VENDOR, BILL_APPROVED, BILL_AWAITING, BILL_NONE, BILL_RECEIVED, DONE, IN_STOCK, LOC_LOT,
    LOC_SOLD, LOC_TRANSIT, LOC_UNKNOWN, LOC_VENDOR, NOT_SCHEDULED, PROBLEM, SCHEDULED, SOLD,
    EST_APPROVED, Car, Person, Snapshot, Step,
)
from .util import (
    business_days_between, business_hours_between, fmt_date, in_business_hours, local, norm_phone, utcnow,
)

STOP_WORDS = {"stop", "stopall", "unsubscribe", "cancel", "end", "quit", "revoke", "optout"}
START_WORDS = {"start", "unstop"}
HELP_WORDS = {"help", "info"}


@dataclass
class RunResult:
    sent: int = 0
    kintone_writes: int = 0
    errors: list[str] = field(default_factory=list)
    halted: bool = False
    skipped: str = ""


class Jimmy:
    def __init__(self, cfg: Config, db: DB, kintone: KintoneStore, outbox: Outbox, brain: Brain,
                 now: Callable[[], datetime] = utcnow, photo_store: Any = None):
        self.cfg, self.db, self.k, self.out, self.brain, self._now = cfg, db, kintone, outbox, brain, now
        self.photo_store = photo_store or P.LocalPhotoStore(cfg)
        self.writes = 0
        self._in_reply_to: str | None = None
        self._email: dict | None = None  # the email being handled, for Office > Inbox (inbox.py)
        self._bill_results: list[dict] = []
        outbox.clock = now
        db.clock = now

    # ======================================================================
    # helpers
    def now(self) -> datetime:
        return self._now()

    def today(self) -> date:
        return local(self.cfg, self.now()).date()

    def open_hours(self) -> bool:
        return in_business_hours(self.cfg, self.now())

    def _write_step(self, car: Car, step: Step, changes: dict[str, Any], actor: str, why: str) -> None:
        real = {k: v for k, v in changes.items() if getattr(step, k) != v}
        if not real:
            return
        for k, v in real.items():
            self.db.log("field_change", car_id=car.id, step_id=step.id, actor=actor, record="step",
                        field=k, old=getattr(step, k), new=v, reason=why)
        self.k.update_step(step.id, real)
        for k, v in real.items():
            setattr(step, k, v)
        self.writes += 1

    def _write_car(self, car: Car, changes: dict[str, Any], actor: str, why: str) -> None:
        real = {k: v for k, v in changes.items() if getattr(car, k) != v}
        if not real:
            return
        for k, v in real.items():
            self.db.log("field_change", car_id=car.id, actor=actor, record="car", field=k,
                        old=getattr(car, k), new=v, reason=why)
        self.k.update_car(car.id, real)
        for k, v in real.items():
            setattr(car, k, v)
        self.writes += 1

    def _send(self, p: Person | None, body: str, *, kind: str, cars: list[Car] = (), steps: list[Step] = (),
              ask: bool = False, prefer: str = "sms", subject: str = "Glenside Auto Sales",
              queue_if_closed: bool = True) -> bool:
        """Send to a person on their preferred channel. Outside business hours
        the message is queued and goes out at the next run in hours."""
        if p is None:
            self.db.log("message_blocked", reason="unknown recipient", body=body, kind=kind)
            return False
        from . import cover
        p, body = cover.reroute(self, p, body, kind)  # someone out: their cover gets it
        if p is None:
            return True
        texts_ok = p.mobile and p.opted_in and not self.db.contact(p.name).get("opted_out")
        channel = "sms" if (prefer == "sms" and texts_ok) else ("email" if p.email else "sms")
        to = norm_phone(p.mobile) if channel == "sms" else p.email
        if not to:
            self.db.log("message_blocked", person=p.name, reason="no contact on file", body=body, kind=kind)
            return False
        car_ids = sorted({c.id for c in cars})
        step_ids = [s.id for s in steps]
        if channel == "email" and p.kind == "vendor":
            body = T.for_email(body)  # vendors who use email (Marc, Dec 18): no STOP line, "reply" not "text"
        if TT.gate(self, p, body, kind=kind, car_ids=car_ids, step_ids=step_ids, ask=ask) == "held":
            return True
        if p.kind in ("team", "vendor"):
            body = TT.with_link(self, p, body, cars)
        if not self.open_hours() and queue_if_closed:
            self.db.queue_message(channel=channel, person=p.name, intended_to=to, subject=subject, body=body,
                                  car_ids=car_ids, step_ids=step_ids, provider_id=kind)
            self.db.log("message_queued", person=p.name, channel=channel, kind=kind, body=body)
            return True
        try:
            ok = self.out.send(person=p.name, channel=channel, to=to, body=body, subject=subject,
                               car_ids=car_ids, step_ids=step_ids, kind=kind)
        except RecipientRejected as e:
            self.recipient_failed(p.name, channel, to, e)
            return False
        if ok and ask:
            now = self.now()
            st = self.db.contact(p.name)
            if not st.get("first_unanswered_ts"):
                self.db.set_contact(p.name, first_unanswered_ts=now, other_channel_ts=None)
            for s in steps:
                self.db.open_ask(p.name, kind, s.car_id, s.id, body, ts=now)
        return ok

    def turnaround(self, snap: Snapshot, s: Step) -> int:
        v = snap.person(s.vendor) if s.vendor else None
        if v and s.type in v.turnaround_days:
            return v.turnaround_days[s.type]
        from . import learn  # the days he plans for, once enough jobs show a better number (off until an owner turns it on)
        return int(learn.value(self, f"days:{s.type}", float(self.cfg.default_turnaround.get(s.type, self.cfg.fallback_turnaround_days))))

    def needs_photos(self, s: Step) -> bool:
        """Vendor work needs before and after photos as proof of repair."""
        return bool(s.vendor) and (not self.cfg.photo_step_types or s.type in self.cfg.photo_step_types)

    def is_dept(self, s: Step) -> bool:
        """In-house work: a department type (setting or someone's in-house role, jimmy/roles.py) with no vendor."""
        if s.vendor:
            return False
        if s.type in self.cfg.departments:
            return True
        from . import roles
        return s.type in roles.active_dept_types(self) or bool(roles.inhouse_of(self, s.id))

    def dept_doer(self, snap: Snapshot, s: Step, car: Car | None = None) -> str:
        """Who does an in-house step: the role holder at the car's location (jimmy/roles.py)."""
        from . import roles
        who = roles.inhouse_of(self, s.id)  # given to one in-house person (car page or check-in)
        if who:
            return who
        return roles.dept_doer(self, snap, s.type, car if car is not None else snap.car(s.car_id))

    def _owner_of(self, snap: Snapshot, step: Step) -> Person | None:
        return snap.person(step.owner) or snap.person(self.cfg.escalation_owner)

    # ======================================================================
    # the hourly run
    def run(self) -> RunResult:
        res = RunResult()
        started = self.now()
        self.writes = 0
        self.out.count = 0
        from .readonly import load as _load_read_only
        _load_read_only(self.cfg, self.db)
        self.db.log("run_start", local_time=local(self.cfg, started).isoformat(), test_mode=self.cfg.test_mode,
                    read_only=self.cfg.read_only)
        if self.db.get("halted") == "1":
            res.halted, res.skipped = True, "halted; waiting for RESUME from Marc"
            self.db.log("run_end", skipped=res.skipped)
            return res
        try:
            try:
                snap = self.k.snapshot()
            finally:
                alerts = getattr(self.k, "pending_alerts", None)
                while alerts:
                    self.alert(alerts.pop(0))
            self.db.log("kintone_read", cars=len(snap.cars), steps=sum(len(c.steps) for c in snap.cars),
                        vendors=len(snap.vendors), team=len(snap.team))
            try:
                from . import mirror
                self.db.log("mirror_sync", **mirror.sync(self.db, snap, self.now()))
            except Exception as e:  # noqa: BLE001  (reports must never stop the chasing)
                self.db.log("mirror_failed", error=repr(e))
            try:  # a consent link to each newly added vendor or team member (also in read-only mode)
                from . import consent
                consent.auto_send(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("consent_auto_failed", error=repr(e)[:500])
            try:  # vendor agreement links (new vendors, new versions) and insurance reminders (agreement.py)
                from . import agreement
                agreement.auto_send(self, snap)
                agreement.coi_reminders(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("agreement_auto_failed", error=repr(e)[:500])
            try:  # costs typed for a stock number Kintone didn't have yet: match them once the car shows up (costs.py)
                from . import costs
                costs.recheck(self, snap, sold=True)
                costs.check_not_ours(self, snap)
                from . import kintonecosts  # Kintone Vehicle Costing boxes for active cars (Dec 21)
                kintonecosts.auto(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("costs_recheck_failed", error=repr(e)[:500])
            try:  # receipts whose text or email says which car (bills.py)
                from . import bills
                bills.recheck(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("bills_recheck_failed", error=repr(e)[:500])
            try:  # Manheim / NextGear lines for a VIN Kintone didn't have yet (statements.py)
                from . import statements
                statements.recheck(self, snap)
                from . import automail  # NextGear emails that were in the Inbox already
                automail.catch_up(self, snap)
                from . import inboxchain  # what was in the Inbox before messages were put together
                inboxchain.catch_up(self, snap)
                from . import mhmail  # Manheim's daily payments that had no car yet
                mhmail.match(self, snap)
                from . import mhlink  # Manheim's emailed report files that wouldn't download
                mhlink.again(self, snap)
                statements.nudge(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("statements_recheck_failed", error=repr(e)[:500])
            try:  # sale CR lower than the CR we bought on: on the CR drops list (crdrop.py, no text in read-only)
                from . import crdrop
                crdrop.sync(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("crdrop_sync_failed", error=repr(e)[:500])
            try:  # cars taken off this sale's run: flagged on the recon board (pulled.py)
                from . import pulled
                pulled.watch(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("pulled_watch_failed", error=repr(e)[:500])
            if self.cfg.read_only:
                # JIMMY_READ_ONLY=1: cars are copied in above; no chasing, writing or sending (consent links aside).
                res.skipped = "read-only mode: cars copied in, nothing written or sent"
                blocked = getattr(self.k, "blocked", 0)
                self.db.log("run_end", sent=0, kintone_writes=0, kintone_writes_blocked=blocked, errors=[],
                            read_only=True, seconds=(self.now() - started).total_seconds())
                return res
            self.bookkeeping(snap)
            try:  # cars whose purchase was undone, voided in Kintone: nothing more goes out about them (carstatus.py)
                from . import carstatus
                carstatus.sweep(self, snap)
            except Exception as e:  # noqa: BLE001
                self.db.log("voided_sweep_failed", error=repr(e)[:500])
            if self.open_hours():
                self.flush_queue(snap)
                self.chase(snap)
                transport.plan(self, snap)
                try:
                    from . import auction
                    auction.notify(self, snap)
                except Exception as e:  # noqa: BLE001
                    self.db.log("auction_list_failed", error=repr(e))
                self.morning_lists(snap)
                self.no_response(snap)
                from . import teamasks
                teamasks.overdue_texts(self, snap)
                from . import bundles, cover
                cover.tick(self, snap)
                try:  # vendors waiting on Glenside: remind the manager at 2 working hours, owner at 4
                    from . import jobstatus
                    jobstatus.tick(self, snap)
                except Exception as e:  # noqa: BLE001
                    self.db.log("job_status_tick_failed", error=repr(e)[:500])
                bundles.tidy(self, snap)  # old notices don't pile up on anyone's list (Marc, Dec 22)
                TT.flush(self, snap)
            elif TT.early_now(self):  # before texting hours: only a team member's picked morning text (Ben, 7 AM)
                TT.flush(self, snap, early=True)
            if hasattr(self.k, "write_vendor_stats"):
                self.k.write_vendor_stats(snap, self.today(), self.now())
        except SendCapReached as e:
            self.halt(f"run tried to send too many messages ({e})")
            res.halted = True
        except Exception as e:  # noqa: BLE001
            res.errors.append(repr(e))
            self.db.log("run_error", error=repr(e))
            self.alert(f"hourly run failed: {e!r}"[:300], halt=False)
        res.sent = self.out.count
        res.kintone_writes = self.writes
        self.db.log("run_end", sent=res.sent, kintone_writes=res.kintone_writes, errors=res.errors,
                    seconds=(self.now() - started).total_seconds())
        return res

    def recipient_failed(self, name: str, channel: str, to: str, e: Exception) -> None:
        """Twilio / Postmark refused one person's address. Skip them and keep going; tell Marc once
        a day per person so the number or email gets fixed on the lists."""
        self.db.log("recipient_rejected", person=name, channel=channel, to=to, error=str(e)[:300])
        k = f"recipient_rejected:{name}:{channel}:{self.today().isoformat()}"
        if not self.db.already_sent(k):
            self.db.mark_sent(k)
            self.alert(f"couldn't {'text' if channel == 'sms' else 'email'} {name} at {to}: {e}"[:300])

    def halt(self, reason: str) -> None:
        self.db.put("halted", "1")
        self.db.log("halted", reason=reason)
        self.alert(reason, halt=True)

    def alert(self, reason: str, halt: bool = False) -> None:
        body = T.health_alert(reason) if halt else f"{T.SIGN} problem: {reason}"
        self.db.log("health_alert", reason=reason)
        for channel, to in (("sms", self.cfg.alert_phone), ("email", self.cfg.alert_email)):
            if to:
                try:
                    self.out.send(person="Marc (alerts)", channel=channel, to=to, body=body,
                                  subject="Jimmy health alert", kind="alert", count_toward_cap=False)
                except Exception as e:  # noqa: BLE001
                    self.db.log("alert_failed", channel=channel, error=repr(e))

    # ----------------------------------------------------------------------
    def bookkeeping(self, snap: Snapshot) -> None:
        today = self.today()
        for car in snap.cars:
            self._write_car(car, {"jimmy_page": carpage.link(self.cfg, car)}, "jimmy", "car page link")
            for s in car.steps:
                ch: dict[str, Any] = {}
                if s.due and not s.original_due:
                    ch["original_due"] = s.due
                if s.completed and s.status != DONE:
                    ch["status"] = DONE
                if (s.status == SCHEDULED and s.drop_off and s.drop_off <= today and s.vendor
                        and not transport.off_site(snap, s.vendor)):
                    ch["status"] = AT_VENDOR  # on-site vendor: no move needed
                if s.type in self.cfg.inhouse_no_invoice and s.invoice_expected and s.bill_status in (BILL_NONE, "", None):
                    ch["invoice_expected"] = False
                if (self.cfg.chase_invoices and ch.get("status", s.status) == DONE
                        and ch.get("invoice_expected", s.invoice_expected) and not s.has_invoice_file
                        and s.invoice_amount is None and s.bill_status in (BILL_NONE, "", None)):
                    ch["bill_status"] = BILL_AWAITING
                awaiting_ok = A.needs_estimate(self, s) and s.estimate_status not in ("", EST_APPROVED)
                if s.due is None and s.vendor and s.drop_off and s.status != DONE and not awaiting_ok:
                    v = snap.person(s.vendor)
                    days = self.turnaround(snap, s)
                    if days:
                        ch["due"] = s.drop_off + timedelta(days=days)
                        ch.setdefault("original_due", ch["due"])
                if s.estimate is None and s.vendor:
                    v = snap.person(s.vendor)
                    if v and s.type in v.standard_price:
                        ch["estimate"] = v.standard_price[s.type]
                self._write_step(car, s, ch, "jimmy", "bookkeeping")
                A.ready_to_pay(self, car, s)
            self._recon_totals(car)
            self._location(car, snap)
            if car.status == IN_STOCK:
                self._friday_target(car, snap)

    def _recon_totals(self, car: Car) -> None:
        # Approved estimates are the cost (Marc: no full invoices). Total = finished
        # work; Unbilled = approved work still in progress.
        def cost(s: Step) -> float:
            if s.approved_estimate is not None:
                return s.approved_estimate
            return (s.invoice_amount or 0) if s.bill_status == BILL_APPROVED else 0
        total = sum(cost(s) for s in car.steps if s.status == DONE)
        unbilled = sum(cost(s) for s in car.steps if s.status != DONE)
        self._write_car(car, {"total_recon_cost": round(total, 2), "unbilled_recon": round(unbilled, 2)},
                        "jimmy", "recon totals")

    def _location(self, car: Car, snap: Snapshot) -> None:
        """Keep Current Location right. A step At vendor means the car is
        there. Otherwise the location only changes when someone reports it
        (picked up, dropped off), so a finished step leaves the car at that
        vendor, waiting for pickup."""
        ch: dict[str, Any] = {}
        if car.status == SOLD:
            if car.location_type != LOC_SOLD:
                ch = {"location_type": LOC_SOLD, "current_location": "Sold", "location_source": "car status"}
        else:
            at = [s for s in car.steps if s.status == AT_VENDOR and s.vendor]
            if at:
                v = at[0].vendor
                if not transport.off_site(snap, v):
                    v = f"{transport.home(self, car)} ({v} on site)"
                if car.current_location != v or car.location_type != LOC_VENDOR:
                    ch = {"location_type": LOC_VENDOR, "current_location": v, "location_source": "step status"}
            elif not car.current_location:
                ch = {"location_type": LOC_UNKNOWN, "current_location": "Unknown",
                      "location_source": "no report yet"}
        nxt = next((s for s in car.open_steps() if s.status != AT_VENDOR), None)
        dest = (nxt.vendor or f"{nxt.type} (no vendor yet)") if nxt else "Lot / Friday sale"
        if car.next_destination != dest:
            ch["next_destination"] = dest
        if "current_location" in ch:
            ch["location_since"] = self.now()
            self.db.log("location_change", car_id=car.id, old=car.current_location, new=ch["current_location"],
                        source=ch.get("location_source"))
        self._write_car(car, ch, "jimmy", "location")

    # ---- Friday targets ---------------------------------------------------
    def est_ready(self, car: Car, snap: Snapshot) -> tuple[date, Step | None]:
        today = self.today()
        t = today
        cause = None
        steps = car.open_steps()
        for i, s in enumerate(steps):
            if s.due:
                end = max(s.due, t)
            else:
                end = t + timedelta(days=self.turnaround(snap, s))
            if end >= t:
                t, cause = end, s
            if i < len(steps) - 1:
                t += timedelta(days=self.cfg.transport_days_between_vendors)
        return t, cause

    def friday_for(self, ready: date) -> date:
        """First sale whose cutoff (6 PM the night before) is on or after the ready date.
        Usually a Friday; a holiday week's sale can move (jimmy/salecal.py)."""
        from . import salecal
        return salecal.sale_for(ready, self.cfg.sale_cutoff_weekday, self)

    def cutoff_for(self, run: date) -> date:
        """The car must be complete by 6 PM the night before its run date."""
        from . import salecal
        return salecal.cutoff_for(run, self.cfg.sale_cutoff_weekday, self)

    def plan_steps(self, car: Car, snap: Snapshot, run: date) -> dict[str, date]:
        """Work backward from the cutoff: each open step's latest finish date
        that still makes the Target Run Date (turnaround + a transport day
        between steps)."""
        plan: dict[str, date] = {}
        end = self.cutoff_for(run)
        steps = car.open_steps()
        for i, s in enumerate(reversed(steps)):
            while end.weekday() >= 5:  # plan to a working day
                end -= timedelta(days=1)
            plan[s.id] = end
            end = end - timedelta(days=self.turnaround(snap, s))
            if i < len(steps) - 1:
                end -= timedelta(days=self.cfg.transport_days_between_vendors)
        return plan

    def _friday_target(self, car: Car, snap: Snapshot, tell: bool = True) -> None:
        """Marc, Dec 10: every car gets a Target Run Date at check-in (a person
        enters it in Kintone), all recon is planned backward from it, and any
        car off track shows on the dashboard. Jimmy never sets or moves the
        date. A car with no date, or whose sale passed without it, is off
        track until someone enters one; Jimmy suggests the earliest sale it
        can still make. tell=False: the person moving the date sees it on screen,
        so nobody is texted (runmove.py)."""
        today = self.today()
        ready, cause = self.est_ready(car, snap)
        target = car.target_sale
        ch: dict[str, Any] = {"est_ready_date": ready}
        suggest = self.friday_for(max(ready, today))
        if target is None or (today > self.cutoff_for(target) and car.open_steps()):
            missed = target is not None
            why = (f"missed Target Run Date {fmt_date(target)}; enter a new one" if missed
                   else "no Target Run Date entered at check-in")
            why += f" (earliest it can make: {fmt_date(suggest)})"
            ch.update({"off_track": "Yes", "off_track_reason": why,
                       "days_behind": (today - self.cutoff_for(target)).days if missed else 0})
            if missed and not self.db.already_sent(f"missed:{car.id}:{target}"):
                self.db.mark_sent(f"missed:{car.id}:{target}")
                ch["friday_slips"] = car.friday_slips + 1
                self.db.log("missed_run", car_id=car.id, old=target, suggested=suggest, slips=car.friday_slips + 1)
            self._write_car(car, ch, "jimmy", "target run date")
            k = f"offtrack:{car.id}:{target}"
            if not self.db.already_sent(k):
                # No text per car (Marc, Dec 21: go-live sent one text per car with no date). Every car
                # that needs a Target Run Date is ONE item on the person's list ("Enter Target Run Dates",
                # jimmy/todo.py), which the morning text already points to.
                self.db.mark_sent(k)
                self.db.log("off_track", car_id=car.id, target=target, reasons=[why])
            return
        from . import todo
        if todo.sale_passed(self, car):  # finished, but its sale is over and nobody marked it sold: no text, it's
            # part of the one "Enter Target Run Dates" item
            why = f"its {fmt_date(target)} sale is over and it isn't marked sold; enter a new date"
            ch.update({"off_track": "Yes", "off_track_reason": f"{why} (earliest it can make: {fmt_date(suggest)})",
                       "days_behind": (today - target).days if today > target else 0})
            self._write_car(car, ch, "jimmy", "target run date")
            return
        plan = self.plan_steps(car, snap, target)
        for s in car.open_steps():
            if plan.get(s.id) and s.planned_due != plan[s.id]:
                self._write_step(car, s, {"planned_due": plan[s.id]}, "jimmy", "plan to target run date")
        # off track: a step promised after its planned date, a step past its planned date, or the
        # projected finish after the cutoff
        cutoff = self.cutoff_for(target)
        reasons, worst, cause_step = [], 0, None
        for s in car.open_steps():
            pd = plan.get(s.id)
            if not pd:
                continue
            finish = s.due  # the vendor's (or department's) promised date
            if finish and finish > pd:
                behind = (finish - pd).days
                reasons.append(f"{s.type}{' at ' + s.vendor if s.vendor else ''} due {fmt_date(finish)}, "
                               f"plan {fmt_date(pd)}")
                if behind > worst:
                    worst, cause_step = behind, s
            elif today > pd:
                behind = (today - pd).days
                reasons.append(f"{s.type}{' at ' + s.vendor if s.vendor else ''} past plan {fmt_date(pd)}")
                if behind > worst:
                    worst, cause_step = behind, s
        from . import inspections  # a failed final check keeps the car off track until a new one passes
        failed = inspections.final_fail(self, car)
        if failed:
            reasons.insert(0, failed)
        # no open steps = the work is done; a finished car isn't late just because the cutoff went by (Marc, Dec 22:
        # on sale day every finished car showed as off track)
        if ready > cutoff and car.open_steps():
            worst = max(worst, (ready - cutoff).days)
            reasons.insert(0, f"projected ready {fmt_date(ready)}, cutoff {fmt_date(cutoff)} 6 PM")
            cause_step = cause_step or cause
        off = "Yes" if reasons else "No"
        ch.update({"off_track": off, "off_track_reason": "; ".join(reasons)[:500], "days_behind": worst})
        self._write_car(car, ch, "jimmy", "target run date")
        if off == "Yes" and car.off_track != "Yes":
            self.db.log("off_track", car_id=car.id, target=target, reasons=reasons, days_behind=worst)
            k = f"offtrack:{car.id}:{target}"
            if not self.db.already_sent(k):
                self.db.mark_sent(k)
                who = self._owner_of(snap, cause_step) if cause_step else snap.person(self.cfg.escalation_owner)
                if tell:
                    self._send(who, T.off_track(car, target, cutoff, reasons), kind="off_track", cars=[car],
                               steps=[cause_step] if cause_step else [])
        elif off == "No" and car.off_track == "Yes":
            self.db.log("back_on_track", car_id=car.id, target=target)

    # ---- chasing -----------------------------------------------------------
    def chase(self, snap: Snapshot) -> None:
        today = self.today()
        checkin: dict[str, list] = defaultdict(list)
        nudge: dict[str, list] = defaultdict(list)
        late: dict[str, list] = defaultdict(list)
        mgr_call: dict[tuple[str, str], list] = defaultdict(list)
        owner_esc: dict[tuple[str, str], list] = defaultdict(list)
        invoice: dict[str, list] = defaultdict(list)
        before: dict[str, list] = defaultdict(list)
        completed: dict[str, list] = defaultdict(list)
        estimate_asks = A.chase(self, snap)
        invoice_mgr: dict[tuple[str, str], list] = defaultdict(list)
        keys: list[str] = []
        open_ask_steps = {a["step_id"]: a for a in self.db.open_asks()}

        from . import learn
        remind = learn.value(self, "remind", float(self.cfg.remind_days_before_due))
        for car in snap.cars:
            if car.status == SOLD:
                continue
            for s in car.steps:
                v = s.vendor
                if self.is_dept(s):
                    continue  # in-house: the department manager's daily list covers it
                unapproved = A.needs_estimate(self, s) and s.estimate_status not in ("", EST_APPROVED)
                if s.is_open and v and s.due and s.status in (SCHEDULED, AT_VENDOR) and not unapproved:
                    if s.waiting_on == "Glenside":
                        continue  # chased on the manager's morning list instead
                    left = (s.due - today).days
                    if 0 <= left <= remind:
                        k = f"checkin:{s.id}:{s.due}"
                        if not self.db.already_sent(k):
                            checkin[v].append((car, s)); keys.append(k)
                        else:
                            ask = open_ask_steps.get(s.id)
                            if ask and business_days_between(self.cfg, local(self.cfg, ask["ts"]).date(), today) >= 1:
                                k2 = f"nudge:{s.id}:{s.due}"
                                if not self.db.already_sent(k2):
                                    nudge[v].append((car, s)); keys.append(k2)
                                elif left == 0:
                                    k3 = f"mgrcall:{s.id}:{s.due}"
                                    if not self.db.already_sent(k3):
                                        mgr_call[(v, s.owner)].append((car, s)); keys.append(k3)
                    elif left < 0:
                        days_late = -left
                        k = f"late:{s.id}:{today}"
                        if not self.db.already_sent(k):
                            late[v].append((car, s, days_late)); keys.append(k)
                        if days_late >= self.cfg.owner_escalation_days_late:
                            k2 = f"owner:{s.id}:{s.due}"
                            if not self.db.already_sent(k2):
                                owner_esc[(v, s.owner)].append((car, s, days_late)); keys.append(k2)
                recent = s.drop_off is None or (today - s.drop_off).days <= 2  # don't ask mid-job
                if (s.status == AT_VENDOR and self.needs_photos(s) and s.before_photos == 0 and recent
                        and not A.needs_estimate(self, s)):
                    k = f"before:{s.id}"
                    if not self.db.already_sent(k):
                        before[v].append((car, s)); keys.append(k)
                if s.done_reported and s.status != DONE and self.needs_photos(s) and s.after_photos == 0:
                    k = f"completed:{s.id}:{today}"  # daily until the completed photos come in
                    if not self.db.already_sent(k) and s.done_reported < today:
                        completed[v].append((car, s)); keys.append(k)
                need_inv = (self.cfg.chase_invoices and s.status == DONE and s.bill_status == BILL_AWAITING
                            and bool(v))
                if need_inv:
                    k = f"inv:{s.id}"
                    if not self.db.already_sent(k):
                        invoice[v].append((car, s, True, False)); keys.append(k)
                if self.cfg.chase_invoices and s.status == DONE and s.bill_status == BILL_AWAITING and v:
                    if s.completed and business_days_between(self.cfg, s.completed, today) >= self.cfg.invoice_wait_days:
                        k2 = f"invmgr:{s.id}"
                        if not self.db.already_sent(k2):
                            invoice_mgr[(v, s.owner)].append((car, s)); keys.append(k2)

        def go(p: Person | None, body: str, kind: str, items: list, ask: bool) -> None:
            cars = [i[0] for i in items]
            steps = [i[1] for i in items]
            self._send(p, body, kind=kind, cars=cars, steps=steps, ask=ask)
            for s in steps:
                self._write_step(next(c for c in cars if c.id == s.car_id), s, {"last_contact": self.now()},
                                 "jimmy", kind)

        # one message per vendor per run, with every section that applies
        per_vendor: dict[str, tuple[list[str], list, list[str]]] = defaultdict(lambda: ([], [], []))
        for kind, groups, render in (
            ("late", late, lambda it: T.vendor_late(sorted(it, key=lambda x: -x[2]))),
            ("checkin", checkin, T.vendor_checkin),
            ("nudge", nudge, T.vendor_nudge),
            ("estimate", estimate_asks, T.vendor_estimate_request),
            ("before_photos", before, T.vendor_before_photos),
            ("completed_photos", completed, T.vendor_completed_photos),
            ("invoice", invoice, T.vendor_closeout),
        ):
            for v, items in groups.items():
                bodies, its, kinds = per_vendor[v]
                bodies.append(render(items))
                its.extend(items)
                kinds.append(kind)
        for v, (bodies, its, kinds) in per_vendor.items():
            go(snap.person(v), T.combine(bodies), "+".join(kinds), its, True)
        for (v, owner), items in mgr_call.items():
            vp = snap.person(v)
            go(snap.person(owner) or snap.person(self.cfg.escalation_owner),
               T.manager_call_vendor(v, vp.mobile if vp else "", items), "call_vendor", items, False)
        for (v, owner), items in owner_esc.items():
            go(snap.person(self.cfg.escalation_owner), T.owner_escalation(v, owner, items), "owner_escalation",
               items, False)
        for (v, owner), items in invoice_mgr.items():
            go(snap.person(owner) or snap.person(self.cfg.escalation_owner), T.manager_invoice_overdue(v, items),
               "invoice_manager", items, False)
        for k in keys:
            self.db.mark_sent(k)

    # ---- morning lists -------------------------------------------------------------
    def morning_lists(self, snap: Snapshot) -> None:
        today = self.today()
        lists: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for car in snap.cars:
            if car.status == SOLD:
                continue
            for s in car.steps:
                o = s.owner or self.cfg.escalation_owner
                if self.is_dept(s):
                    continue
                if s.status == NOT_SCHEDULED or (s.is_open and (not s.vendor or not s.due)):
                    lists[o]["Needs scheduling"].append(f"{car.label}: {s.type}"
                                                        f"{'' if s.vendor else ', no vendor'}"
                                                        f"{'' if s.due else ', no due date'}")
                elif s.is_open and s.due and s.due < today:
                    lists[o]["Past due"].append(f"{car.label}: {s.type} at {s.vendor}, {(today - s.due).days}d late")
                if s.status == PROBLEM:
                    lists[o]["Problems"].append(f"{car.label}: {s.type} at {s.vendor or '?'}")
                if s.waiting_on == "Glenside" and s.is_open:
                    lists[o]["Vendor waiting on us"].append(f"{car.label}: {s.type} at {s.vendor}")
                if (s.bill_status == BILL_AWAITING and s.completed
                        and business_days_between(self.cfg, s.completed, today) >= self.cfg.invoice_wait_days):
                    lists[o]["Missing invoices"].append(f"{car.label}: {s.type} at {s.vendor}, done {fmt_date(s.completed)}")
        for name, moves in transport.morning_moves(self, snap).items():
            lists[name]["Car moves"].extend(moves)
        for name, lines_ in A.morning_lines(self, snap).items():
            lists[name]["Estimates waiting for your answer (reply Y/N + number)"].extend(lines_)
        for car in snap.cars:
            for s in car.steps:
                if (A.needs_estimate(self, s) and s.estimate_status == A.EST_AWAITING and s.drop_off
                        and business_days_between(self.cfg, s.drop_off, today) >= 1):
                    lists[s.owner or self.cfg.escalation_owner]["No estimate yet"].append(
                        f"{car.label}: {s.type} at {s.vendor}")
                if s.done_reported and s.status != DONE and s.done_reported < today:
                    lists[s.owner or self.cfg.escalation_owner]["Done, waiting for completed photos"].append(
                        f"{car.label}: {s.type} at {s.vendor}")
        for name, sections in lists.items():
            if not any(sections.values()):
                continue
            k = f"morning:{name}:{today}"
            if self.db.already_sent(k):
                continue
            self._send(snap.person(name) or snap.person(self.cfg.escalation_owner),
                       T.morning_list(name, dict(sections)), kind="morning_list")
            self.db.mark_sent(k)
        self.department_lists(snap)

    def department_lists(self, snap: Snapshot) -> None:
        """Daily list for each in-house department manager (Parts, Detail...):
        what is coming to them, what is ready to start, what is due and late."""
        today = self.today()
        from . import roles
        pairs = list(roles.dept_pairs(self, snap))
        for car in snap.cars:  # plus steps given to one in-house person (any step type)
            for s in car.open_steps():
                if not s.vendor and roles.inhouse_of(self, s.id) and (s.type, self.dept_doer(snap, s, car)) not in pairs:
                    pairs.append((s.type, self.dept_doer(snap, s, car)))
        for dept, mgr_name in pairs:
            k = (f"dept:{dept}:{today}" if self.cfg.departments.get(dept) == mgr_name
                 else f"dept:{dept}:{mgr_name}:{today}")
            if self.db.already_sent(k):
                continue
            parts = dept.lower() == "parts"
            sec: dict[str, list[str]] = defaultdict(list)
            for car in snap.cars:
                if car.status == SOLD:
                    continue
                opens = car.open_steps()
                for s in opens:
                    if s.type != dept or not self.is_dept(s) or self.dept_doer(snap, s, car) != mgr_name:
                        continue
                    earlier = [o for o in opens if o.order < s.order]
                    new = not parts and s.status == NOT_SCHEDULED and s.due and s.due >= today
                    by = f", due {fmt_date(s.due)}" if new else ""  # a check-in Fail comes with a due date
                    if s.status in (NOT_SCHEDULED, SCHEDULED) and not s.due or new:
                        if parts:
                            sec["Need ordering"].append(f"{car.label}{': ' + s.notes if s.notes else ''}")
                        elif earlier:
                            eta = max((o.due for o in earlier if o.due), default=None)
                            sec["Coming to you"].append(f"{car.label}, after {earlier[-1].type}"
                                                        f"{' (about ' + fmt_date(eta) + ')' if eta else ''}{by}")
                        else:
                            sec["Ready to start"].append(f"{car.label}{by}")
                    elif s.due and s.due < today:
                        sec["Late" if not parts else "Parts late"].append(
                            f"{car.label}, due {fmt_date(s.due)}, {(today - s.due).days}d late")
                    elif s.due and (s.due - today).days <= 1:
                        sec["Due today/tomorrow" if not parts else "Arriving today/tomorrow"].append(
                            f"{car.label}, due {fmt_date(s.due)}")
                    elif s.due:
                        sec["In progress" if not parts else "On order"].append(f"{car.label}, due {fmt_date(s.due)}")
            if not any(sec.values()):
                continue
            order = (["Need ordering", "Parts late", "Arriving today/tomorrow", "On order"] if parts
                     else ["Late", "Due today/tomorrow", "Ready to start", "In progress", "Coming to you"])
            body = T.department_list(dept, mgr_name, {t: sec[t] for t in order if sec.get(t)})
            self._send(snap.person(mgr_name) or snap.person(self.cfg.escalation_owner), body,
                       kind=f"dept_{dept.lower()}")
            self.db.mark_sent(k)

    # ---- unresponsive contacts --------------------------------------------------------
    def no_response(self, snap: Snapshot) -> None:
        now = self.now()
        for st in self.db.all_contacts():
            first = st.get("first_unanswered_ts")
            if not first or st.get("status") == "No Response":
                continue
            p = snap.person(st["person"])
            if p is None:
                continue
            if not st.get("other_channel_ts"):
                if business_hours_between(self.cfg, first, now) >= self.cfg.no_response_business_hours:
                    last = self.db.messages("out", person=p.name)
                    original = last[-1]["body"] if last else ""
                    other = "email" if (p.email and p.mobile) else None
                    if other:
                        try:
                            self.out.send(person=p.name, channel="email", to=p.email,
                                          body=T.no_response_other_channel(p.name, original),
                                          subject="Glenside Auto Sales: please reply", kind="no_response")
                        except RecipientRejected as e:
                            self.recipient_failed(p.name, "email", p.email, e)
                    self.db.set_contact(p.name, other_channel_ts=now)
                    self.db.log("no_response_other_channel", person=p.name, tried=other)
            elif business_hours_between(self.cfg, st["other_channel_ts"], now) >= self.cfg.no_response_business_hours:
                self.db.set_contact(p.name, status="No Response")
                self.db.log("contact_no_response", person=p.name)
                self.k.update_person(p, {"contact_status": "No Response"})
                # manager: owner of an open step with this vendor, else the escalation owner
                mgr = None
                for car in snap.cars:
                    for s in car.steps:
                        if s.vendor == p.name and s.is_open and s.owner:
                            mgr = snap.person(s.owner)
                mgr = mgr or snap.person(self.cfg.escalation_owner)
                self._send(mgr, T.no_response_manager(p.name, p.kind, p.mobile, p.email), kind="no_response_mgr")
                if mgr:
                    self.db.open_ask(mgr.name, "contact_update", None, None, f"new contact for {p.name}", ts=now)

    def flush_queue(self, snap: Snapshot) -> None:
        for m in self.db.queued():
            try:
                self.out.send(person=m["person"], channel=m["channel"], to=m["intended_to"], body=m["body"],
                              subject=m["subject"] or "Glenside Auto Sales", car_ids=m["car_ids"],
                              step_ids=m["step_ids"], kind=m["provider_id"] or "queued")
            except RecipientRejected as e:
                self.recipient_failed(m["person"], m["channel"], m["intended_to"], e)
            finally:
                self.db.mark_flushed(m["id"])

    # ======================================================================
    # replies
    def _items_for(self, snap: Snapshot, p: Person) -> list[dict]:
        out = []
        from . import cover
        names = {p.name} | set(cover.covering(self, p.name)) if p.kind == "team" else {p.name}
        for car in snap.cars:
            for s in car.steps:
                quoting = p.kind == "vendor" and any(
                    a["kind"] == "quote" and a["step_id"] == s.id for a in self.db.open_asks(p.name))
                mine = (s.vendor == p.name or quoting) if p.kind == "vendor" else (
                    s.owner in names or (self.is_dept(s) and self.dept_doer(snap, s, car) in names))
                relevant = s.is_open or s.bill_status == BILL_AWAITING or (s.done_reported and s.status != DONE)
                if mine and relevant and car.status != SOLD:
                    out.append({"step_id": s.id, "car": car.label, "stock": car.stock, "vin_last6": car.vin[-6:],
                                "step": s.type, "vendor": s.vendor, "status": s.status, "due": s.due,
                                "bill_status": s.bill_status, "estimate_status": s.estimate_status,
                                "approved_estimate": s.approved_estimate,
                                "quote_request": s.vendor != p.name and p.kind == "vendor"})
        from .roles import tagged
        if p.kind == "team" and (tagged(p, "Driver") or p.name == self.cfg.dispatcher):
            out = transport.items_for_driver(self, snap) + out
        return out[:60]

    @staticmethod
    def _is_ask(body: str) -> bool:
        from . import askjimmy
        return askjimmy.is_ask(body)

    def handle_inbound(self, channel: str, from_addr: str, body: str,
                       media: list[tuple[bytes, str]] | None = None, as_person: Person | None = None,
                       email: dict | None = None) -> list[str]:
        """Handle one text or email (or, with channel "web", a tap on someone's
        to-do page). Returns the bodies of replies (for tests/logging). email: the whole
        email (inbox.from_postmark) for Office > Inbox, when it came from Postmark."""
        self._email = email
        self._bill_results = []
        try:
            return self._handle_inbound(channel, from_addr, body, media, as_person)
        finally:
            self._in_reply_to = None
            self._email = None

    def _inbox(self, snap: Snapshot, p: Person | None, channel: str, from_addr: str, body: str, why: str,
               status: str = "new", result: str = "", media: list[tuple[bytes, str]] | None = None,
               text_ok: bool = False) -> int | None:
        """An email that isn't an invoice and that Jimmy didn't fully handle: Office > Inbox
        (jimmy/inbox.py, Marc Dec 19) for a person to check. Texts only with text_ok: a teammate's text Jimmy
        can't act on, or a picture that isn't a bill (Marc, Dec 21: Danny's arbitration screenshot with two tasks)."""
        email = getattr(self, "_email", None)
        if channel != "email":
            if not (text_ok and channel == "sms" and p is not None and p.kind == "team"):
                return None
            from .util import fmt_time
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "application/pdf": "pdf"}
            email = {"message_id": "", "from_addr": from_addr, "from_name": p.name,
                     "subject": f"Text from {p.name}, {fmt_time(self.cfg, self.now())}", "text": body,
                     "files": [{"name": f"picture-{i + 1}.{ext.get(c, 'bin')}", "ctype": c, "blob": b}
                               for i, (b, c) in enumerate(media or [])]}
        from . import inbox
        try:
            return inbox.file(self, snap, email=email, from_addr=from_addr, body=body,
                              sender=p, why=why, status=status, result=result)
        except Exception as e:  # noqa: BLE001  never lose the reply path over the inbox
            self.db.log("inbox_file_failed", from_addr=from_addr[:200], error=repr(e)[:300])
            return None

    def _not_bills(self) -> bool:
        return any(r.get("status") == "not_a_bill" for r in getattr(self, "_bill_results", []))

    def _paper_why(self) -> str:
        from . import papers
        return next((papers.WHY[r["doc_type"]] for r in self._bill_results
                     if r.get("status") == "not_a_bill" and r.get("doc_type") in papers.WHY), "attachment isn't an invoice")

    def _bill_email(self, snap: Snapshot, p: Person | None, channel: str, from_addr: str, body: str) -> bool:
        """An email whose attachment went to Invoices is listed in the Inbox too, so no email is invisible. It's
        there to check (True) when the email names cars the paper doesn't (Kevin, Dec 22: a photo of the check, and
        the two cars only in the email); otherwise it's under Jimmy handled."""
        em = getattr(self, "_email", None)
        if channel != "email" or not em:
            return False
        from . import bills, inbox
        docs = [bills.doc(self, r["doc_id"]) or {} for r in self._bill_results if r.get("doc_id") and r["status"] != "logo"]
        named = any(ln.get("car_id") for d in docs for ln in (d.get("reading") or {}).get("lines") or [])
        done = bool(docs) and all(d.get("status") in ("filed", "applied") for d in docs)  # e.g. an order filed by the stock in the email
        if not named and not done and inbox.match_cars(snap, f"{em.get('subject') or ''}\n{em.get('text') or body}"):
            return self._inbox(snap, p, channel, from_addr, body, "the cars are in the email, not on the paper") is not None
        did = [r["reply"] for r in self._bill_results if r["status"] == "applied"]
        if any(r["status"] not in ("applied", "logo") for r in self._bill_results):
            did.append("The attachment is on Office > Invoices.")
        self._inbox(snap, p, channel, from_addr, body, "paper read and applied" if len(did) and docs and
                    all(d.get("status") == "applied" for d in docs) else "bill attached", status="auto", result=" ".join(did))
        return False

    def _handle_inbound(self, channel: str, from_addr: str, body: str,
                        media: list[tuple[bytes, str]] | None = None, as_person: Person | None = None) -> list[str]:
        body = (body or "").strip()
        from . import imagefix
        media = [imagefix.fix(b, c) for b, c in (media or [])]  # HEIC -> JPEG, big photos shrunk
        now = self.now()
        self.db.add_message(ts=now, direction="in", channel=channel, from_addr=from_addr, body=body,
                            status="received", person=None)
        self.db.log("message_received", channel=channel, from_addr=from_addr, body=body, media=len(media))
        word = body.lower().strip(" .!")
        is_marc = from_addr and (
            (norm_phone(from_addr) and norm_phone(from_addr) in (norm_phone(self.cfg.alert_phone),
                                                                  norm_phone(self.cfg.test_phone)))
            or from_addr.lower() in ({self.cfg.alert_email.lower(), self.cfg.test_email.lower()} - {""})
        )
        if is_marc and word == "resume":
            self.db.put("halted", "0")
            self.db.log("resumed", by=from_addr)
            return self._reply_raw(channel, from_addr, "Marc", f"{T.SIGN}: sending resumed.")

        try:
            snap = self.k.snapshot()
        except Exception:
            if channel == "sms" and word in STOP_WORDS:
                # Kintone or the sheet is down: still keep the STOP, by phone number (Outbox checks it)
                ph = norm_phone(from_addr) or from_addr
                self.db.set_contact(ph, opted_out=1)
                self.db.log("opt_out", person=ph, from_addr=from_addr, note="lists unreadable; kept by phone")
                return []
            raise
        if channel == "email" and self._email and as_person is None:
            # NextGear's receipts, notices and title alerts, Manheim's daily payments: recorded with no person (automail.py, Marc Dec 25)
            from . import inbox as _ib, automail
            who = snap.person_by_contact(from_addr)
            told = automail.take(self, snap, self._email, who, from_addr)
            if told is not None:
                if who is None or who.kind != "team" or not _ib.FWD_RE.match(self._email.get("subject") or ""):
                    return []  # an automatic forward: nobody is waiting for an answer
                from . import statements
                return self._reply_raw(channel, from_addr, who.name, f"{T.SIGN}: got it. " + (
                    told if statements.can_upload(self, who) else "Jimmy filed this email."), who)
        acting_as = None
        implicit = False  # test mode: read as from the last person Marc was shown, not one he named
        if self.cfg.test_mode and is_marc:
            m = re.match(r"\s*as\s+(.+?):\s*(.*)$", body, re.S | re.I)
            if m:
                acting_as, body = m.group(1), m.group(2).strip()
            elif self._is_ask(body) or help_.question_in(body) is not None:  # Marc asking Jimmy himself,
                acting_as = None  # not answering as someone else
            else:
                acting_as, implicit = self.db.get("test_last_recipient"), True
                dm = A.DECISION_RE.match(body) or A.YALL_RE.match(body)
                multi = A.multi_decisions(body)
                pend = self.db.estimates(status="pending")
                if (dm or multi) and pend:  # an approval answer: read it as from the person it was sent to
                    code = (dm.group(2) if dm and dm.re is A.DECISION_RE else None) or (multi[0][1] if multi else None)
                    hit = [e for e in pend if code and e["id"] == int(code)] or pend[-1:]
                    acting_as = hit[0]["approver"]
            word = body.lower().strip(" .!")
        p = snap.person(acting_as) if acting_as else snap.person_by_contact(from_addr)
        if as_person is not None:
            p = snap.person(as_person.name)

        if channel == "sms" and (word in STOP_WORDS or word in START_WORDS) and implicit:
            # Marc's own STOP / START in test mode is about his phone (Twilio acts on it too),
            # not about the vendor or teammate whose test text he saw last
            p, acting_as = snap.person_by_contact(from_addr), None
        ph = norm_phone(from_addr) if not acting_as and as_person is None else ""
        if channel == "sms" and word in STOP_WORDS:
            who = p.name if p else from_addr
            self.db.set_contact(who, opted_out=1)
            if ph and ph != who:
                self.db.set_contact(ph, opted_out=1)  # by number too
            self.db.log("opt_out", person=who, from_addr=from_addr)
            if p and p.kind == "vendor":
                self.k.update_person(p, {"opted_in": False})
            return []  # Twilio's opt-out handling sends the confirmation
        if channel == "sms" and word in START_WORDS:
            who = p.name if p else from_addr
            self.db.set_contact(who, opted_out=0)
            if ph and ph != who:
                self.db.set_contact(ph, opted_out=0)
            self.db.log("opt_in", person=who, from_addr=from_addr)
            if p and p.kind == "vendor":
                self.k.update_person(p, {"opted_in": True})
            return []
        if word in HELP_WORDS:
            hint = help_.HELP_HINT if help_.can_use(p) else ""  # team members can ask a how-to question (help.py)
            return self._reply_raw(channel, from_addr, p.name if p else from_addr,
                                   T.help_text(self.cfg.support_line) + hint)
        from . import inbox as _inbox
        _em = getattr(self, "_email", None) or {}
        forwarded = channel == "email" and _inbox.looks_forwarded(_em.get("subject", ""), _em.get("text") or body)
        # A teammate's own new email (not a reply to Jimmy) is for the Inbox too: a person acts on it, and it never
        # moves a car by itself (Marc, Dec 22: Kevin's "2 vehicles transport. Manheim to Salem")
        for_inbox = forwarded or (channel == "email" and bool(_em) and p is not None and p.kind == "team"
                                  and not _inbox.is_reply(_em.get("subject", "")))
        if not media and p is not None and p.kind == "team" and not for_inbox:
            # "Move stock B96936 to C&H Quality Car Care" (fixloc.py). Not a forwarded email: an arbitration or
            # transport email saying a car "is located at ..." is for the Inbox (Marc, Dec 21)
            from . import fixloc, textrun
            if channel == "sms":  # "Please add stock 301458 to 12.29 run list" (textrun.py)
                put = textrun.text_run_date(self, snap, p, body)
                if put is not None:
                    self.db.log("run_date_text", person=p.name, body=body[:400], reply=put[:400])
                    return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: {put}", p)
            moved = fixloc.text_move(self, snap, p, body)
            if moved is not None:
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: {moved}", p)
        if not media and help_.question_in(body) is not None:  # "Help how do I ...": how-to answers, any team member
            from . import askjimmy
            helper = p if help_.can_use(p) else askjimmy.bootstrap_owner(self, from_addr)
            if helper is not None:
                handled = help_.handle_message(self, helper, channel, from_addr, body)
                if handled is not None:
                    return handled

        if forwarded and not any(c == "application/pdf" for _b, c in media):  # eBay's or Amazon's order email itself
            from . import stores
            order = stores.order_email(_em, p)
            if order is not None:
                media = [(order, "application/pdf")]  # instead of the email's logos
        reports: list[str] = []
        if channel == "email" and _em and p is not None and p.kind == "team":
            from . import papers  # spreadsheets, Word files and attached emails (Marc, Dec 29: every file read and applied)
            reports, more = papers.open_files(self, snap, p, _em)
            media = media + more
            if reports and not media:
                self._inbox(snap, p, channel, from_addr, body, "report read and applied", status="auto", result=" ".join(reports))
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: got it. " + " ".join(reports), p)

        if media and (self.cfg.read_only or p is None) and not (p is not None and p.kind == "vendor"
                                                                  and not self.cfg.read_only):
            # forwarded invoices, estimates and statements (jimmy/bills.py): kept and matched in Jimmy's own
            # database, so this works in read-only mode and from people not on the lists yet
            lines = self._bills_intake(snap, p, channel, from_addr, body, media)
            if self._not_bills():  # a photo or paper that isn't a bill: a person looks (inbox.py)
                eid = self._inbox(snap, p, channel, from_addr, body, self._paper_why())
                if eid is not None and p is not None:
                    from . import papers
                    papers.in_inbox(self, p, eid, self._bill_results)
            else:
                self._bill_email(snap, p, channel, from_addr, body)
            if p is None and not (channel == "email" and all(r.get("status") == "not_a_bill"
                                                             for r in self._bill_results)):
                self.alert(f"bill from unknown sender {from_addr}: " + " / ".join(lines)[:300])
            lines = reports + lines
            return self._reply_raw(channel, from_addr, p.name if p else from_addr, f"{T.SIGN}: " + " ".join(lines), p) \
                if p is not None else []
        # an emailed answer has a signature under it ("Napa", then Kevin's name and phone, Dec 22): the first line
        # is the answer
        said = _inbox.first_line(body) if channel == "email" and _em and _inbox.is_reply(_em.get("subject", "")) else body
        if p is not None and not media and body and not for_inbox:  # the answer to "which vendor is this bill from?"
            from . import bills, papers, stores
            got = papers.answer(self, snap, p, said)
            if got is not None:  # "301458": the car a title or report is for
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: {got}", p)
            got = stores.answer(self, snap, p, said, (_em.get("text") or "") if channel == "email" else "")
            if got is not None:  # "301458": the car an eBay or Amazon order is for
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: " + got, p)
            got = bills.answer_amount(self, snap, p, said)
            if got is not None:  # "$84.17": the amount Jimmy couldn't read on a receipt
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: {got}", p)
            got = bills.answer_vendor(self, snap, p, said, (_em.get("text") or "") if channel == "email" else "")
            if got is not None:
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: " + got[:1].upper() + got[1:], p)
        if self.cfg.read_only:  # read-only mode: only Ask Jimmy questions are answered (they change nothing)
            from . import askjimmy
            asker = askjimmy.read_only_asker(self, from_addr) or \
                (p if (p is not None and p.kind == "team") else askjimmy.bootstrap_owner(self, from_addr))
            # a forwarded email is for the Inbox, not an Ask Jimmy question, unless it starts with "Ask"
            # (Marc, Dec 21: his forward to jimmy@ was answered as a question and never reached the Inbox)
            if asker is not None and not media and (askjimmy.is_ask(body) or
                                                    (askjimmy.has_permission(self, asker) and not forwarded)):
                handled = askjimmy.handle_message(self, asker, channel, from_addr, body)
                if handled is not None:
                    return handled
            self.db.log("inbound_ignored", channel=channel, from_addr=from_addr[:200], body=body[:1600],
                        reason="read-only mode: a forward, for the Inbox" if forwarded else
                        "read-only mode, and the sender isn't a team member with Prompt Permission")
            why = f"forwarded by {p.name}" if forwarded and p is not None else "read-only mode"
            self._inbox(snap, p, channel, from_addr, body, why)  # a person still sees it (inbox.py)
            return []
        if p is None and not media:
            from . import askjimmy  # an owner from JIMMY_OWNER_PHONES / JIMMY_OWNER_EMAILS asking before the Team tab is filled
            boot = askjimmy.bootstrap_owner(self, from_addr)
            if boot is not None and askjimmy.is_ask(body):
                handled = askjimmy.handle_message(self, boot, channel, from_addr, body)
                if handled is not None:
                    return handled
        if p is None:
            self.db.log("unknown_sender", from_addr=from_addr, body=body)
            if channel == "email":  # the auction, a transporter, another dealer: Office > Inbox
                self._inbox(snap, p, channel, from_addr, body, "sender not on our lists")
                return []
            self.alert(f"message from unknown sender {from_addr}: {body[:200]}")
            return []

        self._in_reply_to = p.name
        self.db.set_contact(p.name, first_unanswered_ts=None, other_channel_ts=None, last_reply_ts=now,
                            status="Active")
        if p.contact_status == "No Response":
            self.k.update_person(p, {"contact_status": "Active"})
        self.db.log("reply_from", person=p.name, channel=channel, acting_as=acting_as)
        items = self._items_for(snap, p)
        done_lines: list[str] = []
        needs_human: list[str] = []
        why = "Jimmy couldn't do all of this himself"  # often he read it fine but has no way to do it (Connor, Dec 28)

        if not media and p.kind == "team":
            from . import askjimmy  # Ask Jimmy by text or email (Prompt Permission people)
            if askjimmy.is_ask(body):
                asker = p
                if is_marc and self.cfg.test_mode and not as_person and acting_as == self.db.get("test_last_recipient"):
                    asker = snap.person_by_contact(from_addr) or snap.person(self.cfg.escalation_backup) or p
                handled = askjimmy.handle_message(self, asker, channel, from_addr, body)
                if handled is not None:
                    return handled
            decided = A.handle_decision(self, snap, p, said)
            if decided is not None:
                self.db.close_asks(p.name, None)
                return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: " + "\n".join(decided), p)
            from . import inbox
            if for_inbox:
                # a teammate's email, or one they forward from the auction or a transporter: a person checks it (inbox.py)
                eid = self._inbox(snap, p, channel, from_addr, body, f"forwarded by {p.name}" if forwarded else
                                  f"from {p.name}")
                if eid is not None:
                    row = inbox.get(self, eid) or {}
                    if (row.get("reading") or {}).get("arb_done") and row.get("result"):  # put on its page (arbmail.py)
                        return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: got it. {row['result']}"
                                               + ("" if row.get("status") == inbox.AUTO else
                                                  " It's in the Inbox for someone to check off."), p)
                    return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: got it. It's in the Inbox "
                                           "for the office to check and send to the right people.", p)

        car_photos: list[tuple[bytes, str]] = []
        est_docs: list[tuple[bytes, str]] = []
        if media and p.kind == "team":  # a team member forwarding paperwork (jimmy/bills.py)
            got = reports + self._bills_intake(snap, p, channel, from_addr, body, media)
            if self._not_bills():  # a screenshot or paper that isn't a bill, maybe with tasks: a person looks
                keep = [m for m, r in zip(media, self._bill_results) if r.get("status") == "not_a_bill"] or media
                eid = self._inbox(snap, p, channel, from_addr, body, self._paper_why(), media=keep,
                                  text_ok=True)
                if eid is not None:
                    from . import inbox, papers
                    papers.in_inbox(self, p, eid, self._bill_results)
                    row = inbox.get(self, eid) or {}
                    got = [x for x in got if "doesn't look like an invoice" not in x]
                    if (row.get("reading") or {}).get("arb_done"):
                        got.append(row["result"] + " It's in the Inbox for someone to check off.")
                    elif not all(r.get("asked") for r in self._bill_results if r["status"] == "not_a_bill"):
                        got.append("It's in the Inbox for the office to check.")
            elif self._bill_email(snap, p, channel, from_addr, body):
                got.append("Your email is in the Inbox for the office to check.")
            return self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: " + " ".join(got), p)
        for blob, ctype in media:
            try:
                kind = self.brain.classify_image(blob, ctype) if p.kind == "vendor" else "other"
            except Exception as e:  # noqa: BLE001  (Claude down or out of credit: keep the file for a person)
                needs_human.append(self._keep_unread(p, blob, ctype, "image", e))
                continue
            if kind == "vehicle":
                car_photos.append((blob, ctype))
                continue
            if kind == "other" and p.kind != "vendor":
                needs_human.append(f"an image from {p.name}")
                continue
            if kind == "estimate":
                est_docs.append((blob, ctype))
                continue
            done_lines += self._bills_intake(snap, p, channel, from_addr, body, [(blob, ctype)], vendor_reply=True)
        photos_ok = True
        if car_photos:  # before photos first, so an estimate in the same text can go straight to approval
            line = self._handle_photos(snap, p, body, car_photos)
            if line.startswith("ok:"):
                done_lines.append(line.removeprefix("ok:").strip())
            else:
                photos_ok = False
        for blob, ctype in est_docs:
            try:
                line = self._handle_estimate_doc(snap, p, items, blob, ctype, body)
            except Exception as e:  # noqa: BLE001
                needs_human.append(self._keep_unread(p, blob, ctype, "estimate", e))
                continue
            (done_lines if line.startswith("ok:") else needs_human).append(line.removeprefix("ok:").strip())
        if not photos_ok:  # ask the vendor which car; nothing else to do with this message
            return self._reply_raw(channel, from_addr, p.name, T.photo_which_car(), p)

        caption_words = {"before", "after", "photo", "photos", "pic", "pics", "picture", "pictures", "for", "of",
                         "completed", "complete", "done", "finished", "estimate", "stock", "the", "and", "here"}
        just_caption = bool(media) and all(w in caption_words or w.isdigit()
                                           for w in re.findall(r"[a-z0-9]+", body.lower()))
        if body and not just_caption:
            try:
                reading = self.brain.read_reply(p.name, p.kind, body, items, self.today())
            except Exception as e:  # noqa: BLE001  (Claude down: a person reads it instead of it being lost)
                self.db.log("reply_read_failed", person=p.name, error=repr(e)[:300])
                from .brain import Reading
                reading = Reading(summary="Jimmy couldn't read this reply", needs_human=True)
                why = "Jimmy couldn't read it"
            self.db.log("reply_read", person=p.name, summary=reading.summary, needs_human=reading.needs_human,
                        actions=[a.__dict__ for a in reading.actions])
            done_lines += self._apply(snap, p, reading)
            if reading.needs_human or not reading.actions:
                needs_human.append(f'"{body[:300]}"')

        replies: list[str] = []
        if self._not_bills():
            needs_human.append("an attachment that isn't an invoice")
        if needs_human and (channel == "email" or (channel == "sms" and p.kind == "team")) and \
                self._inbox(snap, p, channel, from_addr, body, why,
                            result="; ".join(done_lines), media=media, text_ok=True) is not None:
            needs_human = []  # on Office > Inbox instead of a text to the manager (inbox.py)
            if not done_lines:
                replies += self._reply_raw(channel, from_addr, p.name, f"{T.SIGN}: thanks, Glenside's office will "
                                           "look at this.", p)
        elif done_lines and channel == "email":
            self._inbox(snap, p, channel, from_addr, body, "Jimmy handled it", status="auto", result="; ".join(done_lines))
        if needs_human:
            first_owner = next((s.owner for c in snap.cars for s in c.steps
                                if s.vendor == p.name and s.is_open and s.owner), None)
            mgr = snap.person(first_owner) if first_owner else None
            mgr = mgr or snap.person(self.cfg.escalation_backup)
            self._send(mgr, f"{T.SIGN}: I couldn't fully read this from {p.name}, please check: "
                            + " / ".join(needs_human), kind="needs_human")
            if not done_lines:
                replies += self._reply_raw(channel, from_addr, p.name, T.unclear_reply(), p)
        if done_lines:
            replies += self._reply_raw(channel, from_addr, p.name, T.ack(done_lines), p)
        return replies

    def _keep_unread(self, p: Person, blob: bytes, ctype: str, what: str, e: Exception) -> str:
        """A file Jimmy couldn't read (Claude error): store it so it isn't lost, and say where."""
        import hashlib
        key = f"unread/{self.today().isoformat()}/{hashlib.sha256(blob).hexdigest()[:20]}"
        try:
            self.photo_store.put(key, blob, ctype)
        except Exception as e2:  # noqa: BLE001
            key = f"(not stored: {e2.__class__.__name__})"
        self.db.log("media_read_failed", person=p.name, what=what, content_type=ctype, storage_key=key,
                    error=repr(e)[:300])
        return f"an {what} from {p.name} that Jimmy couldn't read (kept as {key})"

    def _reply_raw(self, channel: str, to: str, name: str, body: str, p: Person | None = None) -> list[str]:
        """Direct answer to someone who just wrote in. Sent right away, even
        after hours, because they are mid-conversation. A tap on the to-do
        page gets its answer on the page, not by text."""
        if channel == "web":
            return [body]
        try:
            self.out.send(person=name, channel=channel, to=to, body=body, kind="reply", count_toward_cap=False)
        except Exception as e:  # noqa: BLE001
            self.db.log("reply_failed", error=repr(e))
        return [body]

    def _apply(self, snap: Snapshot, p: Person, r: Reading) -> list[str]:
        lines: list[str] = []
        today = self.today()
        for a in r.actions:
            if a.action == "contact_update":
                lines += self._apply_contact_update(snap, p, a)
                continue
            if a.step_id and a.step_id.startswith("job:"):
                lines += transport.apply_job(self, snap, p, int(a.step_id[4:]), a.action, a.location)
                continue
            found = snap.step(a.step_id) if a.step_id else None
            if not found:
                continue
            car, s = found
            actor = p.name
            self.db.close_asks(p.name, s.id)
            if a.action == "on_track":
                self._write_step(car, s, {"last_contact": self.now()}, actor, "confirmed on track")
                lines.append(f"{car.label}: on track for {fmt_date(s.due)}")
            elif a.action == "new_date" and a.new_date:
                old = s.due
                first_date = old is None
                ch = {"due": a.new_date, "last_contact": self.now()}
                if not first_date:
                    ch.update(date_changes=s.date_changes + 1, slip_reason=a.reason or "Other")
                if s.status == NOT_SCHEDULED:
                    ch["status"] = SCHEDULED  # e.g. Parts: ordered, ETA given
                if not s.original_due:
                    ch["original_due"] = old or a.new_date
                self._write_step(car, s, ch, actor, "vendor gave new date")
                self.db.log("date_change", car_id=car.id, step_id=s.id, person=p.name, vendor=s.vendor,
                            old=old, new=a.new_date, reason=a.reason, changed_by=p.name)
                self.k.add_date_change({"date_time": self.now(), "car": car.id, "step": s.type, "vendor": s.vendor,
                                        "old_date": old, "new_date": a.new_date, "reason": a.reason or "Other",
                                        "changed_by": p.name})
                lines.append(f"{car.label}: new date {fmt_date(a.new_date)}")
                if old and a.new_date > old and s.vendor:
                    self._send(self._owner_of(snap, s),
                               T.manager_new_date(car, s, old, a.new_date, a.reason or "", s.vendor),
                               kind="new_date", cars=[car], steps=[s])
                if s.vendor and not first_date:
                    self.date_watch(snap, s.vendor)
            elif a.action == "done":
                if A.needs_estimate(self, s) and s.estimate_status not in ("", EST_APPROVED):
                    # work done without an approved estimate: goes to Ben, never the manager
                    self.db.log("work_without_approval", car_id=car.id, step_id=s.id, vendor=s.vendor,
                                estimate_status=s.estimate_status)
                    self._send(snap.person(self.cfg.escalation_owner),
                               f"{T.SIGN}: {s.vendor} says {car.label} ({s.type}) is done, but no estimate was "
                               f"approved ({s.estimate_status or 'none'}).", kind="work_without_approval",
                               cars=[car], steps=[s])
                if self.needs_photos(s) and s.after_photos == 0:
                    self._write_step(car, s, {"done_reported": today, "waiting_on": "Vendor",
                                              "last_contact": self.now()}, actor, "done reported, awaiting photos")
                    self.db.log("step_event", car_id=car.id, step_id=s.id, event="done_reported", by=p.name)
                    lines.append(f"{car.label}: please text COMPLETED photos of the work; the job closes "
                                 f"once we have them")
                else:
                    lines += self._mark_done(car, s, actor, today)
            elif a.action == "problem":
                self._write_step(car, s, {"status": PROBLEM, "last_contact": self.now(), "job_status": "Problem",
                                          "job_status_at": self.now(), "job_status_note": (a.note or "")[:200],
                                          "job_status_by": p.name}, actor, "problem reported")
                self.db.log("step_event", car_id=car.id, step_id=s.id, event="problem", by=p.name, note=a.note)
                self._send(self._owner_of(snap, s), f"{T.SIGN}: {p.name} reports a problem on {car.label} "
                                                    f"({s.type}): {a.note[:300]}", kind="problem",
                           cars=[car], steps=[s])
                lines.append(f"{car.label}: problem noted, the manager will call you")
            elif a.action in ("in_progress", "waiting_parts") or (
                    a.action == "waiting_on_glenside" and p.kind == "vendor" and s.vendor == p.name):
                from . import jobstatus as JS
                label = {"in_progress": JS.WORKING, "waiting_parts": JS.PARTS}.get(a.action, JS.GLENSIDE)
                eta = a.new_date if a.action == "waiting_parts" else None
                lines.append(JS.set_status(self, snap, p, car, s, label, a.note or "", eta, via="text"))
            elif a.action == "waiting_on_glenside":
                self._write_step(car, s, {"waiting_on": "Glenside", "last_contact": self.now()}, actor,
                                 "vendor waiting on Glenside")
                self._send(self._owner_of(snap, s), f"{T.SIGN}: {p.name} is waiting on us for {car.label} "
                                                    f"({s.type}). {a.note[:200]}", kind="waiting_on_glenside",
                           cars=[car], steps=[s])
                lines.append(f"{car.label}: noted you're waiting on us; I've told the manager")
            elif a.action in ("picked_up", "dropped_off", "location"):
                lines += self._apply_location(car, s, p, a)
                if a.action == "dropped_off" and p.kind == "vendor" and s.vendor == p.name and s.is_open:
                    from . import jobstatus as JS
                    if JS.current(self, car, s).label in (JS.SCHED, JS.NOT_SET, JS.CAR_HERE):
                        JS.set_status(self, snap, p, car, s, JS.CAR_HERE, via="text", move=False)
            elif a.action == "estimate":
                lines.append(A.receive(self, snap, p, car, s, a.amount, a.note))
            elif a.action == "invoice_info" and a.amount:
                self._write_step(car, s, {"invoice_amount": a.amount, "bill_status": BILL_RECEIVED}, actor,
                                 "invoice amount in reply")
                lines.append(f"{car.label}: invoice ${a.amount:,.2f} noted")
        return lines

    def _apply_location(self, car: Car, s: Step, p: Person, a) -> list[str]:
        now = self.now()
        if a.action == "picked_up":
            ch = {"location_type": LOC_TRANSIT, "current_location": f"In transit from {s.vendor or 'vendor'}",
                  "location_since": now, "location_source": f"reply from {p.name}"}
            msg = f"{car.label}: picked up, in transit"
        elif a.action == "dropped_off":
            where = a.location or s.vendor or "Lot"
            is_lot = where.lower() in ("lot", "glenside", "our lot", "salem")
            ch = {"location_type": LOC_LOT if is_lot else LOC_VENDOR, "current_location": where,
                  "location_since": now, "location_source": f"reply from {p.name}"}
            if not is_lot and s.status == SCHEDULED:
                self._write_step(car, s, {"status": AT_VENDOR, "drop_off": self.today()}, p.name, "dropped off")
            msg = f"{car.label}: now at {where}"
        else:
            ch = {"current_location": a.location or "Unknown", "location_since": now,
                  "location_source": f"reply from {p.name}"}
            msg = f"{car.label}: location noted ({a.location})"
        self.db.log("location_change", car_id=car.id, old=car.current_location, new=ch["current_location"],
                    source=ch["location_source"])
        self._write_car(car, ch, p.name, "location reported")
        return [msg]

    def _apply_contact_update(self, snap: Snapshot, p: Person, a) -> list[str]:
        if p.kind != "team" or not a.contact_for:
            return []
        target = snap.person(a.contact_for)
        if not target:
            return []
        ch: dict[str, Any] = {"contact_status": "Updated"}
        if a.phone and norm_phone(a.phone):
            ch["mobile"] = norm_phone(a.phone)
        if a.email:
            ch["email"] = a.email
        self.db.log("contact_update", person=target.name, by=p.name, old_mobile=target.mobile,
                    old_email=target.email, **{k: v for k, v in ch.items() if k != "contact_status"})
        self.k.update_person(target, ch)
        self.db.set_contact(target.name, status="Active", first_unanswered_ts=None, other_channel_ts=None)
        self.db.close_asks(p.name, None)
        return [f"{target.name}: contact updated"]

    def _bills_intake(self, snap: Snapshot, p: Person | None, channel: str, from_addr: str, body: str,
                      media: list[tuple[bytes, str]], vendor_reply: bool = False) -> list[str]:
        """Forwarded invoices, estimates and statements: read, split into cars, file, never twice."""
        from . import bills, papers
        out: list[str] = []
        subject = ((getattr(self, "_email", None) or {}).get("subject") or "").strip() if channel == "email" else ""
        if subject and subject not in body:
            body = f"{subject}\n{body}"  # the stock number is often the subject
        for blob, ctype in media:
            res = bills.ingest(self, snap, source=channel, blob=blob, ctype=ctype, sender=p, from_addr=from_addr,
                               message=body)
            if not hasattr(self, "_bill_results"):
                self._bill_results = []
            papers.take(self, snap, p, res)  # a title, a report, a payment: do what it says (Marc, Dec 29)
            self._bill_results.append(res)
            if vendor_reply and res["status"] == "filed" and res["filed"] == 1:
                ln = next(iter(bills.lines(self, doc_id=res["doc_id"], status="filed")), None)
                found = snap.step(ln["step_id"]) if ln and ln["step_id"] else None
                if found:
                    car, s = found
                    line = f"{car.label}: invoice ${ln['amount'] or 0:,.2f} received"
                    if self.needs_photos(s) and s.after_photos == 0:
                        self.db.log("invoice_held_for_photos", car_id=car.id, step_id=s.id)
                        line += ". It goes for approval once we have after photos of the work"
                    out.append(line)
                    continue
            out.append(res["reply"][:1].upper() + res["reply"][1:])
        if len(out) == len(media) > 1 and any(r.get("doc_type") != "logo" for r in self._bill_results):
            for i, r in enumerate(self._bill_results[-len(media):]):  # the signature's logos next to a real paper
                if r["status"] == "not_a_bill" and r.get("doc_type") == "logo":
                    r["status"], out[i] = "logo", ""
        return [x for x in out if x]

    def _handle_invoice(self, snap: Snapshot, p: Person, items: list[dict], blob: bytes, ctype: str) -> str:
        waiting = [i for i in items if i["bill_status"] in (BILL_AWAITING, BILL_NONE)]
        inv = self.brain.read_invoice(blob, ctype, waiting or items)
        self.db.log("invoice_read", person=p.name, amount=inv.amount, stock=inv.stock, vin6=inv.vin_last6,
                    confidence=inv.confidence)
        match = [i for i in (waiting or items)
                 if (inv.stock and str(i["stock"]) == str(inv.stock))
                 or (inv.vin_last6 and i["vin_last6"].upper() == inv.vin_last6.upper())]
        if not match and len(waiting) == 1 and inv.confidence != "low":
            match = waiting
        if len(match) != 1:
            return f"invoice from {p.name} (${inv.amount}) couldn't be matched to one car"
        car, s = snap.step(match[0]["step_id"])
        ext = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}.get(ctype, "bin")
        self.k.attach_invoice(s.id, f"invoice-{car.stock}-{s.type}.{ext}", blob, ctype)
        self.db.log("invoice_attached", car_id=car.id, step_id=s.id, amount=inv.amount, by=p.name)
        ch = {"bill_status": BILL_RECEIVED, "has_invoice_file": True}
        if inv.amount is not None:
            ch["invoice_amount"] = inv.amount
        self._write_step(car, s, ch, p.name, "invoice received")
        self.db.close_asks(p.name, s.id)
        # bill approval routing comes in the Jan 11 phase; Jimmy never approves.
        if self.needs_photos(s) and s.after_photos == 0:
            self.db.log("invoice_held_for_photos", car_id=car.id, step_id=s.id)
            return (f"ok: {car.label}: invoice ${inv.amount or 0:,.2f} received. It goes for approval "
                    f"once we have after photos of the work")
        return f"ok: {car.label}: invoice ${inv.amount or 0:,.2f} received"

    def _handle_photos(self, snap: Snapshot, p: Person, body: str, pics: list[tuple[bytes, str]]) -> str:
        """Vehicle photos from a vendor: work out which car/step and whether
        they are before or after photos, store them, update Kintone."""
        t = (body or "").lower()
        mine = [(c, s) for c in snap.cars for s in c.steps if s.vendor == p.name and c.status != SOLD]
        named = [(c, s) for c, s in mine if c.stock and re.search(rf"\b{re.escape(c.stock)}\b", t)]
        if named:
            open_ = [(c, s) for c, s in named if s.is_open]
            cands = open_ or sorted(named, key=lambda x: x[1].completed or date.min)[-1:]
        else:
            cands = [(c, s) for c, s in mine
                     if (s.status == AT_VENDOR and s.before_photos == 0)
                     or (s.status == DONE and self.needs_photos(s) and s.after_photos == 0)]
        if len(cands) != 1:
            self.db.log("photos_unmatched", person=p.name, count=len(pics), candidates=len(cands))
            return f"{len(pics)} photo(s) from {p.name} couldn't be matched to one car"
        car, s = cands[0]
        if "before" in t:
            phase = "before"
        elif any(w in t for w in ("after", "done", "finished", "complete")):
            phase = "after"
        elif s.status == DONE or s.done_reported:
            phase = "after"
        elif s.before_photos == 0 or s.estimate_status in (A.EST_AWAITING, A.EST_PHOTOS, A.EST_PENDING, A.EST_SECOND):
            phase = "before"
        else:
            phase = "after"
        n0 = len([x for x in self.db.photos(step_id=s.id) if x["phase"] == phase])
        for i, (blob, ctype) in enumerate(pics):
            key = P.key_for(car.stock, s.type, s.id, phase, n0 + i + 1, ctype)
            self.photo_store.put(key, blob, ctype)
            self.db.add_photo(ts=self.now(), car_id=car.id, step_id=s.id, phase=phase, storage_key=key,
                              content_type=ctype, size=len(blob), from_person=p.name)
        self.db.log("photos_received", car_id=car.id, step_id=s.id, person=p.name, phase=phase, count=len(pics))
        field_ = "before_photos" if phase == "before" else "after_photos"
        self._write_step(car, s, {field_: getattr(s, field_) + len(pics),
                                  "photos_link": P.page_link(self.cfg, car.id)}, p.name, f"{phase} photos")
        msg = f"ok: {car.label}: {len(pics)} {phase} photo(s) saved"
        if phase == "after" and s.status != DONE:
            when = s.done_reported or self.today()
            self._mark_done(car, s, p.name, when)
            msg += f"; {s.type} closed out"
        if phase == "before":  # estimates held for before photos go to the approver now
            msg += "".join(f"; {x.split(': ', 1)[-1]}" for x in A.photos_in(self, snap, car, s))
        A.ready_to_pay(self, car, s)
        if phase == "after" and s.bill_status == BILL_RECEIVED:
            self.db.log("invoice_released_photos_in", car_id=car.id, step_id=s.id)
        return msg

    def _mark_done(self, car: Car, s: Step, actor: str, when: date) -> list[str]:
        ch: dict[str, Any] = {"status": DONE, "completed": when, "waiting_on": "", "last_contact": self.now()}
        if (self.cfg.chase_invoices and s.invoice_expected and not s.has_invoice_file
                and s.bill_status in (BILL_NONE, "", None)):
            ch["bill_status"] = BILL_AWAITING
        self._write_step(car, s, ch, actor, "step done")
        self.db.log("step_event", car_id=car.id, step_id=s.id, event="done", by=actor)
        self.db.log("ready_for_pickup", car_id=car.id, step_id=s.id, at=s.vendor, next=car.next_destination)
        return [f"{car.label}: {s.type} marked done"]

    def _handle_estimate_doc(self, snap: Snapshot, p: Person, items: list[dict], blob: bytes, ctype: str,
                             body: str) -> str:
        """An estimate photo or PDF: read it, store the original, start approval."""
        rd = self.brain.read_invoice(blob, ctype, items)
        t = (body or "").lower()
        match = [i for i in items if (rd.stock and str(i["stock"]) == str(rd.stock))
                 or (rd.vin_last6 and i["vin_last6"].upper() == rd.vin_last6.upper())
                 or re.search(rf"\b{re.escape(str(i['stock']))}\b", t)]
        if not match:
            waiting = [i for i in items if i.get("estimate_status") in (A.EST_AWAITING, A.EST_PHOTOS, A.EST_SECOND, "")
                       and i["status"] in (AT_VENDOR, SCHEDULED)]
            match = waiting if len(waiting) == 1 else []
        if len(match) != 1:
            return f"estimate from {p.name} (${rd.amount}) couldn't be matched to one car"
        car, s = snap.step(match[0]["step_id"])
        n = len(self.db.estimates(step_id=s.id)) + 1
        ext = {"application/pdf": "pdf", "image/png": "png"}.get(ctype, "jpg")
        key = f"estimates/{car.stock}/{s.type}-{s.id}/{n:02d}-{re.sub(r'[^A-Za-z0-9]', '_', p.name)}.{ext}"
        self.photo_store.put(key, blob, ctype)
        import hashlib
        self.db.log("estimate_file", car_id=car.id, step_id=s.id, key=key, sha256=hashlib.sha256(blob).hexdigest())
        return "ok: " + A.receive(self, snap, p, car, s, rd.amount, rd.description, key)

    # ---- date-change watch --------------------------------------------------------------
    def date_watch(self, snap: Snapshot, vendor: str) -> None:
        since = self.now() - timedelta(days=30)
        changes = [e for e in self.db.events("date_change", since=since) if (e["data"] or {}).get("vendor") == vendor]
        reasons = []
        per_car: dict[str, int] = defaultdict(int)
        for e in self.db.events("date_change"):
            if (e["data"] or {}).get("vendor") == vendor:
                per_car[e["car_id"]] += 1
        multi = [c for c, n in per_car.items() if n >= self.cfg.flag_changes_per_car]
        if multi:
            reasons.append(f"{len(multi)} car(s) with {self.cfg.flag_changes_per_car}+ date changes")
        if len(changes) >= self.cfg.flag_changes_per_30d:
            reasons.append(f"{len(changes)} date changes in 30 days")
        slips = []
        for e in changes:
            d = e["data"] or {}
            if d.get("old") and d.get("new"):
                slips.append((date.fromisoformat(d["new"][:10]) - date.fromisoformat(d["old"][:10])).days)
        if slips and sum(slips) / len(slips) > self.cfg.flag_avg_slip_days and len(slips) >= 2:
            reasons.append(f"average slip {sum(slips) / len(slips):.1f} days")
        if not reasons:
            return
        k = f"datewatch:{vendor}:{self.today().isocalendar()[1]}:{len(reasons)}"
        if self.db.already_sent(k):
            return
        self.db.mark_sent(k)
        self.db.log("vendor_flagged", person=vendor, reasons=reasons)
        vp = snap.person(vendor)
        if vp:
            self.k.update_person(vp, {"flag": "Flagged"})
        for name in self.cfg.date_watch_recipients:
            self._send(snap.person(name), T.date_watch_flag(vendor, reasons), kind="date_watch")
