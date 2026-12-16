"""Covering for someone who is out, and handing a role to someone else
(Marc, Dec 11: "if a manager calls out or takes a vacation we need to be able
to temporarily or permanently assign his role and tasks to someone else or a
new person").

Two kinds, both set up by a manager or owner from their own list page
(/t/<code>/cover, also linked from the recon board):

* Out for a while (sick day, vacation): pick who is out, who covers, the first
  and last day out. While it runs, the cover's daily page shows the absent
  person's items under "Covering for <name>", the texts and approval rounds
  meant for them go to the cover (marked "For <name>"), and the cover can
  approve their estimates by page or text, with the absent person's approval
  limit. Nothing in Kintone is changed: the steps still name the absent person,
  so everything goes back to them by itself the morning after the last day.
* Permanent handoff (reassignment, someone leaving, a new hire): open steps
  they manage and estimates waiting on them move to the new person now, and
  anything that still names them later (a department, a step template, the
  dispatcher setting) keeps going to the new person. Done steps, decisions and
  every log line keep the original names.

Covers live in Jimmy's database, not the Jimmy Lists sheet: dates are checked,
it takes effect on the next tap, it records who set it up, and no one has to
edit the sheet from a phone. Every change is logged (cover_set, cover_ended,
handoff_step, handoff_estimate, message_rerouted, ...).

A new hire must be added to the Team tab first (name, mobile, role); they then
show up in the "Who covers" list.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from .models import SOLD, Person, Snapshot
from .util import AVATAR, FOOTER, fmt_date

if TYPE_CHECKING:
    from .engine import Jimmy

PREFIX = "cover_rec:"
# texts the cover doesn't need twice: their own page and link text already carry these
SKIP_WHEN_COVERED = {"digest", "morning_list"}


# ---- storage --------------------------------------------------------------------
def _all(j: "Jimmy") -> list[dict]:
    from .speed import active, memo
    raw = memo("cover_rows", lambda: j.db.get_prefix(PREFIX)) if active() else j.db.get_prefix(PREFIX)
    rows = [json.loads(v) for v in raw.values()]
    for r in rows:
        r["start"] = date.fromisoformat(r["start"])
        r["end"] = date.fromisoformat(r["end"]) if r.get("end") else None
    return sorted(rows, key=lambda r: r["id"])


def _save(j: "Jimmy", r: dict) -> None:
    out = dict(r, start=r["start"].isoformat(), end=r["end"].isoformat() if r.get("end") else None)
    j.db.put(f"{PREFIX}{r['id']:06d}", json.dumps(out, default=str))


def _live(r: dict, day: date) -> bool:
    return not r.get("cancelled") and r["start"] <= day and (r["end"] is None or day <= r["end"])


def active(j: "Jimmy", day: date | None = None) -> list[dict]:
    day = day or j.today()
    return [r for r in _all(j) if _live(r, day)]


def upcoming(j: "Jimmy", day: date | None = None) -> list[dict]:
    day = day or j.today()
    return [r for r in _all(j) if not r.get("cancelled") and r["start"] > day]


def _map(j: "Jimmy", day: date | None = None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in active(j, day):  # later records win
        out[r["absent"].lower()] = r
    return out


def stand_in(j: "Jimmy", name: str, day: date | None = None) -> str:
    """Who handles name's work today: name itself, or who covers them (following
    a chain, e.g. Ben out -> Sam, Sam also out -> Joey)."""
    m = _map(j, day)
    seen, cur = set(), name
    while cur and cur.lower() in m and cur.lower() not in seen:
        seen.add(cur.lower())
        cur = m[cur.lower()]["cover"]
    return cur


def covering(j: "Jimmy", name: str, day: date | None = None) -> list[str]:
    """Names of the people whose work name is handling today."""
    m = _map(j, day)
    return [r["absent"] for r in m.values()
            if r["absent"].lower() != name.lower() and stand_in(j, r["absent"], day).lower() == name.lower()]


def record_for(j: "Jimmy", absent: str, day: date | None = None) -> dict | None:
    return _map(j, day).get(absent.lower())


def until_text(r: dict) -> str:
    return "for good (permanent handoff)" if r["end"] is None else f"through {fmt_date(r['end'])}"


# ---- setting up and ending -------------------------------------------------------------
def can_set(j: "Jimmy", p: Person | None) -> bool:
    from . import assign
    return assign.can_manage(j, p)


def set_cover(j: "Jimmy", snap: Snapshot, by: Person, absent: str, cover: str, start: date | None,
              end: date | None, permanent: bool, note: str = "") -> str:
    if not can_set(j, by):
        return "Only managers and owners can set up a cover."
    a, c = snap.person(absent), snap.person(cover)
    if a is None or a.kind != "team" or c is None or c.kind != "team":
        return "Pick who is out and who covers from the team list."
    if a.name == c.name:
        return "Pick two different people."
    today = j.today()
    if permanent:
        start, end = today, None
    else:
        if start is None or end is None:
            return "Pick the first and last day out."
        if end < start:
            return "The last day out is before the first day."
        if end < today:
            return "Those dates are already over."
    if stand_in(j, c.name, start).lower() == a.name.lower():
        return f"{c.name} is out and covered by {a.name} then. Pick someone else."
    replaced = []
    for r in _all(j):  # one cover per person at a time: a new one replaces any overlap
        if r.get("cancelled") or r["absent"].lower() != a.name.lower():
            continue
        if r["end"] is not None and r["end"] < start:
            continue
        if not permanent and r["start"] > end:
            continue
        r.update(cancelled=True, ended_by=by.name, ended_ts=j.now().isoformat(), ended_why="replaced")
        _save(j, r)
        replaced.append(r["id"])
    rid = int(j.db.get("cover_seq") or 0) + 1
    j.db.put("cover_seq", str(rid))
    rec = {"id": rid, "absent": a.name, "cover": c.name, "start": start, "end": end, "permanent": permanent,
           "set_by": by.name, "set_ts": j.now().isoformat(), "note": note.strip()[:300]}
    _save(j, rec)
    j.db.log("cover_set", cover_id=rid, absent=a.name, cover=c.name, start=start, end=end, permanent=permanent,
             by=by.name, note=rec["note"], replaced=replaced)
    if permanent:
        moved = handoff(j, snap, by, a.name, c.name)
        _announce(j, snap, rec)
        return (f"{a.name}'s role is now {c.name}'s. Moved {moved['steps']} open step"
                f"{'s' if moved['steps'] != 1 else ''} and {moved['estimates']} estimate"
                f"{'s' if moved['estimates'] != 1 else ''} waiting for approval. History keeps {a.name}'s name."
                + ("" if not moved["settings"] else
                   f" {a.name} is still named in: {', '.join(moved['settings'])}. Jimmy sends those to "
                   f"{c.name}; update the Jimmy Lists sheet when you get a chance."))
    if start <= today:
        _announce(j, snap, rec)
    return f"{c.name} is covering for {a.name} {fmt_date(start)} through {fmt_date(end)}."


def end_cover(j: "Jimmy", by: Person, rid: int) -> str:
    if not can_set(j, by):
        return "Only managers and owners can change a cover."
    r = next((x for x in _all(j) if x["id"] == rid and not x.get("cancelled")), None)
    if r is None:
        return "That cover is already over."
    r.update(cancelled=True, ended_by=by.name, ended_ts=j.now().isoformat(), ended_why="ended early")
    _save(j, r)
    j.db.log("cover_ended", cover_id=rid, absent=r["absent"], cover=r["cover"], by=by.name, early=True,
             permanent=r["permanent"])
    if r["permanent"]:
        return (f"Stopped sending {r['absent']}'s items to {r['cover']}. Steps already moved stay with "
                f"{r['cover']}.")
    return f"{r['absent']} is back: their items are on their own list again."


def handoff(j: "Jimmy", snap: Snapshot, by: Person, frm: str, to: str) -> dict[str, Any]:
    """Permanent move: open steps and estimates waiting for approval. Done
    steps and past decisions keep the original name."""
    steps = ests = 0
    for car in snap.cars:
        if car.status == SOLD:
            continue
        for s in car.open_steps():
            if s.owner.lower() == frm.lower():
                j._write_step(car, s, {"owner": to}, by.name, f"handed from {frm} to {to}")
                j.db.log("handoff_step", car_id=car.id, step_id=s.id, frm=frm, to=to, by=by.name)
                steps += 1
    for e in j.db.estimates(status="pending", approver=frm):
        j.db.update_estimate(e["id"], approver=to)
        j.db.log("handoff_estimate", estimate_id=e["id"], step_id=e["step_id"], frm=frm, to=to, by=by.name)
        ests += 1
    settings = [f"{d} department" for d, m in j.cfg.departments.items() if m.lower() == frm.lower()]
    if j.cfg.dispatcher.lower() == frm.lower():
        settings.append("dispatcher")
    if j.cfg.escalation_owner.lower() == frm.lower():
        settings.append("escalation owner")
    j.db.log("handoff", frm=frm, to=to, by=by.name, steps=steps, estimates=ests, settings=settings)
    return {"steps": steps, "estimates": ests, "settings": settings}


def _announce(j: "Jimmy", snap: Snapshot, r: dict) -> None:
    key = f"cover_start:{r['id']}"
    if j.db.already_sent(key):
        return
    j.db.mark_sent(key)
    c = snap.person(r["cover"])
    if r["permanent"]:
        body = (f"Jimmy: {r['set_by']} handed {r['absent']}'s cars and approvals to you. "
                f"They're on your list now.")
    else:
        body = (f"Jimmy: {r['absent']} is out {until_text(r)}. {r['set_by']} set you to cover. Their approvals "
                f"and cars are on your list under \"Covering for {r['absent']}\".")
    j._send(c, body, kind="cover_notice")


def tick(j: "Jimmy", snap: Snapshot) -> None:
    """Each run: announce covers that start today and log the ones that ended."""
    today = j.today()
    for r in _all(j):
        if r.get("cancelled"):
            continue
        if _live(r, today):
            _announce(j, snap, r)
        elif r["end"] is not None and r["end"] < today and not j.db.already_sent(f"cover_end:{r['id']}"):
            j.db.mark_sent(f"cover_end:{r['id']}")
            j.db.log("cover_ended", cover_id=r["id"], absent=r["absent"], cover=r["cover"], early=False)
            j._send(snap.person(r["cover"]), f"Jimmy: {r['absent']} is back today. Their items are off your "
                                             f"list.", kind="cover_notice")


# ---- routing ---------------------------------------------------------------------------
def reroute(j: "Jimmy", p: Person, body: str, kind: str) -> tuple[Person | None, str]:
    """A text meant for someone who is out goes to whoever covers them."""
    if p.kind != "team" or kind == "cover_notice":
        return p, body
    who = stand_in(j, p.name)
    if who.lower() == p.name.lower():
        return p, body
    if kind in SKIP_WHEN_COVERED:
        j.db.log("message_skipped_covered", person=p.name, cover=who, kind=kind, body=body)
        return None, body
    c = j.k.snapshot().person(who)
    if c is None:
        j.db.log("cover_missing", person=p.name, cover=who, kind=kind)
        return p, body
    j.db.log("message_rerouted", person=p.name, to=c.name, kind=kind, body=body)
    return c, f"[For {p.name}] {body}"


# ---- page ------------------------------------------------------------------------------
CSS = """body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7;color:#222}
header{background:#14365d;color:#fff;padding:14px 16px}header h1{margin:0;font-size:20px}header p{margin:4px 0 0;opacity:.85;font-size:13px}
main{padding:12px;max-width:640px;margin:auto}h2{font-size:15px;color:#14365d;margin:18px 4px 8px}
.card{background:#fff;border-radius:10px;padding:12px;margin:8px 0;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.card .t{font-weight:600}.card .d{font-size:14px;color:#444;margin:4px 0}
label{display:block;font-size:13px;color:#555;margin:10px 0 3px}select,input{width:100%;box-sizing:border-box;padding:9px;
font-size:16px;border:1px solid #ccc;border-radius:7px}.row{display:flex;gap:10px}.row>div{flex:1}
.kind{display:flex;gap:8px;margin-top:6px}.kind label{flex:1;margin:0;border:1px solid #ccc;border-radius:8px;padding:10px;
font-size:14px;color:#222;background:#fafafa}.kind input{width:auto;margin-right:6px}
button{background:#14365d;color:#fff;border:0;border-radius:8px;padding:11px 14px;font-size:15px;margin-top:12px}
button.end{background:#fff;color:#c62828;border:1px solid #c62828;padding:6px 10px;font-size:13px;margin-top:6px}
.flash{background:#e8f5e9;border-radius:8px;padding:10px;margin:8px 0}.muted{font-size:13px;color:#777}
.tag{display:inline-block;font-size:12px;border-radius:10px;padding:2px 8px;background:#fff4e5;color:#8a5300}
.tag.p{background:#e3ecf7;color:#14365d}"""


def render(j: "Jimmy", snap: Snapshot, p: Person, base: str, flash: str = "") -> str:
    """base is the person's own list path, /t/<code>."""
    today = j.today()
    team = sorted((x for x in snap.team if x.contact_status != "Inactive"), key=lambda x: x.name.lower())
    opts = "".join(f"<option value='{escape(x.name)}'>{escape(x.name)}{' (' + escape(x.role) + ')' if x.role else ''}"
                   f"</option>" for x in team)

    def card(r: dict, can_end: bool) -> str:
        tag = "<span class='tag p'>Permanent</span>" if r["permanent"] else "<span class=tag>Out</span>"
        when = (f"since {fmt_date(r['start'])}" if r["permanent"] else
                f"{fmt_date(r['start'])} through {fmt_date(r['end'])}")
        out = (f"<div class=card><div class=t>{tag} {escape(r['absent'])} &rarr; {escape(r['cover'])}</div>"
               f"<div class=d>{when}. Set by {escape(r['set_by'])}.{(' ' + escape(r['note'])) if r.get('note') else ''}"
               f"</div>")
        if can_end:
            label = "Stop forwarding" if r["permanent"] else ("Back early: end now" if r["start"] <= today else "Cancel")
            out += (f"<form method=post action='{base}/cover'><input type=hidden name=stop value='{r['id']}'>"
                    f"<button class=end>{label}</button></form>")
        return out + "</div>"

    now_rows, later = active(j), upcoming(j)
    done = [r for r in _all(j) if r.get("cancelled") or (r["end"] is not None and r["end"] < today)][-8:]
    html = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jimmy: who's covering</title><style>{CSS}</style></head><body><header>{AVATAR}"
            f"<h1>Who's covering</h1><p>Glenside Auto Sales · {fmt_date(today)} · <a style='color:#fff' "
            f"href='{base}'>back to my list</a></p></header><main>"]
    if flash:
        html.append(f"<p class=flash>{escape(flash)}</p>")
    html.append("<h2>Out now</h2>" + ("".join(card(r, True) for r in now_rows) or
                                      "<p class=muted>Everyone is covering their own work.</p>"))
    if later:
        html.append("<h2>Coming up</h2>" + "".join(card(r, True) for r in later))
    html.append(
        f"<h2>Set up a cover</h2><div class=card><form method=post action='{base}/cover'>"
        f"<label>Who is out</label><select name=absent required><option value=''>Pick a person</option>{opts}</select>"
        f"<label>Who covers</label><select name=cover required><option value=''>Pick a person</option>{opts}</select>"
        "<div class=kind><label><input type=radio name=kind value=temp checked>Out for a while<br>"
        "<span class=muted>Sick day, vacation. Goes back by itself.</span></label>"
        "<label><input type=radio name=kind value=perm>Permanent<br>"
        "<span class=muted>New role, left, new hire. Moves open work now.</span></label></div>"
        f"<div class=row><div><label>First day out</label><input type=date name=start value='{today.isoformat()}'>"
        f"</div><div><label>Last day out</label><input type=date name=end "
        f"value='{(today + timedelta(days=1)).isoformat()}'></div></div>"
        "<label>Note (optional)</label><input name=note placeholder='e.g. vacation, call cell for emergencies'>"
        "<button>Save</button></form>"
        "<p class=muted>While someone is out, the person covering sees their approvals and cars on their own "
        "list under \"Covering for ...\", gets their texts and approval rounds, and can approve up to the absent "
        "person's limit. It all goes back the morning after the last day. A new hire needs to be on the Team tab of "
        "the Jimmy Lists sheet first. Permanent dates are ignored: it starts now.</p></div>")
    if done:
        html.append("<h2>Recent</h2>" + "".join(
            f"<div class=card><div class=d>{escape(r['absent'])} &rarr; {escape(r['cover'])}, "
            f"{fmt_date(r['start'])}{' through ' + fmt_date(r['end']) if r['end'] else ' (permanent)'}"
            f"{', ended by ' + escape(r['ended_by']) if r.get('ended_by') else ''}</div></div>"
            for r in reversed(done)))
    html.append("<p class=muted style='text-align:center;margin:24px 0'>Every change here is logged with your "
                "name.</p></main>" + FOOTER + "</body></html>")
    j.db.log("cover_page_opened", person=p.name)
    return "".join(html)


def act(j: "Jimmy", p: Person, form: dict[str, str]) -> str:
    snap = j.k.snapshot()
    j.db.log("cover_page_action", person=p.name, fields={k: v for k, v in form.items()})
    if form.get("stop"):
        try:
            return end_cover(j, p, int(form["stop"]))
        except ValueError:
            return "Unknown cover."

    def d(k: str) -> date | None:
        try:
            return date.fromisoformat(form.get(k, ""))
        except ValueError:
            return None
    return set_cover(j, snap, p, form.get("absent", ""), form.get("cover", ""), d("start"), d("end"),
                     form.get("kind") == "perm", form.get("note", ""))


def banner(j: "Jimmy", p: Person) -> str:
    """Line at the top of a daily page: who this person covers, or who covers them."""
    out = []
    for name in covering(j, p.name):
        r = record_for(j, name)
        out.append(f"You're covering for {escape(name)} {until_text(r) if r else ''}. Their items are below, "
                   f"marked \"Covering for {escape(name)}\".")
    r = record_for(j, p.name)
    if r:
        out.append(f"{escape(stand_in(j, p.name))} is covering for you {until_text(r)}. Your texts go to them.")
    return "".join(f"<p class=flash style='background:#fff4e5'>{x}</p>" for x in out)
