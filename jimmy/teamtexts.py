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
* Daily limit (default 5 texts a person). Over the limit, urgent texts wait for
  the next digest; only health alerts still go.

Each person can change this on the Team tab: Digest Times ("8, 3pm"),
Approval Times ("10, 2pm"), Text Mode (Normal, Quiet = morning digest only,
Email = digests by email) and Daily Text Limit.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from . import approvals as A
from . import templates as T
from .models import Person, Snapshot
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy

APPROVAL_KINDS = {"approval", "approval_nudge"}
URGENT_KINDS = {"off_track", "friday_slip_owner", "work_without_approval", "auction_missing", "auction_list", "problem", "needs_human", "alert",
               "team_ask_overdue", "major_mechanical"}
CUTOFF_DAY_URGENT = {"friday_slip", "friday_slip_owner"}
VENDOR_OFF_TRACK = {"late", "nudge", "call"}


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


def digest_hours(j: "Jimmy", p: Person, weekday: int) -> list[int]:
    if p.text_mode.lower() == "quiet":
        return _resolve(j, [j.cfg.hours_start], weekday)
    default = j.cfg.driver_digest_hours if p.role.lower() == "driver" else j.cfg.team_digest_hours
    return _resolve(j, parse_hours(p.digest_times or default), weekday)


def approval_hours(j: "Jimmy", p: Person, weekday: int) -> list[int]:
    return _resolve(j, parse_hours(p.approval_times or j.cfg.approval_hours), weekday)


def _texts_key(j: "Jimmy", name: str) -> str:
    return f"texts_today:{name}:{j.today().isoformat()}"


def count_today(j: "Jimmy", name: str) -> int:
    return int(j.db.get(_texts_key(j, name)) or 0)


def _bump(j: "Jimmy", name: str) -> None:
    j.db.put(_texts_key(j, name), str(count_today(j, name) + 1))


def limit(j: "Jimmy", p: Person) -> int:
    return p.daily_text_limit or j.cfg.team_daily_limit


def is_urgent(j: "Jimmy", kind: str) -> bool:
    return kind in URGENT_KINDS or (kind in CUTOFF_DAY_URGENT and j.today().weekday() == j.cfg.sale_cutoff_weekday)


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
            kind == "alert" or count_today(j, p.name) < limit(j, p)):
        _bump(j, p.name)
        return "send"
    j.db.add_message(direction="held", channel="sms", person=p.name, body=body, status="held_ask" if ask else "held",
                     provider_id=kind, car_ids=car_ids, step_ids=step_ids)
    j.db.log("message_held", person=p.name, kind=kind, body=body)
    return "held"


def with_link(j: "Jimmy", p: Person, body: str) -> str:
    """One-off texts about something off track also carry the person's page link."""
    from . import todo
    if not j.cfg.team_batching or j._in_reply_to == p.name or "/t/" in body:
        return body
    if p.kind == "vendor" and not j.cfg.vendor_pages:
        return body
    link = todo.page_link(j.cfg, p.name, j.db)
    stop = " Reply STOP to opt out."
    if body.endswith(stop):
        return body[: -len(stop)] + f"\nYour list: {link}" + "\n" + stop.strip()
    return body + f"\nYour list: {link}"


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


def flush(j: "Jimmy", snap: Snapshot) -> None:
    """Send the page-link texts that are due. Called each run in hours.

    First slot of the day: a text if the person has anything on their list.
    Later slots: only if something new came in since the last one."""
    if not j.cfg.team_batching:
        return
    from . import todo
    wd = j.today().weekday()
    held: dict[str, list[dict]] = {}
    for m in j.db.held():
        held.setdefault(m["person"], []).append(m)
    from . import cover
    for p in snap.team + snap.vendors:
        if p.kind == "vendor" and not j.cfg.vendor_pages:
            continue
        if p.kind == "team" and cover.stand_in(j, p.name) != p.name:
            continue  # out today: their items are on the cover's list and in the cover's texts
        items = held.get(p.name, [])
        if p.kind == "team":
            appr = [m for m in items if m["provider_id"] in APPROVAL_KINDS]
            rest = [m for m in items if m["provider_id"] not in APPROVAL_KINDS]
            hours = digest_hours(j, p, wd)
            if A.pending_for(j, p.name) and _due_slot(j, p.name, "approval", approval_hours(j, p, wd)) is not None:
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
        new = [m for m in rest if not m.get("_seen")]
        if not new and not first:
            continue
        n, urgent = todo.summary(j, snap, p)
        if n == 0:
            if p.kind == "vendor":
                j.db.release([m["id"] for m in rest])
            continue
        what = "Glenside Auto Sales list" if p.kind == "vendor" else "list"
        lines = [f"{T.SIGN}: {n} item{'s' if n != 1 else ''} on your {what} today"
                 + (f", {urgent} need{'s' if urgent == 1 else ''} attention" if urgent else "") + "."]
        if new and not first:
            lines[0] = f"{T.SIGN}: {len(new)} new item{'s' if len(new) != 1 else ''} on your {what}" \
                       f" ({n} open)."
        lines.append(todo.page_link(j.cfg, p.name, j.db))
        if p.kind == "vendor":
            lines.append("You can also reply by text. Reply STOP to opt out.")
        _text(j, p, "\n".join(lines), "digest", sorted({c for m in rest for c in (m["car_ids"] or [])}), [])
        if any(m["status"] == "held_ask" for m in rest):
            st = j.db.contact(p.name)
            if not st.get("first_unanswered_ts"):
                j.db.set_contact(p.name, first_unanswered_ts=j.now(), other_channel_ts=None)
        if p.kind == "vendor":
            j.db.release([m["id"] for m in rest])  # vendor tasks come from the cars themselves
        else:
            j.db.mark_digested([m["id"] for m in rest])  # stay on the page until they tap Got it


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
        lines.append(f"{root}) stock {car.stock} {s.type}: {amt}")
        for e in g:
            j.db.update_estimate(e["id"], asked_ts=now)
    j.db.release([m["id"] for m in held])
    if not lines:
        return False
    ex = " ".join(f"{r}Y" for r in list(groups)[:2])
    body = (f"{T.SIGN}: {len(lines)} estimate{'s' if len(lines) != 1 else ''} to approve, with photos, on your list: "
            f"{todo.page_link(j.cfg, p.name, j.db)}\n" + "\n".join(lines)
            + f"\nOr reply by text, e.g. {ex} (Y approve, N decline, Q 2nd quote, A/B pick a quote).")
    _text(j, p, body, "approval_round", [], [g[0]["step_id"] for g in groups.values()])
    return True


def _text(j: "Jimmy", p: Person, body: str, kind: str, car_ids: list, step_ids: list) -> None:
    texts_ok = p.mobile and p.opted_in and not j.db.contact(p.name).get("opted_out")
    channel, to = ("sms", p.mobile) if texts_ok and p.text_mode.lower() != "email" else ("email", p.email)
    if not to:
        channel, to = ("sms", p.mobile) if texts_ok else ("email", p.email)
    if not to:
        j.db.log("message_blocked", person=p.name, reason="no contact on file", body=body, kind=kind)
        return
    j.out.send(person=p.name, channel=channel, to=to, body=body, subject="Jimmy: your list",
               car_ids=car_ids, step_ids=step_ids, kind=kind)
    if channel == "sms":
        _bump(j, p.name)
