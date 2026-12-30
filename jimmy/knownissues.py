"""Known issues at the final inspection (Marc, Dec 17: "we buy a car and we have a known
issue in the CR when we buy it or on the initial inspection. The final inspection needs
to flag this").

Before a car goes to the sale, the final inspector checks every issue we already knew
about. The final inspection form lists them at the top, to read:

* Pre-Existing Conditions from Kintone's Purchase Type section (the CR damage list),
  one line each.
* The Red / Yellow light announcement (light notes), when the car wasn't a Green light.
* Kintone's Check In Notes, and the Kintone check-in result when the car was checked in
  there and never in Jimmy, plus the imported old check-in ("History before Jimmy"): its
  pre-existing conditions, light notes, check-in notes and Inventory Review Notes.
* Every Fail at a check-in inspection in Jimmy (and the Inventory Review Notes),
  plus every Fail at an earlier final check.
* Arbitration: the car's Arbitration list row (any status) and Kintone's Purchase ARB
  Requested = Yes with its notes.

The list has no buttons of its own (Marc's inspector, Dec 22: each category already gets a
Pass or Fail). Every issue is still settled when the check is saved:

* its category failed (only when the issue plainly belongs to one category): Not fixed;
* everything else is covered by one question after the categories, "Are any of these known
  issues still on the car?": No clears them all, Yes shows the list to tick, and a ticked
  one is Not fixed. A Pass alone never clears an issue, because a car can pass with a dent
  we decided to live with, and that dent has to be announced.

The marks are saved with the inspection (table known_issue_marks). Checks before Dec 22
have Fixed / Not fixed / Doesn't apply marks, one tap each.

A "Not fixed" issue stays on the car until a later final check marks it fixed:
* car page: a red "Disclose at sale" card;
* recon board: a "Disclose" tag on the car's card;
* the Thursday auction list: in the Final check column;
* the Thursday auction sheet email and PDF: an "Announce at the sale" list under the table;
* the buyer (else the escalation owner) and the recon manager get one text per final check,
  about the ticked ones (a failed category already has its redo step).

An issue added after the car's final check (a new arbitration, say) shows on the car
page as not checked yet, so it isn't missed.
"""
from __future__ import annotations

import hashlib
import re
from html import escape
from typing import TYPE_CHECKING, Any

from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select

from .db import _row, metadata
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

DISCLOSE, GONE = "disclose", "gone"
# fixed / na: only on final checks saved before Dec 22
MARK_LABEL = {DISCLOSE: "Not fixed: disclose", GONE: "Not on the car now", "fixed": "Fixed", "na": "Doesn't apply"}
# the one question, form field ki_any
NONE_LEFT, SOME_LEFT = "none", "some"

# words that place an issue in an inspection category. Used only to read a category's Fail as "not fixed",
# and only when the words point to exactly one category; anything else is asked.
_WORDS = {
    "body": r"bumper|paint|scratch|scrape|fender|quarter panel|rust|frame|grille|mirror|dent",
    "pdr": r"pdr|ding|dent|hail",
    "glass": r"windshield|glass|window",
    "upholstery": r"upholstery|seat|carpet|headliner|interior",
    "mechanical": r"engine|transmission|brake|abs|suspension|battery|alternator|exhaust|strut|misfire|mechanical",
    "fluids": r"oil|coolant|fluid|leak",
    "wheels": r"tire|wheel|rim",
    "detail": r"detail|odor|smell|stain",
}
_CAT_RE = {k: re.compile(rf"\b(?:{v})(?:s|ed|ing)?\b", re.I) for k, v in _WORDS.items()}

known_issue_marks = Table(
    "known_issue_marks",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("car_id", String(64), index=True),
    Column("inspection_id", Integer, index=True),
    Column("issue_key", String(80)),
    Column("source", String(200)),
    Column("text", Text),
    Column("mark", String(12)),  # disclose / gone (before Dec 22: fixed / disclose / na)
    Column("note", Text),
    Column("by", String(200)),
)


def _h(s: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", s.strip().lower()).encode()).hexdigest()[:10]


def _lines(v: Any) -> list[str]:
    return [x.strip() for x in v.splitlines() if x.strip()] if isinstance(v, str) else []


def _pre_text(line: str) -> str:
    bits = re.split(r"\t+|\s{2,}", line, maxsplit=1)
    return f"{bits[0].strip()} · {bits[1].strip()}" if len(bits) == 2 and bits[1].strip() else line


# ---- the list of known issues ----------------------------------------------------------------
def issues(j: "Jimmy", car: "Car", rows: list[dict] | None = None) -> list[dict]:
    """Every issue known about the car before its final check, oldest source first.
    Each: key (stable), source, text, and where it went (step) when Jimmy knows."""
    from . import arbitration, inspections as I
    p = car.purchase or {}
    out: list[dict] = []
    seen: set[str] = set()

    def add(key: str, source: str, text: str, went: str = "") -> None:
        if key in seen or not text.strip():
            return
        seen.add(key)
        out.append({"key": key, "source": source, "text": text.strip()[:600], "went": went})

    for line in _lines(p.get("pre_existing")):
        add(f"pre:{_h(line)}", "Pre-existing (CR)", _pre_text(line))
    light = p.get("light") if isinstance(p.get("light"), str) else ""
    if light and "green" not in light.lower():
        notes = p.get("light_notes") if isinstance(p.get("light_notes"), str) else ""
        add(f"light:{_h(light + notes)}", light, notes or f"Bought on a {light}: see the CR")
    if isinstance(p.get("checkin_notes"), str) and p["checkin_notes"].strip():
        add(f"knote:{_h(p['checkin_notes'])}", "Kintone check-in notes", p["checkin_notes"])

    # the old Kintone check-in imported from an Inventory export ("History before Jimmy", jimmy/checkinimport.py);
    # an item that matches today's purchase info has the same key, so it shows once
    hist = ((p.get("history") or {}).get("fields") or {}) if isinstance(p.get("history"), dict) else {}
    for line in _lines(hist.get("pre_existing")):
        add(f"pre:{_h(line)}", "Pre-existing (old Kintone check-in)", _pre_text(line))
    hl = hist.get("light") if isinstance(hist.get("light"), str) else ""
    if hl and "green" not in hl.lower():
        hn = hist.get("light_notes") if isinstance(hist.get("light_notes"), str) else ""
        add(f"light:{_h(hl + hn)}", f"{hl} (old Kintone check-in)", hn or f"Bought on a {hl}: see the CR")
    if isinstance(hist.get("checkin_notes"), str) and hist["checkin_notes"].strip():
        add(f"knote:{_h(hist['checkin_notes'])}", "Old Kintone check-in notes", hist["checkin_notes"])
    if isinstance(hist.get("review_notes"), str) and hist["review_notes"].strip():
        add(f"kreview:{_h(hist['review_notes'])}", "Old Kintone Inventory Review Notes", hist["review_notes"])

    steps = {s.id: s for s in car.steps}

    def went(v: dict) -> str:
        s = steps.get(v.get("step_id") or "")
        if s is None:
            return ""
        who = s.vendor or s.owner or ""
        return f"{s.type} step{' (' + who + ')' if who else ''}: {'done' if not s.is_open else s.status.lower()}"

    rows = rows if rows is not None else I.all_rows(j, car.id)
    jimmy_checkin = False
    for r in rows:
        if r["kind"] == I.CHECKIN:
            jimmy_checkin = True
        when = fmt_date(local(j.cfg, r["ts"]).date()) if r.get("ts") else ""
        tag = "Check-in" if r["kind"] == I.CHECKIN else "Earlier final check"
        for k, label in I.CATEGORIES:
            v = r["results"].get(k) or {}
            if v.get("result") == "fail":
                major = " (major mechanical)" if k == "mechanical" and r.get("major_mech") else ""
                for n, x in enumerate(I.problems(v), 1):  # several problems in one category: each its own issue
                    add(f"{'chk' if r['kind'] == I.CHECKIN else 'fin'}:{r['id']}:{f'{n}:' if n > 1 else ''}{k}",
                        f"{tag} {when} · {label}{major}", x.get("details") or label, went(x))
        if r["kind"] == I.CHECKIN and (r.get("notes") or "").strip():
            add(f"chknote:{r['id']}", f"Check-in {when} · Inventory Review Notes", r["notes"])
    if not jimmy_checkin and car.checkin_inspection and "fail" in car.checkin_inspection.lower():
        add(f"kchk:{_h(car.checkin_inspection)}", "Check-in (Kintone)", car.checkin_inspection)

    if arbitration.kintone_says_yes(car):
        notes = p.get("arb_notes") if isinstance(p.get("arb_notes"), str) else ""
        add(f"karb:{_h(notes)}", "Purchase ARB requested (Kintone)", notes or "Arbitration requested at purchase")
    for a in arbitration.rows(j, car.id):
        add(f"arb:{a['id']}", f"Arbitration ({a['status'].lower()}, flagged {fmt_date(local(j.cfg, a['ts']).date())})",
            a.get("reason") or "Flagged for arbitration")
    return out


# ---- marks -------------------------------------------------------------------------------------
def _all_marks(j: "Jimmy") -> dict[str, list[dict]]:
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(known_issue_marks).order_by(known_issue_marks.c.id))]
    out: dict[str, list[dict]] = {}
    for r in rs:
        out.setdefault(str(r["car_id"]), []).append(r)
    return out


def marks(j: "Jimmy", car_id: str) -> list[dict]:
    from .speed import active, memo
    if active():
        return memo("known_issue_marks", lambda: _all_marks(j)).get(str(car_id), [])
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(select(known_issue_marks).where(known_issue_marks.c.car_id == str(car_id))
                                           .order_by(known_issue_marks.c.id))]


def latest_marks(j: "Jimmy", car_id: str) -> dict[str, dict]:
    """issue key -> its newest mark."""
    out: dict[str, dict] = {}
    for m in marks(j, car_id):
        out[m["issue_key"]] = m
    return out


def disclosures(j: "Jimmy", car: "Car") -> list[dict]:
    """Issues whose newest mark is Not fixed: what to announce at the sale."""
    return [m for m in latest_marks(j, car.id).values() if m["mark"] == DISCLOSE]


def disclose_text(m: dict) -> str:
    return m["text"] + (f" ({m['note']})" if m.get("note") else "")


def unchecked(j: "Jimmy", car: "Car") -> list[dict]:
    """Known issues no final check has marked yet, once the car has had a final check."""
    ms = marks(j, car.id)
    if not ms:
        return []
    done = {m["issue_key"] for m in ms}
    return [i for i in issues(j, car) if i["key"] not in done]


def category(i: dict) -> str:
    """The one inspection category this issue belongs to, or '' when it isn't clear."""
    if i["key"].startswith(("chk:", "fin:")):  # a Fail at an earlier inspection: its own category
        return i["key"].rsplit(":", 1)[1]
    hits = [k for k, rx in _CAT_RE.items() if rx.search(i["text"])]
    return hits[0] if len(hits) == 1 else ""


def _failed(i: dict, form: dict[str, str]) -> bool:
    k = category(i)
    return bool(k) and form.get(f"r_{k}") == "fail"


def validate(j: "Jimmy", car: "Car", form: dict[str, str]) -> list[str]:
    ask = [i for i in issues(j, car) if not _failed(i, form)]
    if not ask:
        return []
    ans = form.get("ki_any", "")
    if ans not in (NONE_LEFT, SOME_LEFT):
        return ["Known issues: say if any are still on the car"]
    if ans == SOME_LEFT and not any(form.get(f"ki_{i['key']}") for i in ask):
        return ["Known issues: tick the ones still on the car"]
    return []


def save(j: "Jimmy", car: "Car", inspection_id: int, by: str, form: dict[str, str],
         items: list[dict] | None = None) -> list[dict]:
    """Settle every known issue at one final inspection. Returns the saved marks; auto = read
    from a failed category instead of ticked."""
    items = items if items is not None else issues(j, car)
    now = j.now()
    out = []
    with j.db.engine.begin() as c:
        for i in items:
            auto = _failed(i, form)
            left = auto or (form.get("ki_any") == SOME_LEFT and bool(form.get(f"ki_{i['key']}")))
            row = dict(ts=now, car_id=str(car.id), inspection_id=inspection_id, issue_key=i["key"][:80],
                       source=i["source"][:200], text=i["text"], mark=DISCLOSE if left else GONE,
                       note=form.get(f"kn_{i['key']}", "").strip()[:1000] if left and not auto else "", by=by)
            c.execute(insert(known_issue_marks).values(**row))
            out.append({**row, "auto": auto})
    if out:
        j.db.log("known_issues_marked", car_id=car.id, actor=by, person=by, inspection=inspection_id,
                 marks=[{"source": r["source"], "text": r["text"], "mark": r["mark"], "note": r["note"],
                         "auto": r["auto"]} for r in out])
    return out


def alert(j: "Jimmy", snap: "Snapshot", car: "Car", by: "Person", saved: list[dict], manager: str) -> list[str]:
    """One text to the buyer (else the escalation owner) and the recon manager when a final
    check leaves known issues not fixed. Not for a failed category's: those have a redo step.
    Returns who was told."""
    bad = [m for m in saved if m["mark"] == DISCLOSE and not m.get("auto")]
    if not bad:
        return []
    from . import carpage, templates as T
    names = []
    buyer = snap.person(car.buyer) if car.buyer else None
    if buyer is None or buyer.kind != "team" or buyer.contact_status == "Inactive":
        buyer = snap.person(j.cfg.escalation_owner)
    for p in (buyer, snap.person(manager) if manager else None):
        if p is None or p.kind != "team" or p.name in names:
            continue
        names.append(p.name)
    items = "; ".join(disclose_text(m) for m in bad)
    body = (f"{T.SIGN}: final check on {car.label} by {by.name}: {len(bad)} known issue"
            f"{'s' if len(bad) != 1 else ''} NOT fixed, to disclose at the sale: {items[:400]}. "
            f"Want any fixed instead? Add a step on the car page: {carpage.link(j.cfg, car)}")
    for n in names:
        j._send(snap.person(n), body, kind="known_issue", cars=[car])
    j.db.log("known_issues_alert", car_id=car.id, actor=by.name, to=names, issues=[m["text"] for m in bad])
    return names


# ---- page parts ---------------------------------------------------------------------------------
CSS = """.ki{background:#fff8e1;border:1px solid #f0d58c;border-radius:8px;padding:8px 10px;margin:6px 0 12px}
.ki>b{font-size:16px}.ki .kii{border-top:1px solid #f0e3b5;padding:8px 0}.ki .kii:first-of-type{border-top:0}
.ki .src,.kq .src{font-size:12px;color:#7a5b00;font-weight:600}.ki .txt{font-size:15px;margin:2px 0 6px}.ki .went{font-size:12px;color:#555}
.kq{border-top:1px solid #eee;padding:10px 0}
.kq .kt{display:none;border-top:1px solid #f0e3b5;padding:6px 0}.kq .kl{display:none;background:#fff8e1;border-radius:8px;padding:8px;margin-top:8px}
.kq .kt label{display:flex;gap:8px;align-items:flex-start;font-size:15px;font-weight:400;color:#222;margin:0;cursor:pointer}
.kq .kt input{width:20px;height:20px;flex:none;margin:0}.kq .kn{display:none;margin-top:6px}
.dis{border-left:4px solid #c62828}.dis ul{margin:4px 0 0;padding-left:18px}.dis li{margin:2px 0}
.kires td{font-size:13px}.kires .fixed{color:#2e7d32;font-weight:600}.kires .disclose{color:#c62828;font-weight:600}
.kires .na,.kires .gone{color:#555;font-weight:600}"""

JS = """<script>(function(){document.querySelectorAll('form.insp').forEach(function(f){var q=f.querySelector('.kq');if(!q)return;
function p(){var some=(q.querySelector('input[name=ki_any]:checked')||{}).value=='some',n=0;
q.querySelectorAll('.kt').forEach(function(k){var c=k.dataset.cat,x=c&&f.querySelector('input[name=r_'+c+'][value=fail]:checked'),
t=k.querySelector('input').checked;k.style.display=x?'none':'block';if(!x)n++;k.querySelector('.kn').style.display=t?'block':'none'});
q.style.display=n?'block':'none';q.querySelector('.kl').style.display=some?'block':'none'}
f.addEventListener('change',p);p()})})();</script>"""


def form_box(j: "Jimmy", car: "Car") -> str:
    """The Known issues list at the top of the final inspection form: to read, no buttons."""
    items = issues(j, car)
    if not items:
        return ("<div class='ki note' style='background:#f6f8fa;border-color:#e3e6ea'>No known issues from the CR, "
                "purchase info, check-in or arbitration for this car.</div>")
    before = latest_marks(j, car.id)
    h = [f"<div class=ki><b>Known issues ({len(items)})</b><div class=note style='margin:2px 0 6px'>From the CR, "
         "purchase info, check-in and arbitration. Look for these as you go: nothing to tap here.</div>"]
    for n, i in enumerate(items, 1):
        prev = before.get(i["key"])
        was = (f"<div class=went>Last final check: {escape(MARK_LABEL.get(prev['mark'], prev['mark']))}"
               f"{' · ' + escape(prev['note']) if prev.get('note') else ''}</div>") if prev else ""
        h.append(f"<div class=kii><div class=src>{n}. {escape(i['source'])}</div><div class=txt>{escape(i['text'])}</div>"
                 + (f"<div class=went>→ {escape(i['went'])}</div>" if i["went"] else "") + was + "</div>")
    h.append("</div>")
    return "".join(h)


def question(j: "Jimmy", car: "Car") -> str:
    """After the categories: one question for every known issue a Fail didn't settle."""
    items = issues(j, car)
    if not items:
        return ""
    rows = []
    for i in items:
        k = escape(i["key"], quote=True)
        rows.append(f"<div class=kt data-cat='{category(i)}'><label><input type=checkbox name='ki_{k}' value=1>"
                    f"<span>{escape(i['text'])}<br><span class=src>{escape(i['source'])}</span></span></label>"
                    f"<div class=kn><textarea name='kn_{k}' rows=1 placeholder='What to announce, if more than this "
                    "(optional)'></textarea></div></div>")
    return ("<div class=kq><div class=ich><b>Are any of the known issues still on the car?</b><span class='pf pf2'>"
            f"<label class=pass><input type=radio name=ki_any value={NONE_LEFT}>No</label>"
            f"<label class=fail><input type=radio name=ki_any value={SOME_LEFT}>Yes</label></span></div>"
            "<div class=note>Say Yes even if the car passes with it, like a small dent we're leaving.</div>"
            "<div class=kl><div class=note>Tick what's still there. It's disclosed at the sale and the buyer is told."
            f"</div>{''.join(rows)}</div></div>")


def result_html(j: "Jimmy", inspection_id: int, car_id: str) -> str:
    """The marks saved with one final inspection, under its result on the car page."""
    ms = [m for m in marks(j, car_id) if m["inspection_id"] == inspection_id]
    if not ms:
        return ""
    rows = "".join(f"<tr><td>{escape(m['text'])}<br><span class=note>{escape(m['source'])}</span></td>"
                   f"<td class={m['mark']}>{escape(MARK_LABEL.get(m['mark'], m['mark']))}</td>"
                   f"<td>{escape(m['note'] or '')}</td></tr>" for m in ms)
    return f"<div class=t style='margin-top:8px;font-size:14px'>Known issues</div><table class=kires>{rows}</table>"


def car_card(j: "Jimmy", car: "Car", viewer: Any) -> str:
    """Red card on the car page while known issues are not fixed (and a note for ones not checked)."""
    if viewer is not None and getattr(viewer, "kind", "") == "vendor":
        return ""
    dis = disclosures(j, car)
    new = unchecked(j, car)
    if not dis and not new:
        return ""
    h = ["<div class='card dis' id=disclose>"]
    if dis:
        h.append(f"<div class=t style='color:#c62828'>Disclose at sale: {len(dis)} known issue{'s' if len(dis) != 1 else ''} "
                 "not fixed</div><ul>" + "".join(
                     f"<li>{escape(disclose_text(m))} <span class=note>({escape(m['source'])}; marked by "
                     f"{escape(m['by'] or '')} {fmt_date(local(j.cfg, m['ts']).date())})</span></li>" for m in dis)
                 + "</ul><div class=note>Want one fixed instead? Add a step, then do a new final check.</div>")
    if new:
        h.append(f"<div class=t style='margin-top:6px;color:#a15c00'>{len(new)} known issue{'s' if len(new) != 1 else ''} "
                 "added since the final check</div><ul>" + "".join(
                     f"<li>{escape(i['text'])} <span class=note>({escape(i['source'])})</span></li>" for i in new)
                 + "</ul><div class=note>A new final check marks them.</div>")
    h.append("</div>")
    return "".join(h)


def board_tag(j: "Jimmy", car: "Car") -> str:
    n = len(disclosures(j, car))
    return (f"<span class='tg red' title='Known issues not fixed: disclose at the sale'>Disclose {n}</span>"
            if n else "")


def auction_note(j: "Jimmy", car: "Car") -> str:
    """For the auction list's Final check column."""
    dis = disclosures(j, car)
    if not dis:
        return ""
    return ("<br><span class=no><b>Disclose:</b> " + escape("; ".join(disclose_text(m) for m in dis)) + "</span>")
