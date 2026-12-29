"""Jimmy ARB Intel: when a buyer arbitrates a car we sold, what we knew, what we did, and whether the claim holds up.

Ben, Dec 23: when an arbitration notice comes in, compare the claim to the original condition report and announcements.
Marc, Dec 23: "build 5 into the sale arbitrations that the system automatically pulls the purchase CR and info along with
the carfax and what we did to it in recon. Then has that as a synopsis the car and also we need it to look at the NAAA
arbitration policy to make sure its a valid claim", then "add this Jimmy ARB intel to the car".

How it works
* Every open (Pending) claim on Sales ARB is checked by itself: right after it's added (an email, or typed), and by the
  hourly run, which also checks it again when something new turns up (the reason changed, a report arrived, the sale
  report was uploaded, the policy changed). "Check it again" does it now. A closed claim is only checked when asked.
* gather() finds the car by VIN, sold or not (soldcar.py), and collects: the condition report and Carfax we bought it on
  (the Drive PDFs, read now if nobody had read them because the car was already gone; else the files on the Kintone
  record; else what's typed in Kintone), purchase light and notes, our own purchase arbitration, check-in and final
  inspections, recon steps, cost and invoice lines, what we meant to announce, the CR it sold on, and the auction's sale
  report line. What isn't there is listed as missing, never treated as "no problem".
* Claude compares the claim with those records, the auction's own rules and the NAAA policy PDF (brain.check_arbitration),
  and answers: Looks valid, Looks like we can fight it, or Can't tell yet, with the rules it used. It's Jimmy's read; the
  auction decides, and nothing is sent to anyone or changed on the claim.
* Shown on the claim on Office > Sales ARB, on the car's page (also once it's sold; the team only, never vendors), and as
  a line on the claim's item on the Sale ARB person's list. No dollar amounts of ours: the whole team sees the car page.
* Settings > Auction sheet & Ask Jimmy > Arbitration policy: see the policy, upload a newer edition, edit the auction's
  own rules (they win where they differ), and the monthly limit. Jimmy comes with the edition Marc sent (August 5, 2024)
  and a summary of Manheim's rules, and reads Manheim's own policy pages every day (arbpages.py); the pages win.

Jimmy's own database (table arb_intel, one row per check, newest counts). Works in read-only mode.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
from datetime import date, timedelta
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, func, insert, or_, select

from . import arbpages
from .db import _row, metadata
from .util import fmt_date, local

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot

NAME = "Jimmy ARB Intel"
HERE = Path(__file__).resolve().parent / "policy"
BUILT_IN = HERE / "naaa-arbitration-policy-2024-08.pdf"
BUILT_IN_NAME = "NAAA Arbitration Policy, effective August 5, 2024"
NEWER = "https://naaa.com/wp-content/uploads/2026/06/NAAA-Arb-Guidelines-2026.pdf"
KEY_POLICY = "setting:arbintel:policy"  # JSON {"key", "name", "by", "at"}; blank = the edition Jimmy comes with
KEY_RULES = "setting:arbintel:rules"
KEY_CAP = "setting:arbintel:cap"
DEFAULT_CAP = 50.0  # dollars a month
LOCK = "arbintel:lock:"  # + claim id
FILE_READ = "arbintel:file:"  # + kind + sha of a file on the Kintone record -> its reading, so it's paid for once
LOCK_MIN = 15
PER_RUN = 10
AUTO_DAYS = 120  # an older claim still marked Pending is only checked when someone asks
MAX_TRIES = 3  # failed checks of the same facts before the hourly run stops trying
MAX_PDF, MAX_PAGES = 15 * 1024 * 1024, 100

VALID, NOT_VALID, CANT_TELL = "valid", "not_valid", "cant_tell"
VERDICT = {VALID: ("Looks valid", "#fdecea", "#8e1b1b"), NOT_VALID: ("Looks like we can fight it", "#e8f5e9", "#1b5e20"),
           CANT_TELL: ("Can't tell yet", "#fff4e5", "#7a4a00")}

arb_intel = Table(
    "arb_intel", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("claim_id", Integer, index=True),
    Column("vin", String(32), index=True),
    Column("by", String(200)),
    Column("print", String(64)),  # of everything the check read: the same print is never checked twice
    Column("facts", Text),  # JSON: gather()
    Column("reading", Text),  # JSON: Claude's answer; blank when the check failed
    Column("policy", String(200)),
    Column("error", String(400)),
    Column("cost", Float),
)


# ---- storage -----------------------------------------------------------------------------------
def _load(q: Any, j: "Jimmy") -> list[dict]:
    with j.db.engine.begin() as c:
        out = [_row(r) for r in c.execute(q)]
    for r in out:
        r["facts"] = json.loads(r["facts"] or "{}")
        r["reading"] = json.loads(r["reading"] or "{}")
    return out


def latest(j: "Jimmy", claim_ids: list[int]) -> dict[int, dict]:
    """claim id -> its newest check that has an answer, else its newest try. "failed": the error of a newer try."""
    out: dict[int, dict] = {}
    if not claim_ids:
        return out
    for r in _load(select(arb_intel).where(arb_intel.c.claim_id.in_(claim_ids)).order_by(arb_intel.c.id), j):
        have = out.get(r["claim_id"])
        if have and have["reading"] and not r["reading"]:
            have["failed"] = r["error"]
        else:
            out[r["claim_id"]] = {**r, "failed": "" if r["reading"] else r["error"]}
    return out


def spent(j: "Jimmy") -> float:
    first = local(j.cfg, j.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with j.db.engine.begin() as c:
        return float(c.execute(select(func.sum(arb_intel.c.cost)).where(arb_intel.c.ts >= first)).scalar() or 0)


def cap(j: "Jimmy") -> float:
    try:
        return float(j.db.get(KEY_CAP) or DEFAULT_CAP)
    except ValueError:
        return DEFAULT_CAP


# ---- the policy ---------------------------------------------------------------------------------
def policy(j: "Jimmy") -> dict:
    """{"name", "by", "at", "key"}: the one an owner uploaded, else Manheim's current copy ("auto"), else (key "") the
    edition Jimmy comes with."""
    try:
        got = json.loads(j.db.get(KEY_POLICY) or "{}")
    except ValueError:
        got = {}
    return got if got.get("key") else arbpages.naaa(j) or {"key": "", "name": BUILT_IN_NAME, "by": "", "at": ""}


def policy_pdf(j: "Jimmy") -> bytes:
    p = policy(j)
    return j.photo_store.get(p["key"]) if p["key"] else BUILT_IN.read_bytes()


def auction_rules(j: "Jimmy") -> str:
    got = j.db.get(KEY_RULES)
    return got if got is not None and got.strip() else (HERE / "auction-rules.md").read_text(encoding="utf-8").strip()


# ---- what we know about the car -------------------------------------------------------------------
def _d(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _day(v: Any) -> str:
    d = v if isinstance(v, date) else _d(v)
    return f"{d.month}/{d.day}/{d:%y}" if d else ""


def _clean(v: Any, n: int = 600) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _find(j: "Jimmy", snap: "Snapshot", vin: str) -> "Car | None":
    from . import soldcar
    vin = vin.upper()
    return next((c for c in snap.cars if (c.vin or "").strip().upper() == vin), None) or \
        (soldcar.load(j, vin=vin) if vin else None)


def _drive_report(j: "Jimmy", car: "Car | None", vin: str, ids: list[str], kind: str) -> tuple[dict, str, str]:
    """(reading, what it is, link) of the newest Drive report of this kind for the VIN. One that was never read, because
    the car had already left the stock list when it arrived, is read now and kept on its row."""
    from . import carreports as R
    t = R.car_reports.c
    rs = R.rows(j, t.kind == kind, or_(t.car_id.in_(ids or ["-"]), t.vin == vin, t.name.contains(vin[-6:], autoescape=True)))
    early = car.purchase_date - timedelta(days=R.BEFORE_DAYS) if car is not None and car.purchase_date else None

    def ours(r: dict) -> bool:
        if r["status"] in (R.WRONG, R.IGNORED, R.OLD):
            return False
        if r["car_id"] in ids and r["status"] in (R.READ, R.REPLACED):
            return True
        named = r["vin"] or R.name_vin(r["name"] or "")
        return len(named) >= 6 and vin.endswith(named) and not (
            early and r["modified"] and local(j.cfg, r["modified"]).date() < early)

    for r in sorted((r for r in rs if ours(r)), key=lambda r: (r["modified"] or r["ts"], r["id"]), reverse=True):
        if not r["reading"]:
            if R.spent(j) >= R.cap(j) or (r["tries"] or 0) >= R.TRIES:
                continue
            try:
                got = R._read(j, R._drive(j), r)
            except R.DriveProblem as e:
                got = {"error": str(e)}
            if "reading" not in got:
                R._set(j, r["id"], tries=(r["tries"] or 0) + 1, error=str(got.get("error"))[:380])
                j.db.log("arbintel_report_failed", vin=vin, name=r["name"], error=got.get("error"))
                continue
            inside = re.sub(r"[^A-Z0-9]", "", str(got["reading"].get("vin") or "").upper())
            if len(inside) == 17 and inside != vin:
                R._set(j, r["id"], tries=R.TRIES, error=f"The report inside is for VIN {inside}.")
                continue
            # the row stays as it was (waiting): if the car comes back into stock, the hourly check files it as usual
            R._set(j, r["id"], reading=got["reading"], storage_key=got["key"], read_at=j.now(),
                   cost=R.cost_of(getattr(j.cfg, "anthropic_model", ""), got["usage"]))
            r["reading"], r["storage_key"] = got["reading"], got["key"]
        return r["reading"], f"{r['name']}, saved {_day(local(j.cfg, r['modified']).date()) if r['modified'] else '?'}", \
            f"/dashboard/salearb/report/{r['id']}" if r["storage_key"] else ""
    return {}, "", ""


def _kintone_report(j: "Jimmy", car: "Car | None", kind: str, usage: dict) -> tuple[dict, str]:
    """The report attached to the car's Kintone record, read once."""
    from . import carreports as R, purchase
    key = "cr_report" if kind == R.CR else "carfax"
    fs = (car.purchase or {}).get(key) if car is not None else None
    if not isinstance(fs, list) or not fs or str(fs[-1].get("key", "")).startswith("report:"):
        return {}, ""
    try:
        got = purchase.file_for(j, car, key, len(fs) - 1)
        if got is None or not (got[1] == "application/pdf" or got[1] in ("image/jpeg", "image/png", "image/webp")) \
                or len(got[0]) > R.MAX_BYTES:
            return {}, ""
        kept = f"{FILE_READ}{kind}:{hashlib.sha256(got[0]).hexdigest()[:32]}"
        raw = j.db.get(kept)
        if raw:
            return json.loads(raw), f"{got[2]}, on the Kintone record"
        one: dict = {}
        d = (j.brain.read_condition_report if kind == R.CR else j.brain.read_carfax)(got[0], got[1], one)
        for k in ("in", "out"):
            usage[k] = usage.get(k, 0) + one.get(k, 0)
        inside = re.sub(r"[^A-Z0-9]", "", str(d.get("vin") or "").upper())
        if len(inside) == 17 and inside != car.vin.strip().upper():
            return {}, ""
        j.db.put(kept, json.dumps(d))
        return d, f"{got[2]}, on the Kintone record"
    except Exception as e:  # noqa: BLE001  (a file nobody can read must not stop the check)
        j.db.log("arbintel_report_failed", car_id=car.id, name=str(fs[-1].get("name")), error=repr(e)[:300])
        return {}, ""


def _cr_lines(d: dict) -> list[str]:
    from . import carreports as R
    out = []
    if _clean(d.get("grade")) or R.light_text(d):
        out.append(" · ".join(x for x in (f"Grade {_clean(d['grade'])}" if _clean(d.get("grade")) else "", R.light_text(d)) if x))
    out += [f"Announced: {_clean(a)}" for a in d.get("announcements") or [] if _clean(a)]
    out += [f"Serious: {_clean(a)}" for a in d.get("serious") or [] if _clean(a)]
    out += [f"{_clean(x.get('description'))}: {_clean(x.get('condition'))}" for x in d.get("rows") or [] if _clean(x.get("description"))]
    if not d.get("has_condition"):
        out.append("The file has no condition section, so it doesn't say the car was clean.")
    elif not d.get("rows"):
        out.append("It has a condition section and lists no damage.")
    return out[:80]


def _purchase(j: "Jimmy", car: "Car", s: list, missing: list) -> None:
    p = car.purchase or {}
    hist = ((p.get("history") or {}).get("fields") or {}) if isinstance(p.get("history"), dict) else {}
    t = lambda k: _clean(p.get(k) if isinstance(p.get(k), str) else "", 1500) or _clean(hist.get(k) if isinstance(hist.get(k), str) else "", 1500)  # noqa: E731
    lines = [" ".join(x for x in ("Bought", _day(car.purchase_date), f"from {car.source}" if car.source else "",
                                  f"by {car.buyer}" if car.buyer else "", f"with {car.miles:,} miles" if car.miles else "") if x)]
    lines += [f"{lbl}: {t(k)}" for k, lbl in (("light", "Light"), ("light_notes", "Light notes"), ("cr_score", "Incoming CR"),
                                             ("checkin_notes", "Kintone check-in notes")) if t(k)]
    if not t("light"):
        missing.append("The light we bought it under")
    s.append(_sec("bought", "How we bought it", lines))


def _sec(key: str, title: str, lines: list[str], source: str = "", link: str = "") -> dict:
    return {"key": key, "title": title, "lines": [x for x in lines if x], "source": source, "link": link}


def _inspections(j: "Jimmy", car: "Car", ids: list[str], s: list, missing: list) -> None:
    from . import inspections as I
    rs = [r for i in ids for r in I.all_rows(j, i)]
    for kind, title in ((I.CHECKIN, "Our check-in"), (I.FINAL, "Our final inspection")):
        lines, video = [], ""
        for r in sorted((r for r in rs if r["kind"] == kind and r["outcome"] != "replaced"), key=lambda r: r["id"])[-3:]:
            bad = [(lbl, r["results"].get(k) or {}) for k, lbl in I.CATEGORIES if (r["results"].get(k) or {}).get("result") == "fail"]
            ok = [lbl for k, lbl in I.CATEGORIES if (r["results"].get(k) or {}).get("result") == "pass"]
            lines.append(f"{_day(local(j.cfg, r['ts']).date())} by {r['inspector'] or '?'}: {r['outcome']}")
            lines += [f"Failed {lbl}: {_clean(v.get('details')) or 'no details typed'}" for lbl, c in bad for v in I.problems(c)]
            if ok:
                lines.append("Passed: " + ", ".join(ok))
            if _clean(r.get("notes")):
                lines.append(f"Notes: {_clean(r['notes'])}")
            video = r.get("video_url") or video
        if not lines:
            k = _clean(car.checkin_inspection if kind == I.CHECKIN else car.final_inspection)
            lines = [k] if k else []
        if lines:
            s.append(_sec(kind, title, lines, link=video if video.startswith("https://") else ""))
        else:
            missing.append(f"{title}: none in Jimmy")


def _recon(j: "Jimmy", snap: "Snapshot", car: "Car", ids: list[str], s: list, missing: list) -> None:
    from . import bills, costs, kintonecosts
    lines = []
    for x in car.steps:
        when = f"done {_day(x.completed)}" if x.completed else x.status.lower()
        lines.append(f"{x.type}{' by ' + (x.vendor or x.owner) if x.vendor or x.owner else ''}: {when}"
                     + "".join(f". {_clean(n)}" for n in (x.notes, x.job_status_note) if _clean(n)))
    for i in ids:
        lines += [f"Invoice line{' from ' + str(b['vendor_key']).title() if b.get('vendor_key') else ''}: {_clean(b['description'])}"
                  for b in bills.lines(j, car_id=i) if b["status"] == "filed" and b["doc_type"] != "statement" and _clean(b["description"])]
        lines += [f"{c['kind']}{' by ' + c['paid_to'] if c['paid_to'] and c['paid_to'] != kintonecosts.PAID_TO else ''}"
                  f" {_day(c['paid_on'])}{': ' + _clean(c['note']) if _clean(c['note']) else ''}".strip()
                  for c in costs.lines(j, i, live=True)]
    if not lines:  # sold before Jimmy: only Kintone's cost boxes say what was done
        boxes, _names = kintonecosts.field_codes(j, snap)
        who = kintonecosts.vendor_codes(j, snap)
        for b, code in boxes.items():
            if code and (kintonecosts._num((car.details or {}).get(code)) or 0) > 0:
                v = _clean((car.details or {}).get(who.get(b) or ""), 100)
                lines.append(f"{b}: money was spent on it{' (' + v + ')' if v else ''}; Kintone doesn't say what for")
    if lines:
        s.append(_sec("recon", "What we did in recon", list(dict.fromkeys(lines))[:60]))
    else:
        missing.append("Recon work: no steps, invoices or costs on record")


def _notes(j: "Jimmy", ids: list[str], s: list) -> None:
    from .teamasks import comments
    with j.db.engine.begin() as c:
        rs = [_row(r) for r in c.execute(select(comments).where(comments.c.car_id.in_(ids)).order_by(comments.c.id.desc()).limit(20))]
    if rs:
        s.append(_sec("notes", "Team notes on the car", [f"{_day(local(j.cfg, r['ts']).date())} {r['author']}: {_clean(r['body'], 300)}"
                                                         for r in reversed(rs)]))


def _sale_line(j: "Jimmy", vin: str, claim: dict) -> dict | None:
    """The Manheim Sales file's line for the sale this claim is about."""
    from . import salesreport
    rs = [r for r in salesreport.rows(j, vin) if r["sale_ts"]]
    on, arb = _d(claim.get("sale_on")), _d(claim.get("arb_on"))
    if on:
        near = min(rs, key=lambda r: abs((_d(r["sale_ts"]) - on).days), default=None)
        return near if near and abs((_d(near["sale_ts"]) - on).days) <= 3 else None
    return next((r for r in rs if arb is None or _d(r["sale_ts"]) <= arb), None)  # newest first


def _sale(j: "Jimmy", car: "Car | None", vin: str, claim: dict, s: list, missing: list) -> None:
    from . import knownissues
    line = _sale_line(j, vin, claim)
    on = _d(line["sale_ts"]) if line else _d(claim.get("sale_on"))
    out = []
    if on:
        out.append(f"Sold {_day(on)}" + (f" at {claim['sale_where']}" if claim.get("sale_where") else ""))
    elif car is not None and car.sold_date:
        out.append(f"Kintone says it sold {_day(car.sold_date)}")
    else:
        missing.append("The sale date")
    how = " ".join(x for x in ((line or {}).get("channel"), f"lane {line['lane']}" if line and line["lane"] else "",
                               f"run {line['run']}" if line and line["run"] else "") if x)
    if how:
        out.append(f"How it sold: {how}")
    else:
        missing.append("Whether it sold in lane or online (that sets how long the buyer had to file)")
    if line and line["odometer"]:
        out.append(f"Odometer at the sale: {line['odometer']:,.0f}")
    if line and line["psi_status"]:
        out.append(f"Post-sale inspection: {line['psi_status']}")
    price = (line or {}).get("sale_price") or claim.get("sale_price")
    if price:  # the band, never the price: the whole team sees the car page
        out.append("Price: " + ("$3,000 or less, so rights are limited unless a Limited Guarantee was announced" if price <= 3000 else
                                "under $50,000, so each mechanical defect must reach $800" if price < 50000 else
                                "$50,000 or more, so each defect must reach 2% of the price"))
    else:
        missing.append("The sale price (it sets the dollar minimum)")
    if on and _d(claim.get("arb_on")):
        n = (_d(claim["arb_on"]) - on).days + 1
        got = "Jimmy got the arbitration email" if "Email" in (claim.get("origin") or "") else "The claim is dated"
        if n >= 1:
            out.append(f"{got} on day {n}, {_day(claim['arb_on'])} (sale day is day 1)")
    if "Email" in (claim.get("origin") or ""):
        missing.append("The day the buyer filed the claim (Jimmy only knows when the email came)")
    s.append(_sec("sale", "The sale", out))
    p = (car.purchase or {}) if car is not None else {}
    cr = [f"{lbl}: {_clean(p[k])}" for k, lbl in (("cr_sale", "Sale CR"), ("run_cr", "CR for the sale"), ("run_cr_date", "CR date"),
                                                  ("run_cr_notes", "CR notes")) if isinstance(p.get(k), str) and _clean(p[k])]
    if cr:
        s.append(_sec("sale_cr", "The CR it sold on", cr))
    else:
        missing.append("The condition report it sold on")
    if car is not None:
        told = [knownissues.disclose_text(m) for m in knownissues.disclosures(j, car)]
        if told:
            s.append(_sec("announce", "What our final check said to announce", told))
    missing.append("What was actually announced in the lane or listing, and the sale light")


def gather(j: "Jimmy", snap: "Snapshot", claim: dict, usage: dict | None = None) -> dict:
    """Everything on record that bears on the claim: {"car", "sections", "missing", "path"}."""
    from . import arbitration, carreports as R, knownissues, soldcar
    vin = re.sub(r"[^A-Z0-9]", "", (claim["vin"] or "").upper())
    car = _find(j, snap, vin)
    ids = list(dict.fromkeys(x for x in (car.id if car is not None else "", claim.get("car_id") or "") if x))
    s: list[dict] = []
    missing: list[str] = []
    usage = usage if usage is not None else {}
    if car is None:
        missing.append("The car's Kintone record: no record with this VIN")
    else:
        _purchase(j, car, s, missing)
    for kind, title, words, typed in ((R.CR, "Condition report we bought it on", _cr_lines, "pre_existing"),
                                      (R.CARFAX, "Carfax", lambda d: [R.carfax_note(d)], "carfax_notes")):
        d, src, link = _drive_report(j, car, vin, ids, kind)
        if not d:
            d, src = _kintone_report(j, car, kind, usage)
        lines = words(d) if d else []
        p = (car.purchase or {}) if car is not None else {}
        hist = (p.get("history") or {}).get("fields") if isinstance(p.get("history"), dict) else None
        text = p.get(typed) or (hist or {}).get(typed)
        if isinstance(text, str) and text.strip() and not d:
            lines = [_clean(x) for x in text.splitlines() if _clean(x)][:80]
            src = "typed in Kintone"
        if lines:
            s.append(_sec(kind, title, lines, src, link))
        else:
            missing.append(f"{title}: not in Google Drive or on the Kintone record")
    if car is not None:
        own = [i for i in knownissues.issues(j, car) if i["key"].startswith(("arb:", "karb:", "kreview:"))]
        if own:
            s.append(_sec("purchase_arb", "Our own arbitration when we bought it, and old review notes",
                          [f"{i['source']}: {_clean(i['text'])}" for i in own]))
        _inspections(j, car, ids, s, missing)
        _recon(j, snap, car, ids, s, missing)
        _notes(j, ids, s)
    _sale(j, car, vin, claim, s, missing)
    sold = car is not None and claim.get("sale_on") and car.sold_date and abs((car.sold_date - _d(claim["sale_on"])).days) > 14
    if sold:
        missing.append(f"Kintone's newest record for this VIN sold {_day(car.sold_date)}, not {_day(claim['sale_on'])}: "
                       "check these records are from the right time")
    return {"car": claim.get("car_label") or (f"{car.year} {car.make} {car.model}".strip() if car is not None else ""), "vin": vin,
            "sections": s, "missing": missing,
            "path": soldcar.path(j.cfg, car.vin, car.stock) if car is not None else ""}


def _claim_text(j: "Jimmy", claim: dict) -> str:
    """The claim as the buyer and the auction put it, with the email itself when Jimmy has it."""
    out = [f"What the buyer says: {_clean(claim.get('reason'), 2000) or 'no reason given'}",
           f"Type: {claim.get('reason_type') or 'not given'}. Status: {claim.get('outcome')}."]
    seen: set[str] = set()
    from . import inbox
    for n in claim.get("notes") or []:
        text = _clean(n.get("text"), 800)
        out.append(f"Note {str(n.get('on', ''))[:10]} {n.get('by', '')}: {text}")
        m = re.search(r"\[Inbox #(\d+)\]", text)
        if m and m[1] not in seen and len(seen) < 4:
            seen.add(m[1])
            e = inbox.get(j, int(m[1]))
            if e:
                out.append(f"<email subject=\"{_clean(e['subject'], 200)}\">\n{(e['body'] or '')[:5000]}\n</email>")
    return "\n".join(out)


def records_text(j: "Jimmy", claim: dict, facts: dict) -> str:
    out = [f"Car: {facts['car']}, VIN {facts['vin']}", "", "## The claim", _claim_text(j, claim)]
    for x in facts["sections"]:
        out += ["", f"## {x['title']}" + (f" ({x['source']})" if x["source"] else "")] + [f"- {ln}" for ln in x["lines"]]
    return "\n".join(out + ["", "## Missing from our records"] + [f"- {m}" for m in facts["missing"]])


# ---- the check ------------------------------------------------------------------------------------
def _print(j: "Jimmy", text: str) -> str:
    return hashlib.sha256("|".join((text, policy(j)["key"], auction_rules(j), arbpages.for_check(j))).encode()).hexdigest()


def _add(j: "Jimmy", claim: dict, by: str, **vals: Any) -> dict:
    with j.db.engine.begin() as c:
        rid = c.execute(insert(arb_intel).values(ts=j.now(), claim_id=claim["id"], vin=claim["vin"], by=by, policy=policy(j)["name"][:200],
                                                 **vals)).inserted_primary_key[0]
    return _load(select(arb_intel).where(arb_intel.c.id == rid), j)[0]


def check(j: "Jimmy", snap: "Snapshot", sid: int, by: str = "Jimmy", force: bool = False) -> str:
    """Check one claim now. Returns what happened, in words."""
    from . import salearb
    from .carreports import _utc, cost_of
    claim = salearb.get(j, sid)
    if claim is None:
        return "That claim is gone."
    at = _utc(j.db.get(f"{LOCK}{sid}") or "")
    if at and j.now() - at < timedelta(minutes=LOCK_MIN):
        return "Jimmy is already checking that claim. Reload in a minute."
    if spent(j) >= cap(j):
        return f"Jimmy reached this month's ${cap(j):,.0f} limit for arbitration checks. An owner can raise it in Settings."
    j.db.put(f"{LOCK}{sid}", j.now().isoformat())
    usage: dict = {}
    try:
        facts = gather(j, snap, claim, usage)
        text = records_text(j, claim, facts)
        mark = _print(j, text)
        tries = _load(select(arb_intel).where(arb_intel.c.claim_id == sid).order_by(arb_intel.c.id.desc()).limit(MAX_TRIES), j)
        good = next((r for r in tries if r["reading"]), None)
        if not force and ((good and good["print"] == mark) or sum(r["print"] == mark for r in tries) >= MAX_TRIES):
            return "Nothing new since the last check."
        model = getattr(j.cfg, "anthropic_model", "")
        try:
            one: dict = {}
            got = j.brain.check_arbitration(records=text, auction_rules=auction_rules(j), pages=arbpages.for_check(j), policy=policy_pdf(j),
                                            policy_name=policy(j)["name"], today=j.today(), usage=one)
            err = None
        except Exception as e:  # noqa: BLE001  (Claude or the file store is down: the records still show)
            got, err = {}, f"{e.__class__.__name__}: {e}"[:380]
        usage = {k: usage.get(k, 0) + one.get(k, 0) for k in ("in", "out")}
        if got and got.get("verdict") not in VERDICT:
            got["verdict"] = CANT_TELL
        dollars = round(cost_of(model, usage), 4)
        _add(j, claim, by, print=mark, facts=json.dumps(facts), reading=json.dumps(got) if got else "", error=err, cost=dollars)
        j.db.log("arbintel_checked" if got else "arbintel_failed", car_id=claim["car_id"] or None, person=by, actor=by,
                 sale_arbitration=sid, vin=claim["vin"], verdict=got.get("verdict"), missing=len(facts["missing"]), cost=dollars, error=err)
        return f"{NAME}: {VERDICT[got['verdict']][0]}." if got else "Jimmy couldn't finish the check. He tries again within the hour."
    finally:
        j.db.put(f"{LOCK}{sid}", "")


def due(j: "Jimmy") -> list[dict]:
    """The open claims Jimmy checks by himself, newest first."""
    from . import salearb
    since = j.today() - timedelta(days=AUTO_DAYS)
    out = [r for r in salearb.rows(j) if r["outcome"] == salearb.PENDING and r["vin"]
           and (_d(r["arb_on"]) or _d(r["sale_on"]) or local(j.cfg, r["ts"]).date()) >= since]
    return sorted(out, key=lambda r: r["id"], reverse=True)


def hourly(j: "Jimmy") -> str:
    pages = arbpages.refresh(j)
    snap = j.k.snapshot()
    n = failed = 0
    rs = due(j)
    have = latest(j, [r["id"] for r in rs])
    rs.sort(key=lambda r: r["id"] in have)  # never checked first
    for r in rs:
        if n >= PER_RUN:
            break
        try:
            if check(j, snap, r["id"]).startswith(NAME):
                n += 1
        except Exception as e:  # noqa: BLE001  (one car must not stop the others)
            failed += 1
            j.db.log("arbintel_failed", sale_arbitration=r["id"], error=repr(e)[:300])
    return f"arb intel open={len(rs)} checked={n} failed={failed}; {pages}"


def kick(j: "Jimmy", sid: int, by: str = "Jimmy", force: bool = False) -> str:
    """Check a claim without making anyone wait: in the background on the website (app.py turns that on)."""
    def run() -> str:
        try:
            return check(j, j.k.snapshot(), sid, by, force)
        except Exception as e:  # noqa: BLE001
            j.db.log("arbintel_failed", sale_arbitration=sid, error=repr(e)[:300])
            return "Jimmy couldn't finish the check. He tries again within the hour."
    if not getattr(j, "arbintel_background", False):
        return run() if force else ""  # the hourly run does it
    threading.Thread(target=run, daemon=True, name="jimmy-arbintel").start()
    return "Jimmy is checking it now. Reload in a minute or two."


# ---- showing it -------------------------------------------------------------------------------------
CSS = (".ai{border:1px solid #dfe3e8;border-radius:10px;padding:12px 14px;margin:10px 0;background:#fbfcfd}"
       ".ai h4{margin:0 0 6px;font-size:16px}.ai p{margin:6px 0}.ai h5{margin:12px 0 4px;font-size:13px;color:#555}"
       ".ai .v{display:inline-block;border-radius:12px;padding:3px 11px;font-weight:700;font-size:14px;margin-left:6px}"
       ".ai ul{margin:4px 0;padding-left:20px}.ai li{margin:3px 0}.ai dl{display:grid;grid-template-columns:max-content 1fr;gap:5px 12px;margin:8px 0}"
       ".ai dt{color:#555;font-weight:600}.ai dd{margin:0}.ai details{margin:6px 0 0}.ai summary{cursor:pointer}"
       ".ai .meta{font-size:13px;color:#666}@media(max-width:560px){.ai dl{grid-template-columns:1fr;gap:1px}.ai dd{margin-bottom:7px}}")
HELPS = {"glenside": "Helps us", "buyer": "Helps the buyer"}
YN = {"yes": "Yes", "no": "No", "unclear": "Not clear"}


def pill(v: str) -> str:
    words, bg, fg = VERDICT.get(v) or VERDICT[CANT_TELL]
    return f"<span class=v style='background:{bg};color:{fg}'>{words}</span>"


def _ul(xs: list) -> str:
    return "<ul>" + "".join(f"<li>{escape(str(x))}</li>" for x in xs) + "</ul>" if xs else ""


def _facts_html(facts: dict, links: bool) -> str:
    out = ""
    for x in facts.get("sections") or []:
        link = x.get("link") or ""
        show = link.startswith("https://") or (links and link.startswith("/dashboard/"))
        out += (f"<h5>{escape(x['title'])}{' <small>(' + escape(x['source']) + ')</small>' if x.get('source') else ''}"
                + (f" <a href='{escape(link, quote=True)}' target=_blank rel=noopener>Open</a>" if show else "") + "</h5>" + _ul(x["lines"]))
    return out


def box(j: "Jimmy", claim: dict, r: dict | None, can_check: bool, car_link: bool = False, links: bool = True) -> str:
    """One claim's Intel. r: latest()[claim id]. can_check: show "Check it again". links: may open dashboard files."""
    from . import salearb
    btn = ("<form method=post action='/dashboard/salearb/intel' style='margin:8px 0 0'><input type=hidden name=id "
           f"value={claim['id']}><button class=sec>{'Check it again' if r else 'Check this claim'}</button></form>") if can_check else ""
    if r is None:
        if claim["outcome"] != salearb.PENDING and not can_check:
            return ""
        say = ("Jimmy hasn't checked this claim yet. He checks open claims every hour." if claim["outcome"] == salearb.PENDING else
               "Not checked: this claim is closed.")
        return f"<div class=ai><h4>{NAME}</h4><p class=meta>{say}</p>{btn}</div>"
    d, facts = r["reading"], r["facts"]
    head = f"<h4>{NAME}{pill(d['verdict']) if d else ''}</h4>"
    if d:
        rows = "".join(f"<dt>{lbl}</dt><dd><b>{YN.get(d.get(k), 'Not clear')}.</b> {escape(d.get(why) or '')}</dd>" for k, why, lbl in (
            ("known", "known_why", "Did we know?"), ("worked_on", "worked_why", "Did recon work on it?"),
            ("disclosed", "disclosed_why", "Was it disclosed?")))
        rules = "".join(f"<li><b>{escape(x.get('where') or '')}:</b> {escape(x.get('says') or '')} {escape(x.get('means') or '')}"
                        + (f" <b>{HELPS[x['helps']]}.</b>" if x.get("helps") in HELPS else "") + "</li>" for x in d.get("rules") or [])
        body = (f"<p><b>{escape(d.get('verdict_why') or '')}</b></p><p>{escape(d.get('synopsis') or '')}</p><dl>{rows}</dl>"
                + (f"<h5>What the policy says</h5><ul>{rules}</ul>" if rules else "")
                + (f"<h5>Do next</h5>{_ul(d['next_steps'])}" if d.get("next_steps") else "")
                + (f"<h5>Find out</h5>{_ul(d['find_out'])}" if d.get("find_out") else ""))
    else:
        body = "<p>Jimmy pulled the car's records but couldn't finish the check against the policy. He tries again within the hour.</p>"
    if d and r.get("failed"):
        body += "<p class=meta>A newer check didn't finish, so this is the last good one.</p>"
    miss = facts.get("missing") or []
    recs = (f"<details><summary>The records Jimmy used ({len(facts.get('sections') or [])})</summary>{_facts_html(facts, links)}</details>"
            + (f"<details><summary>Not in our records ({len(miss)})</summary>{_ul(miss)}</details>" if miss else ""))
    car = (f"<a href='/dashboard{escape(facts['path'], quote=True)}'>Open the car's page</a> · "
           if car_link and facts.get("path") else "")
    when = local(j.cfg, r["ts"])
    foot = (f"<p class=meta>{car}Checked {fmt_date(when.date())} against the {escape(r['policy'] or 'NAAA policy')} and Manheim's own rules. "
            "This is Jimmy's read. The auction decides.</p>")
    return f"<div class=ai id=intel{claim['id']}>{head}{body}{recs}{foot}{btn}</div>"


def car_card(j: "Jimmy", claims: list[dict]) -> str:
    """The car page (jimmy/salearb.car_section): the newest claim's Intel, older checked ones closed."""
    have = latest(j, [c["id"] for c in claims])
    out = ""
    for n, c in enumerate(sorted(claims, key=lambda c: c["id"], reverse=True)):
        h = box(j, c, have.get(c["id"]), False, links=False)
        if h and n:
            h = f"<details><summary>{NAME} on an earlier claim</summary>{h}</details>"
        out += h
    return f"<style>{CSS}</style>{out}" if out else ""


def line(r: dict | None) -> str:
    """One line for the person's list."""
    d = (r or {}).get("reading") or {}
    return f"{NAME}: {VERDICT[d['verdict']][0]}. {_clean(d.get('verdict_why'), 160)}" if d else ""


# ---- Settings > Auction sheet & Ask Jimmy > Arbitration policy --------------------------------------
def settings_card(j: "Jimmy") -> str:
    p = policy(j)
    mine = p["key"] and not p.get("auto")
    who = " Jimmy keeps this up to date by himself." if p.get("auto") else f" Uploaded by {escape(p['by'])} on {_day(p['at'])}." if mine else ""
    old = "" if p["key"] else (
        "<p style='background:#fff4e5;border-radius:8px;padding:8px 12px'>The NAAA put out a newer edition, effective June 1, 2026. "
        f"<a href='{NEWER}' target=_blank rel=noopener>Download it from the NAAA</a>, then upload it here. Until then Jimmy uses the "
        "2024 edition plus the 2026 changes in the auction's rules below.</p>")
    back = ("<form method=post action='/dashboard/salearb/policy' style='margin:0 0 10px'><button class=sec name=action value=builtin>"
            "Use Manheim's current copy instead</button> <small>Jimmy then keeps it up to date by himself.</small></form>") if mine else ""
    return (f"<div class=card id=arbpolicy><h3 style='margin-top:0'>Arbitration policy</h3><p>{NAME} checks every claim on "
            "<a href='/dashboard/salearb'>Sales ARB</a> against this policy and the auction's own rules.</p>"
            f"<p><b>{escape(p['name'])}</b>.{who} <a href='/dashboard/salearb/policy' target=_blank>Read it</a></p>{old}"
            "<form method=post action='/dashboard/salearb/policy' enctype='multipart/form-data'><p><label>Use a different policy (PDF)<br>"
            "<input type=file name=file accept='.pdf,application/pdf' required></label></p><p><label>What to call it<br>"
            "<input name=name maxlength=150 style='width:100%;box-sizing:border-box' placeholder='NAAA Arbitration Guidelines, effective June 1, 2026' required>"
            f"</label></p><p><button name=action value=upload>Upload</button></p></form>{back}"
            f"{arbpages.card(j)}"
            "<form method=post action='/dashboard/salearb/policy'><p><label>Short summary of Manheim's rules, and anything you want to add "
            f"(Manheim's pages above win where they differ; clear the box to go back to what Jimmy came with)<br><textarea name=rules rows=12 style='width:100%;box-sizing:border-box'>{escape(auction_rules(j))}"
            "</textarea></label></p><p><label>Stop checking after this many dollars in a month<br><input name=cap inputmode=decimal "
            f"value='{cap(j):g}' style='width:90px'></label> <small>${spent(j):,.2f} so far this month</small></p>"
            "<p><button name=action value=rules>Save</button></p></form></div>")


def save_policy(j: "Jimmy", by: str, form: dict[str, str], blob: bytes = b"") -> str:
    what = form.get("action", "")
    if what == "builtin":
        j.db.put(KEY_POLICY, "")
        j.db.log("arbintel_policy", person=by, actor=by, name=policy(j)["name"])
        return f"Jimmy now uses {policy(j)['name']}."
    if what == "pages":
        arbpages.refresh(j, force=True)
        bad = [n for k, (n, _u) in arbpages.PAGES.items() if arbpages.kept(j, k).get("error")]
        return ("Jimmy read all of Manheim's pages." if not bad else
                f"Jimmy couldn't read {len(bad)} of Manheim's {len(arbpages.PAGES)} pages: {', '.join(bad)}. He tries again tomorrow.")
    if what == "rules":
        try:
            c = float(form.get("cap", "").replace("$", "").replace(",", ""))
        except ValueError:
            c = -1.0
        if not 0 <= c <= 10000:
            return "Not saved: type a number of dollars, like 50."
        rules = form.get("rules", "").replace("\r\n", "\n").strip()[:20000]
        built_in = (HERE / "auction-rules.md").read_text(encoding="utf-8").strip()
        j.db.put(KEY_RULES, "" if rules == built_in else rules)
        j.db.put(KEY_CAP, f"{c:g}")
        j.db.log("arbintel_rules", person=by, actor=by, cap=c, rules=rules[:4000])
        return "Saved. Open claims are checked again within the hour."
    if what != "upload":
        return "Nothing changed."
    name = _clean(form.get("name"), 150)
    if not blob or not name:
        return "Not saved: pick the PDF and type what to call it."
    if len(blob) > MAX_PDF:
        return "Not saved: that PDF is over 15 MB."
    try:
        from pypdf import PdfReader
        n = len(PdfReader(io.BytesIO(blob)).pages)
    except Exception:  # noqa: BLE001
        return "Not saved: Jimmy can't open that file. It has to be a PDF."
    if not 0 < n <= MAX_PAGES:
        return f"Not saved: Jimmy can use a policy of up to {MAX_PAGES} pages, and this one has {n}."
    key = f"arb-policy/{hashlib.sha256(blob).hexdigest()[:32]}.pdf"
    j.photo_store.put(key, blob, "application/pdf")
    j.db.put(KEY_POLICY, json.dumps({"key": key, "name": name, "by": by, "at": j.now().isoformat()}))
    j.db.log("arbintel_policy", person=by, actor=by, name=name, key=key, pages=n)
    return f"Jimmy now uses {name} ({n} pages). Open claims are checked again within the hour."


def register(app: Any, j: "Jimmy", need: Any, edited: Any) -> None:
    """Dashboard: the check button, the policy, and the reports a claim's records point to."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import RedirectResponse, Response

    from . import carreports, salearb
    from .purchase import response

    @app.post("/dashboard/salearb/intel")
    async def ai_check(req: Request) -> Response:
        _snap, u = need(req)
        sid = str((await req.form()).get("id", ""))
        if not sid.isdigit() or not salearb.can_edit(j, u.person):
            raise HTTPException(403)
        edited(u, "salearb", {"action": "intel", "id": sid}, req)
        msg = await run_in_threadpool(kick, j, int(sid), u.name, True)
        return RedirectResponse(f"/dashboard/salearb?msg={quote(msg)}#s{sid}", status_code=303)

    @app.get("/dashboard/salearb/policy")
    def ai_policy(req: Request) -> Response:
        need(req)
        return response((policy_pdf(j), "application/pdf", policy(j)["name"] + ".pdf"))

    @app.post("/dashboard/salearb/policy")
    async def ai_policy_save(req: Request) -> Response:
        _snap, u = need(req, owner=True)
        form = await req.form()
        f = form.get("file")
        blob = await f.read(MAX_PDF + 1) if hasattr(f, "read") else b""
        words = {k: str(v) for k, v in form.items() if not hasattr(v, "read")}
        edited(u, "arbitration policy", {k: v[:300] for k, v in words.items()}, req)
        msg = await run_in_threadpool(save_policy, j, u.name, words, blob)
        return RedirectResponse(f"/dashboard/settings/reports?msg={quote(msg)}#arbpolicy", status_code=303)

    @app.get("/dashboard/salearb/report/{rid}")
    def ai_report(req: Request, rid: int) -> Response:
        """A Carfax or condition report, for a car with a claim (the Sale ARB role can't open Carfax & CRs itself)."""
        need(req)
        link = f"/dashboard/salearb/report/{rid}"
        r = carreports.get(j, rid)
        ours = r is not None and any(x.get("link") == link for i in latest(j, [c["id"] for c in salearb.rows(j)]).values()
                                     for x in i["facts"].get("sections") or [])
        got = carreports.file_bytes(j, f"report:{rid}") if ours else None
        if got is None:
            raise HTTPException(404, "Jimmy doesn't have that file.")
        return response((*got, r["name"]))
