"""Keeps Glenside's own team from getting a text for every little thing
(Marc, Dec 10: "how can we make this so that our team doesn't get 100 texts a
day each?").

Vendors are not affected. For team members:

* Digest: everything routine (morning lists, lates, new dates, moves, no-reply
  notices) is held and sent as ONE text at the person's digest times
  (default 8 AM and one hour before texting ends; drivers 8, 11 and 2).
* Approval rounds: estimates are listed together at round times (default
  10 AM, 1 PM and one hour before texting ends). One reply covers them all,
  e.g. "12Y 13N". The approval clock starts when the round goes out.
* Urgent: only real exceptions go out at once (vendor started work without
  approval, a car missing at the auction, a vendor problem, a car slipping on
  sale-cutoff day, Jimmy health alerts).
* Answers to someone who just texted Jimmy go straight back.
* Approval reminders: an estimate that has sat 2 working hours with the
  approver gets one reminder text (all of that person's overdue estimates in
  one text), unless they're in Quiet mode, just had an approval round in the
  last hour, or are at their daily limit. Escalation at 4 hours still runs.
* At most one urgent text a person an hour; more in the same hour wait for
  the list and the next digest (Marc, Dec 21: no bursts).
* Daily limit (default 5 texts a person). Over the limit, urgent texts wait for
  the next digest; only health alerts still go.

Morning text time (Marc, Dec 21: "Ben gets in at 7 am and would like his text
then. Can we have a default at 8AM but the option to change them on each
user?"): 8 AM for everyone unless a manager or owner picks another hour for a
team member on Settings > People (6 to 11 AM). It replaces the day's first
page-link text only; the rest of the day is unchanged. Team members only:
vendors' agreement says texts start at 8 AM. An early text (before texting
hours) is the page-link text alone; nothing else goes out early.

Each person can change this on the Team tab: Digest Times ("8, 3pm"),
Approval Times ("10, 2pm"), Text Mode (Normal, Quiet = morning digest only,
Email = digests by email) and Daily Text Limit.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from . import approvals as A
from . import approvalwait as W
from . import templates as T
from .models import Person, Snapshot
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy

APPROVAL_KINDS = {"approval", "approval_nudge"}
URGENT_KINDS = {"off_track", "friday_slip_owner", "work_without_approval", "auction_missing", "auction_list", "problem", "needs_human", "alert",
               "team_ask_overdue", "major_mechanical",
               "car_reports"}  # new cars that need a Carfax or CR, one text for all of them (carreports.py)
CUTOFF_DAY_URGENT = {"friday_slip", "friday_slip_owner"}
VENDOR_OFF_TRACK = {"late", "nudge", "call", "coi_reminder"}  # coi_reminder: insurance proof (agreement.py)


def parse_hours(text: str) -> list[int | str]:
    """'8, 1pm, 3:30 pm, end' -> [8, 13, 15, 'end']. Bad parts are skipped."""
    out: list[int | str] = []
    for part in re.split(r"[,;/]", text or ""):
        p = part.strip().lower()
        if not p:
            continue
        if p in ("end", "eod", "end of day"):
            out.append("end")
            continue
        m = re.fullmatch(r"(\d{1,2})(?::\d\d)?\s*(am|pm|a|p)?", p)
        if not m:
            continue
        h = int(m.group(1))
        if m.group(2) and m.group(2).startswith("p") and h < 12:
            h += 12
        elif not m.group(2) and 1 <= h <= 6:  # "3" in a work-hours list means 3 PM
            h += 12
        if 0 <= h <= 23:
            out.append(h)
    return out


def _resolve(j: "Jimmy", hours: list[int | str], weekday: int) -> list[int]:
    end = j.cfg.hours_end(weekday)
    out = set()
    for h in hours:
        h = end - 1 if h == "end" else h
        if isinstance(h, int) and j.cfg.hours_start <= h < end:
            out.add(h)
    return sorted(out)


MORNING_CHOICES = (6, 7, 8, 9, 10, 11)  # the hourly run goes at about :05, so whole hours
DAILY_KINDS = {"morning_list"}  # made once a day in the first run in hours; never "new" after the morning text


def _morning_key(name: str) -> str:
    return "morning_time:" + name.strip().lower()


def morning_hour(j: "Jimmy", p: Person) -> int:
    """The hour picked on People for this team member's morning text, 0 = the default."""
    if p.kind != "team":
        return 0
    try:
        h = int(j.db.get(_morning_key(p.name)) or 0)
    except ValueError:
        return 0
    return h if h in MORNING_CHOICES else 0


def default_morning(j: "Jimmy") -> int:
    return j.cfg.hours_start


def fmt_hour(h: int) -> str:
    return "12 PM" if h == 12 else (f"{h} AM" if h < 12 else f"{h - 12} PM")


def set_morning(j: "Jimmy", p: Person, editor: Person, raw: str) -> str:
    """Save (or clear, raw '') a team member's morning text hour. Logged with who changed it."""
    if p.kind != "team":
        return "Only Glenside team members have a morning text time."
    try:
        h = int(raw or 0)
    except ValueError:
        h = -1
    if h and h not in MORNING_CHOICES:
        return "Pick a time between 6 and 11 AM."
    before = morning_hour(j, p)
    if h == default_morning(j):
        h = 0
    if h == before:
        return f"Nothing changed for {p.name}."
    j.db.put(_morning_key(p.name), str(h or ""))
    j.db.log("morning_time_edit", person=p.name, actor=editor.name,
             before=fmt_hour(before) if before else "default", after=fmt_hour(h) if h else "default")
    first = p.name.split()[0]
    return (f"{first}'s morning text now goes at {fmt_hour(h)}, from the next work day." if h
            else f"{first} is back on the default morning text time ({fmt_hour(default_morning(j))}).")


def digest_hours(j: "Jimmy", p: Person, weekday: int) -> list[int]:
    m = morning_hour(j, p)
    if p.text_mode.lower() == "quiet":
        hours = _resolve(j, [j.cfg.hours_start], weekday)
    else:
        from .roles import tagged
        default = j.cfg.driver_digest_hours if tagged(p, "Driver") else j.cfg.team_digest_hours
        hours = _resolve(j, parse_hours(p.digest_times or default), weekday)
    if not m or not hours:  # no texting that day, or no time picked
        return hours
    if p.text_mode.lower() == "quiet":
        return [m]
    return sorted({m} | {h for h in hours[1:] if h > m})  # the picked hour replaces the day's first text


def early_now(j: "Jimmy") -> bool:
    """Before texting hours on a work day, inside the earliest morning time anyone can pick."""
    lt = local(j.cfg, j.now())
    return lt.weekday() in j.cfg.work_days and MORNING_CHOICES[0] <= lt.hour < j.cfg.hours_start


def approval_hours(j: "Jimmy", p: Person, weekday: int) -> list[int]:
    return _resolve(j, parse_hours(p.approval_times or j.cfg.approval_hours), weekday)


def _texts_key(j: "Jimmy", name: str) -> str:
    return f"texts_today:{name}:{j.today().isoformat()}"


def count_today(j: "Jimmy", name: str) -> int:
    return int(j.db.get(_texts_key(j, name)) or 0)


def _bump(j: "Jimmy", name: str) -> None:
    j.db.put(_texts_key(j, name), str(count_today(j, name) + 1))


def _hour_key(j: "Jimmy", name: str) -> str:
    return f"urgent_hour:{name}:{j.today().isoformat()}:{local(j.cfg, j.now()).hour}"


def _sent_this_hour(j: "Jimmy", name: str) -> bool:
    """At most ONE urgent text a person an hour (Marc, Dec 21: go-live sent a burst of per-car texts).
    The rest wait on their list and in their next page-link text."""
    return bool(j.db.get(_hour_key(j, name)))


def _mark_hour(j: "Jimmy", name: str) -> None:
    j.db.put(_hour_key(j, name), "1")


def limit(j: "Jimmy", p: Person) -> int:
    return p.daily_text_limit or j.cfg.team_daily_limit


def is_urgent(j: "Jimmy", kind: str) -> bool:
    return kind in URGENT_KINDS or (kind in CUTOFF_DAY_URGENT and j.today() == j.cutoff_for(j.friday_for(j.today())))


def gate(j: "Jimmy", p: Person, body: str, *, kind: str, car_ids: list, step_ids: list, ask: bool) -> str:
    """'send' to send now, or 'held' when it waits for the person's page and digest."""
    if not j.cfg.team_batching:
        return "send"
    if p.kind == "vendor":
        if not j.cfg.vendor_pages:
            return "send"
        if any(k in VENDOR_OFF_TRACK for k in kind.split("+")) or j._in_reply_to == p.name:
            return "send"  # off track: a one-off text (the whole combined message)
    elif p.kind != "team":
        return "send"
    elif j._in_reply_to == p.name and kind not in APPROVAL_KINDS:
        return "send"  # part of a conversation they started
    elif kind not in APPROVAL_KINDS and is_urgent(j, kind) and (
            kind == "alert" or (count_today(j, p.name) < limit(j, p) and not _sent_this_hour(j, p.name))):
        _bump(j, p.name)
        _mark_hour(j, p.name)
        return "send"
    j.db.add_message(direction="held", channel="sms", person=p.name, body=body, status="held_ask" if ask else "held",
                     provider_id=kind, car_ids=car_ids, step_ids=step_ids)
    j.db.log("message_held", person=p.name, kind=kind, body=body)
    return "held"


def with_link(j: "Jimmy", p: Person, body: str, cars: Any = ()) -> str:
    """One-off texts about something off track also carry the person's page link. A text about one car
    links straight to that car on their page (one click), which goes back to their list when done."""
    from . import todo
    if not j.cfg.team_batching or j._in_reply_to == p.name or "/t/" in body:
        return body
    if p.kind == "vendor" and not j.cfg.vendor_pages:
        return body
    label, link = todo.link_for(j, p, cars)
    stop = " Reply STOP to opt out."
    if body.endswith(stop):
        return body[: -len(stop)] + f"\n{label}: {link}" + "\n" + stop.strip()
    return body + f"\n{label}: {link}"


def _strip(body: str) -> str:
    for pre in (f"{T.SIGN}: ", f"{T.SIGN} "):
        if body.startswith(pre):
            return body[len(pre):]
    return body


def _due_slot(j: "Jimmy", name: str, what: str, hours: list[int]) -> int | None:
    h = local(j.cfg, j.now()).hour
    due = [x for x in hours if x <= h]
    if not due:
        return None
    key = f"slot:{what}:{name}:{j.today().isoformat()}:{due[-1]}"
    if j.db.already_sent(key):
        return None
    for x in due:
        j.db.mark_sent(f"slot:{what}:{name}:{j.today().isoformat()}:{x}")
    return due[-1]


def vendor_digest_hours(j: "Jimmy", p: Person, weekday: int) -> list[int]:
    return _resolve(j, parse_hours(p.digest_times or j.cfg.vendor_digest_hours), weekday)


def digest_body(p: Person, n: int, urgent: int, link: str, new: int = 0) -> str:
    """The page-link text: the day's first one (new=0) or a later one with new items."""
    what = "Glenside Auto Sales list" if p.kind == "vendor" else "list"
    lines = [f"{T.SIGN}: {n} item{'s' if n != 1 else ''} on your {what} today"
             + (f", {urgent} need{'s' if urgent == 1 else ''} attention" if urgent else "") + "."]
    if new:
        lines[0] = f"{T.SIGN}: {new} new item{'s' if new != 1 else ''} on your {what} ({n} open)."
    lines.append(link)
    if p.kind == "vendor":
        lines.append("You can also reply by text. Reply STOP to opt out.")
    return "\n".join(lines)


def flush(j: "Jimmy", snap: Snapshot, early: bool = False) -> None:
    """Send the page-link texts that are due. Called each run in hours.

    First slot of the day: a text if the person has anything on their list.
    Later slots: only if something new came in since the last one.
    early=True (a run before texting hours): only team members whose picked morning time is now."""
    if not j.cfg.team_batching:
        return
    from . import todo
    wd = j.today().weekday()
    held: dict[str, list[dict]] = {}
    for m in j.db.held():
        held.setdefault(m["person"], []).append(m)
    from . import cover, teamvideo
    for p in snap.team + snap.vendors:
        if p.kind == "vendor" and not j.cfg.vendor_pages:
            continue
        if early and (p.kind != "team" or not 0 < morning_hour(j, p) < j.cfg.hours_start):
            continue
        if p.kind == "team" and cover.stand_in(j, p.name) != p.name:
            continue  # out today: their items are on the cover's list and in the cover's texts
        items = held.get(p.name, [])
        if p.kind == "team":
            appr = [m for m in items if m["provider_id"] in APPROVAL_KINDS]
            rest = [m for m in items if m["provider_id"] not in APPROVAL_KINDS]
            hours = digest_hours(j, p, wd)
            if not early and A.pending_for(j, p.name) and _due_slot(j, p.name, "approval", approval_hours(j, p, wd)) is not None:
                if _approval_round(j, snap, p, appr):
                    _due_slot(j, p.name, "digest", hours)  # the round text carries the page link too
                    j.db.mark_digested([m["id"] for m in rest])
                    continue
        else:
            rest = items
            hours = vendor_digest_hours(j, p, wd)
        slot = _due_slot(j, p.name, "digest", hours)
        if slot is None:
            continue
        first = slot == hours[0]
        new = [m for m in rest if not m.get("_seen") and (first or m["provider_id"] not in DAILY_KINDS)]
        if not new and not first:
            continue
        n, urgent = todo.summary(j, snap, p)
        if n == 0:
            if p.kind == "vendor":
                j.db.release([m["id"] for m in rest])
            continue
        body = digest_body(p, n, urgent, todo.page_link(j.cfg, p.name, j.db), len(new) if new and not first else 0)
        if _text(j, p, teamvideo.add(j, p, body), "digest", sorted({c for m in rest for c in (m["car_ids"] or [])}), []):
            teamvideo.mark(j, p, "digest")
        if any(m["status"] == "held_ask" for m in rest):
            st = j.db.contact(p.name)
            if not st.get("first_unanswered_ts"):
                j.db.set_contact(p.name, first_unanswered_ts=j.now(), other_channel_ts=None)
        if p.kind == "vendor":
            j.db.release([m["id"] for m in rest])  # vendor tasks come from the cars themselves
        else:
            j.db.mark_digested([m["id"] for m in rest])  # stay on the page until they tap Got it
    teamvideo.rest(j, snap, early)


def send_video(j: "Jimmy", p: Person, body: str) -> None:
    """The one-time team video on its own, for someone with no page-link text this morning (teamvideo.py)."""
    from . import teamvideo
    if _text(j, p, body, "training_video", [], [], subject="New Jimmy video to watch today"):
        teamvideo.mark(j, p, "training_video")


def _approval_round(j: "Jimmy", snap: Snapshot, p: Person, held: list[dict]) -> bool:
    from . import todo
    groups = A._groups(A.pending_for(j, p.name))
    lines, now = [], j.now()
    for root, g in groups.items():
        found = snap.step(g[0]["step_id"])
        if not found:
            continue
        car, s = found
        amt = " / ".join(f"{chr(65 + i) + ' ' if len(g) > 1 else ''}{e['vendor']} ${float(e['amount']):,.0f}"
                         for i, e in enumerate(g))
        start = W.clock_start(g[0])
        hrs = W.working_hours(j.cfg, start, now) if start else 0.0
        late = f" (waiting {W.fmt_hours(hrs)})" if hrs >= j.cfg.manager_nudge_hours else ""
        lines.append(f"{root}) stock {car.stock} {s.type}: {amt}{late}")
        for e in g:
            # asked_ts = last listed; shown_ts (the approval clock) is set once, the first time they get it
            j.db.update_estimate(e["id"], asked_ts=now, **({} if e.get("shown_ts") else {"shown_ts": now}),
                                 **({"nudged_ts": now} if late else {}))
    j.db.release([m["id"] for m in held])
    if not lines:
        return False
    ex = " ".join(f"{r}Y" for r in list(groups)[:2])
    one = [snap.step(g[0]["step_id"])[0] for g in groups.values() if snap.step(g[0]["step_id"])]
    url = todo.car_link(j.cfg, p.name, one[0], j.db) if len(lines) == 1 and one else todo.page_link(j.cfg, p.name, j.db)
    body = (f"{T.SIGN}: {len(lines)} estimate{'s' if len(lines) != 1 else ''} to approve, with photos, on your list: "
            f"{url}\n" + "\n".join(lines)
            + f"\nOr reply by text, e.g. {ex} (Y approve, N decline, Q 2nd quote, A/B pick a quote).")
    from . import teamvideo
    if _text(j, p, teamvideo.add(j, p, body), "approval_round", [], [g[0]["step_id"] for g in groups.values()]):
        teamvideo.mark(j, p, "approval_round")
    j.db.put(f"approval_round_ts:{p.name}", now.isoformat())
    return True


def round_soon(j: "Jimmy", p: Person, minutes: int = 30) -> bool:
    """True when the person's next approval round is due now or within
    `minutes` (it will list the estimate with how long it has waited)."""
    lt = local(j.cfg, j.now())
    for h in approval_hours(j, p, lt.weekday()):
        if j.db.already_sent(f"slot:approval:{p.name}:{j.today().isoformat()}:{h}"):
            continue
        at = lt.replace(hour=h, minute=0, second=0, microsecond=0)
        if at - lt <= timedelta(minutes=minutes):
            return True
    return False


def approval_nudge(j: "Jimmy", snap: Snapshot, name: str, items: list) -> bool:
    """One reminder for everything that has waited past the nudge line on
    `name` (items: (estimate, car, step, working hours)). True when handled,
    False to try again at the next hourly run."""
    from . import cover, todo
    n = len(items)
    lines = [f"{e['id']}) stock {car.stock} {s.type} at {e['vendor']}, ${float(e['amount']):,.0f}, "
             f"waiting {W.fmt_hours(h)}" for e, car, s, h in items]
    ex = items[0][0]["id"]
    body = (f"{T.SIGN}: reminder, {n} estimate{'s' if n != 1 else ''} still waiting on your answer:\n"
            + "\n".join(lines) + f"\nReply e.g. {ex}Y (Y approve, N decline, CALL, Q 2nd quote).")
    cars = list({c.id: c for _, c, _, _ in items}.values())
    steps = [s for _, _, s, _ in items]
    p = snap.person(name)
    if not j.cfg.team_batching or p is None or p.kind != "team":
        return j._send(p, body, kind="approval_nudge", cars=cars, steps=steps)
    p = snap.person(cover.stand_in(j, name)) or p
    now = j.now()
    why = ""
    last = j.db.get(f"approval_round_ts:{p.name}")
    if p.text_mode.lower() == "quiet":
        why = "quiet mode"
    elif last and now - datetime.fromisoformat(last) < timedelta(hours=1):
        why = "approval round in the last hour"
    elif round_soon(j, p):
        why = "approval round within the hour"
    elif count_today(j, p.name) >= limit(j, p):
        why = "daily text limit"
    if why:
        j.db.log("approval_nudge_skipped", person=p.name, reason=why, estimates=[e["id"] for e, *_ in items])
        return why == "quiet mode"  # Quiet: no reminder at all; the others try again next hour
    one = todo.linkable_car(p, cars)
    url = todo.car_link(j.cfg, p.name, one, j.db) if one is not None else todo.page_link(j.cfg, p.name, j.db)
    _text(j, p, body + f"\nPhotos: {url}", "approval_nudge",
          [c.id for c in cars], [s.id for s in steps])
    return True


def _text(j: "Jimmy", p: Person, body: str, kind: str, car_ids: list, step_ids: list,
          subject: str = "Jimmy: your list") -> bool:
    """Text (or email) one team member or vendor. True when it went out."""
    texts_ok = p.mobile and p.opted_in and not j.db.contact(p.name).get("opted_out")
    channel, to = ("sms", p.mobile) if texts_ok and p.text_mode.lower() != "email" else ("email", p.email)
    if not to:
        channel, to = ("sms", p.mobile) if texts_ok else ("email", p.email)
    if not to:
        j.db.log("message_blocked", person=p.name, reason="no contact on file", body=body, kind=kind)
        return False
    if channel == "email" and p.kind == "vendor":
        body = T.for_email(body)  # vendors who use email (Marc, Dec 18)
    from .channels import RecipientRejected
    try:
        went = j.out.send(person=p.name, channel=channel, to=to, body=body, subject=subject,
                          car_ids=car_ids, step_ids=step_ids, kind=kind)
    except RecipientRejected as e:
        j.recipient_failed(p.name, channel, to, e)
        return False
    if channel == "sms":
        _bump(j, p.name)
    return bool(went)
