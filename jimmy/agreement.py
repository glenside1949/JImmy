"""Signed vendor agreement (Marc, Dec 15: "shouldn't we add a vendor agreement", and "it should have
liability during their possession, that their insurance covers it").

How it works
  * Glenside's vendor agreement lives in Jimmy as text an owner can edit on Settings > Vendor agreement
    (/dashboard/agreement/edit). Every save is a new version with its own SHA-256. A new version starts
    as a DRAFT: no vendor gets it until an owner presses "Approve this version".
  * Vendors sign it on the same private link as text consent (/c/<token>, consent.py). A new vendor
    gets ONE link with both: the agreement (required) and text consent (optional: texts are never a
    condition of doing business). A vendor who already signed consent gets the agreement alone.
  * On that page the vendor can also upload their certificate of insurance (PDF or photo) and its
    expiry date. Owners and managers can add one on the vendor's record too (a COI that came by email).
  * Jimmy keeps every signed copy forever: typed name, title, optional drawn signature, time, IP,
    browser, the exact wording and its SHA-256, the version, and who sent the link. Nothing is
    overwritten: signing a new version adds a new entry.
  * Badges: green "Agreement signed" (this version), amber "Link sent" or "Signed an older version",
    gray "Not sent"; insurance green (on file), amber (expires within 30 days), red (expired), gray (none).

Automatic links (only once the wording is approved, never in test mode):
  * a vendor added after the agreement was first approved gets one link (consent.auto_send adds the
    agreement to their consent link, or agreement.auto_send sends it on the next hourly run);
  * when owners approve a NEW version, every vendor who signed an older one gets one link to sign again;
  * vendors already listed when the agreement was first approved and never signed: an owner presses
    "Send to every vendor who hasn't signed" (no surprise blast).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request

from .util import fmt_time, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

DOC_KEY = "setting:vendor_agreement"  # the current version: {version, text, sha256, saved_*, approved_*}
VER = "agreementver:"  # + version: every version ever saved
REC = "agreement:"  # + lower(name): signed agreements, oldest first
COI = "coi:"  # + lower(name): insurance certificates, oldest first
SEEN = "agreementauto:seen"  # vendors listed when the agreement was first approved
AUTO_KEY = "setting:agreement_auto"  # "0" = owners turned automatic agreement links off
AUTO_BY = "Jimmy (automatic)"
AUTO_PER_RUN = 20
COI_MAX = 10 * 1024 * 1024
COI_SOON = timedelta(days=30)  # amber from 30 days before a certificate expires
COI_DAYS = 30  # proof of insurance is due 30 days after signing (Marc, Dec 15)
COI_REMIND_DAYS = (7, 14, 21, 28, 31)  # 31 = once, the day after the deadline
COI_SENT = "coiremind:sent"
TEXT_MAX = 40_000

LEGAL_NAME = "Glenside Auto Sales Company INC"  # Marc, Dec 15
DEFAULT_VERSION = "2026-12-17"
DEFAULT_TEXT = """## Parties and purpose

This agreement is between Glenside Auto Sales Company INC ("Glenside") and the vendor named on this page ("Vendor"), who repairs, reconditions, details or transports Glenside's used cars. Every day a car sits costs Glenside money, so this agreement sets clear turnaround times, approved estimates with photos before work, and completed photos when done.

Glenside uses an automated assistant called Jimmy to text and email vendors about each car. Jimmy confirms dates, asks for status and collects estimates and photos. Jimmy never approves estimates, bills or changes to work; a named Glenside approver does. Questions: email Glenside at support@glensideauto.com.

## Turnaround times

Estimates are due on the times below, counted in business days (Monday to Friday) from when the car arrives at Vendor. Once an estimate is approved, Vendor makes a best effort to work on the car while it is in Vendor's possession and does not let it sit idle. The work times below are targets, not guarantees.

- **Mechanical:** estimate the same business day; work target 5 days after approval. Parts delays are reported the day Vendor learns of them.
- **Body:** estimate within 1 business day; work target 7 days after approval. Panel and paint up to 3 panels; more by agreement.
- **Detail:** estimate the same business day; work target 1 day after approval.
- **Transport:** no estimate needed (price book); pickup within 1 day; delivered the same or next day.

Each car has a due date that Glenside plans back from the car's sale date, shown on Vendor's to-do page. If a date will slip, Vendor tells Jimmy before it slips and gives a new date.

## Estimates before work

Vendor does no work until a Glenside approver (the car's buyer or a manager) approves a written estimate. Approval by text or on Vendor's to-do page through Jimmy counts as written.

- **Estimate first, with photos.** Before starting, Vendor texts or emails Jimmy an itemized estimate (parts, labor and total, using price book prices where they apply) plus photos of the damage or problem.
- **Any change needs approval first.** If the job grows or changes, Vendor sends a revised estimate with photos and waits for approval before doing the added work. There is no overage allowance: work done without approval is not paid.
- **Second quote over $1,000.** For an estimate over $1,000, Glenside may get a second quote before approving.
- **Approved estimate is the price.** Glenside pays the approved estimate, no more. Transport runs at price book rates and needs no estimate.

## Texting with Jimmy

Jimmy texts Monday to Friday from 8 am Eastern until 5 pm Monday to Wednesday, 6 pm Thursday and 3 pm Friday. Each morning Vendor gets one text with a link to Vendor's own to-do page, listing every Glenside car and step due. Other texts are only for a car that is off track. Each car is named by year, make, model, stock number and the last 6 of the VIN.

- Reply to Jimmy's texts within 4 business hours. Short replies are fine: "YES", "done", "Thursday", or a photo.
- Text "done" with completed photos the day a car is finished and ready for pickup.
- If Vendor goes quiet, Jimmy nudges once. Then a Glenside manager calls. At 5 business days late, a Glenside owner is told.
- Texts are covered by the separate text-message consent. Agreeing to texts is not a condition of this agreement: Vendor can reply STOP at any time, and Glenside then uses email or phone.

## Completion and payment

- **Completed photos.** When a car is finished, Vendor texts Jimmy "done" with photos of the completed work, the same day.
- Photos and estimates name the car by stock number or the last 6 of the VIN.
- **Required before payment.** Glenside pays nothing on a car until it has all three: before photos, an approved estimate (including approval of any changes), and after photos. The invoice must match the approved estimate.
- Glenside pays Net 15, counted from the day all three are received, by ACH (preferred) or check. Vendor provides a W-9 before the first payment.

## Care, custody and insurance

Vendor is responsible for each Glenside car from the moment Vendor picks it up or it is dropped off with Vendor, until it is returned to Glenside or delivered where Glenside says. A vendor who works on site at Glenside's building is responsible for a car only while working on it.

- **Liability.** Vendor pays for any loss of or damage to a car while it is in Vendor's care, including theft, fire, weather, accidents, and damage by Vendor's staff or drivers.
- **Insurance.** Vendor keeps garagekeepers liability and general liability insurance that covers Glenside's cars while in Vendor's care, plus auto liability and cargo coverage for transport. Vendor's insurance is primary for any loss in Vendor's care.
- **Proof on file.** Vendor gives Glenside a current certificate of insurance before the first car and a new one before each policy expires. Glenside may stop sending cars to Vendor while no current certificate is on file.
- **Indemnity.** Vendor will defend and hold Glenside harmless from claims, losses and costs caused by Vendor's work or by Vendor's care of the cars.
- **Reporting.** Vendor tells Glenside the same day about any damage, theft or accident involving a car, with photos.

## Quality and term

- Vendor redoes faulty work at no charge within 30 days of completion.
- Glenside may send any car to any vendor. Either side may end this agreement with 14 days' written notice. Work already approved is still completed and paid.
- Price book changes take effect only when both sides sign a new book.

## Signature

Typing a name and tapping "I agree and sign" is an electronic signature with the same effect as signing on paper. Glenside keeps a copy of the exact version signed, with the date and time."""


# ---- the wording -------------------------------------------------------------------------
def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _norm(text: str) -> str:
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def doc(db: Any) -> dict:
    """The current version (approved or a draft)."""
    raw = db.get(DOC_KEY)
    if raw:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    t = _norm(DEFAULT_TEXT)
    return {"version": DEFAULT_VERSION, "text": t, "sha256": sha(t), "saved_by": "", "saved_at": "",
            "approved_by": "", "approved_at": "", "default": True}


def approved(db: Any) -> bool:
    return bool(doc(db).get("approved_at"))


def live(db: Any) -> dict | None:
    """The version vendors sign, or None while the wording isn't approved."""
    d = doc(db)
    return d if d.get("approved_at") else None


def versions(db: Any) -> list[dict]:
    out = []
    for raw in db.get_prefix(VER).values():
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return sorted(out, key=lambda v: v.get("saved_at", ""), reverse=True)


def _new_version(db: Any, today: date) -> str:
    base = today.isoformat()
    taken = {v.get("version") for v in versions(db)} | {doc(db).get("version")}
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def save_text(j: "Jimmy", by: "Person", text: str) -> tuple[bool, str]:
    """Owners: save new wording. It becomes a new DRAFT version until an owner approves it."""
    t = _norm(text)
    if len(t) < 200:
        return False, "That's too short to be the agreement. Nothing saved."
    if len(t) > TEXT_MAX:
        return False, f"That's longer than {TEXT_MAX:,} characters. Nothing saved."
    cur = doc(j.db)
    if sha(t) == cur.get("sha256"):
        return False, "No changes to save."
    now = j.now()
    d = {"version": _new_version(j.db, local(j.cfg, now).date()), "text": t, "sha256": sha(t), "saved_by": by.name,
         "saved_at": now.isoformat(), "approved_by": "", "approved_at": ""}
    j.db.put(DOC_KEY, json.dumps(d))
    j.db.put(VER + d["version"], json.dumps(d))
    j.db.log("agreement_saved", person=by.name, actor=by.name, version=d["version"], sha256=d["sha256"],
             previous=cur.get("version"))
    return True, (f"Saved as version {d['version']} (a draft). Vendors keep signing the last approved version until "
                  f"an owner approves this one." if approved_ever(j.db) else
                  f"Saved as version {d['version']} (a draft). No vendor gets it until an owner approves it.")


# Marc, Dec 17: vendors never see Glenside's dollars, and one email address everywhere. An agreement saved before
# that keeps its wording (it's a signed document): owners get one button to save the fix as a new draft.
_OLD_COST = re.compile(r"Every day a car sits costs Glenside about \$[\d,]+,")
_OLD_EMAIL = "Questions: email Glenside at info@glensideauto.com."


def suggested(db: Any) -> str | None:
    """The current wording with those two fixes, or None when it doesn't need them."""
    t = doc(db)["text"]
    fixed = _OLD_COST.sub("Every day a car sits costs Glenside money,", t).replace(
        _OLD_EMAIL, "Questions: email Glenside at support@glensideauto.com.")
    return fixed if fixed != t else None


def suggest_card(db: Any, back: str) -> str:
    """Owners: the fix, ready to save as a draft (then Approve)."""
    if suggested(db) is None:
        return ""
    return ("<div class=card style='border-left:4px solid #c62828'><b>Suggested change:</b> the agreement tells vendors "
            "what a sitting car costs Glenside in dollars, or sends questions to info@glensideauto.com. Jimmy's fix says "
            "\"costs Glenside money\" and uses support@glensideauto.com. Saving makes a new draft; it goes to vendors "
            "after you approve it (vendors who signed get one link to sign the new version)."
            "<form method=post action='/dashboard/agreement' style='margin-top:8px'><input type=hidden name=action "
            f"value=suggested><input type=hidden name=back value='{escape(back)}'><button class=sec>Save the fix as a "
            "new draft</button></form></div>")


def approved_ever(db: Any) -> bool:
    return any(v.get("approved_at") for v in versions(db))


def last_approved(db: Any) -> dict | None:
    """The newest approved version (vendors keep getting it while a newer draft waits)."""
    d = doc(db)
    if d.get("approved_at"):
        return d
    for v in versions(db):
        if v.get("approved_at"):
            return v
    return None


def approve(j: "Jimmy", by: "Person") -> tuple[bool, str]:
    d = doc(j.db)
    if d.get("approved_at"):
        return False, f"Version {d['version']} is already approved."
    now = j.now()
    first = not approved_ever(j.db)
    d.update(approved_by=by.name, approved_at=now.isoformat())
    d.pop("default", None)
    j.db.put(DOC_KEY, json.dumps(d))
    j.db.put(VER + d["version"], json.dumps(d))
    j.db.log("agreement_approved", person=by.name, actor=by.name, version=d["version"], sha256=d["sha256"])
    if first:
        return True, (f"Version {d['version']} approved. Vendors added from now on get it automatically. To send it to "
                      f"the vendors already listed, press \"Send to every vendor who hasn't signed\".")
    return True, (f"Version {d['version']} approved. Vendors who signed an older version get one link to sign it "
                  f"again (on the next hourly run).")


def _inline(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(s))


def render(text: str) -> str:
    """The small markdown the agreement uses: ## headings, - bullets, **bold**, blank-line paragraphs."""
    out, items = [], []

    def flush() -> None:
        if items:
            out.append("<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + "</ul>")
            items.clear()
    for block in _norm(text).split("\n\n"):
        for ln in block.split("\n"):
            s = ln.strip()
            if not s:
                continue
            if s.startswith("- "):
                items.append(s[2:])
                continue
            flush()
            if s.startswith("## "):
                out.append(f"<h3>{_inline(s[3:])}</h3>")
            else:
                out.append(f"<p>{_inline(s)}</p>")
        flush()
    return "".join(out)


# ---- signed records -----------------------------------------------------------------------
def _key(prefix: str, name: str) -> str:
    return prefix + name.strip().lower()


def _list(db: Any, prefix: str, name: str) -> list[dict]:
    try:
        return json.loads(db.get(_key(prefix, name)) or "[]")
    except ValueError:
        return []


def _append(db: Any, prefix: str, name: str, entry: dict) -> None:
    h = _list(db, prefix, name)
    h.append(entry)
    db.put(_key(prefix, name), json.dumps(h))


def history(db: Any, name: str) -> list[dict]:
    return _list(db, REC, name)


def last_signed(db: Any, name: str) -> dict | None:
    h = history(db, name)
    return h[-1] if h else None


def signed_version(db: Any, name: str) -> str:
    e = last_signed(db, name)
    return e.get("version", "") if e else ""


def signed_current(db: Any, name: str) -> bool:
    la = last_approved(db)
    return bool(la and signed_version(db, name) == la["version"])


def needs(db: Any, p: "Person") -> bool:
    """True if this vendor should sign: an approved version exists and they haven't signed it."""
    return p.kind == "vendor" and last_approved(db) is not None and not signed_current(db, p.name)


def record(j: "Jimmy", r: dict, p: "Person | None", typed: str, title: str, sig: str, ip: str, ua: str) -> dict:
    """Store a signed agreement for the person on request r (consent.sign calls this)."""
    la = last_approved(j.db)
    assert la is not None
    now = j.now()
    rec = {"type": "signed", "at": now.isoformat(), "typed_name": typed, "title": title, "signature_png": sig,
           "ip": ip[:64], "user_agent": ua[:300], "version": la["version"], "text": la["text"],
           "sha256": la["sha256"], "approved_by": la.get("approved_by", ""), "kind": r.get("kind", ""),
           "email": (p.email if p else "") or "", "token": r.get("token", "")[:6],
           "request": {k: r.get(k, "") for k in ("channel", "to", "sent_by", "sent_at", "viewed_at")}}
    _append(j.db, REC, r["name"], rec)
    j.db.log("agreement_signed", person=r["name"], actor=r["name"], typed_name=typed, title=title, ip=ip[:64],
             version=la["version"], sha256=la["sha256"], drawn=bool(sig), sent_by=r.get("sent_by"))
    return rec


# ---- insurance certificates -----------------------------------------------------------------
def cois(db: Any, name: str) -> list[dict]:
    return _list(db, COI, name)


def parse_expiry(s: str) -> str:
    """'2027-06-30' or '6/30/2027' -> '2027-06-30'; '' if it isn't a date."""
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def add_coi(j: "Jimmy", name: str, blob: bytes, ctype: str, filename: str, expires: str, by: str) -> tuple[bool, str]:
    if not blob:
        return False, "Pick the certificate file (PDF or photo)."
    from . import imagefix
    blob, ctype = imagefix.fix(blob, ctype, filename)  # iPhone HEIC -> JPEG, big photos shrunk
    if len(blob) > COI_MAX:
        return False, "That file is over 10 MB. Send a smaller PDF or photo."
    if not (ctype.startswith("image/") or ctype == "application/pdf"):
        return False, "The certificate must be a PDF or a photo."
    exp = parse_expiry(expires)
    if not exp:
        return False, "Enter the date the insurance expires (on the certificate)."
    digest = hashlib.sha256(blob).hexdigest()
    ext = {"application/pdf": "pdf", "image/png": "png", "image/heic": "heic", "image/webp": "webp"}.get(ctype, "jpg")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "vendor"
    key = f"coi/{slug}/{digest[:16]}.{ext}"
    j.photo_store.put(key, blob, ctype)
    now = j.now()
    _append(j.db, COI, name, {"at": now.isoformat(), "storage_key": key, "content_type": ctype, "size": len(blob),
                              "sha256": digest, "filename": (filename or "")[:120], "expires": exp, "by": by})
    j.db.log("coi_added", person=name, actor=by, expires=exp, sha256=digest, size=len(blob))
    return True, f"Insurance certificate saved (expires {_mdy(exp)})."


def _mdy(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
        return f"{d.month}/{d.day}/{d.year}"
    except ValueError:
        return iso


def coi_due(j: "Jimmy", name: str) -> date | None:
    """Proof of insurance is due 30 days after the vendor first signed the agreement (Marc, Dec 15)."""
    h = history(j.db, name)
    if not h:
        return None
    from . import consent
    first = consent._dt(h[0].get("at", ""))
    return local(j.cfg, first).date() + timedelta(days=COI_DAYS) if first else None


def current_coi(j: "Jimmy", name: str) -> dict | None:
    c = cois(j.db, name)
    return max(c, key=lambda e: e.get("expires", "")) if c else None


def coi_status(j: "Jimmy", name: str) -> tuple[str, str]:
    """(words, color): green on file, amber due soon or expiring within 30 days, red expired or past the
    30-day deadline, gray nothing asked yet (agreement not signed)."""
    today = local(j.cfg, j.now()).date()
    latest = current_coi(j, name)
    if latest is None:
        due = coi_due(j, name)
        if due is None:
            return "No insurance certificate", "gray"
        if today > due:
            return f"Insurance overdue (was due {_mdy(due.isoformat())})", "red"
        return f"Insurance due by {_mdy(due.isoformat())}", "amber"
    exp = date.fromisoformat(latest["expires"])
    if exp < today:
        return f"Insurance expired {_mdy(latest['expires'])}", "red"
    if exp - today <= COI_SOON:
        return f"Insurance expires {_mdy(latest['expires'])}", "amber"
    return f"Insurance on file, expires {_mdy(latest['expires'])}", "green"


def coi_reminder_due(j: "Jimmy", name: str) -> str:
    """Which reminder (if any) this vendor should get today: 'due7', 'due14', 'due21', 'due28', 'overdue',
    'expiring' (30 days before), 'expired'. Each one is sent once."""
    today = local(j.cfg, j.now()).date()
    latest = current_coi(j, name)
    if latest is None:
        due = coi_due(j, name)
        if due is None:
            return ""
        day = COI_DAYS - (due - today).days  # days since signing
        for d in reversed(COI_REMIND_DAYS):
            if day >= d:
                return "overdue" if d > COI_DAYS else f"due{d}"
        return ""
    exp = date.fromisoformat(latest["expires"])
    if exp < today:
        return "expired:" + latest["expires"]
    if exp - today <= COI_SOON:
        return "expiring:" + latest["expires"]
    return ""


def coi_text(j: "Jimmy", p: "Person", kind: str, link: str) -> tuple[str, str, str]:
    """(sms body, email subject, email body) for an insurance reminder."""
    due = coi_due(j, p.name)
    latest = current_coi(j, p.name)
    if kind.startswith("expiring"):
        what = f"your certificate of insurance on file expires {_mdy(latest['expires'])}. Please send the renewed one"
    elif kind.startswith("expired"):
        what = f"your certificate of insurance expired {_mdy(latest['expires'])}. Please send the current one"
    elif kind == "overdue":
        what = f"we still need your certificate of insurance (it was due {_mdy(due.isoformat())}). Please send it"
    else:
        what = ("please send your certificate of insurance" + (f" by {_mdy(due.isoformat())}" if due else ""))
    sms = f"Glenside Auto Sales: Hi {p.name}, {what}: upload a PDF or photo at {link} Reply STOP to opt out."
    subj = "Glenside Auto Sales: certificate of insurance"
    body = (f"Hi {p.name},\n\nUnder our vendor agreement, {what}. It must cover Glenside's cars while they're in your "
            f"care (garagekeepers and general liability).\n\nUpload a PDF or photo on your Jimmy page:\n{link}\n\n"
            f"Or reply to this email with it attached.\n\nGlenside Auto Sales · support@glensideauto.com")
    return sms, subj, body


def coi_reminders(j: "Jimmy", snap: "Snapshot") -> int:
    """Hourly: insurance reminders on days 7, 14, 21 and 28 after signing, once when overdue, 30 days before
    the certificate expires, and once when it expires. Email first, else text in Jimmy's texting hours.
    Only when Jimmy is live (read-only mode holds them); test mode sends to the test phone/email."""
    from . import todo
    if j.cfg.read_only:
        return 0
    sent_log = json.loads(j.db.get(COI_SENT) or "{}")
    n = 0
    for p in _active_vendors(snap):
        kind = coi_reminder_due(j, p.name)
        key = f"{p.name.strip().lower()}|{kind}"
        if not kind or key in sent_log:
            continue
        link = todo.page_link(j.cfg, p.name, j.db)
        sms, subj, body = coi_text(j, p, kind, link)
        if not ((p.email or "").strip() or p.mobile):
            continue
        try:  # email first (prefer), else a text; queued outside texting hours; STOP and opt-in respected
            ok = j._send(p, body if (p.email or "").strip() else sms, kind="coi_reminder", prefer="email",
                         subject=subj)
        except Exception as e:  # noqa: BLE001
            j.db.log("coi_reminder_failed", person=p.name, kind=kind, error=str(e)[:300])
            continue
        if ok:
            sent_log[key] = j.now().isoformat()
            j.db.put(COI_SENT, json.dumps(sent_log))
            j.db.log("coi_reminder_sent", person=p.name, kind=kind)
            n += 1
    return n


def todo_card(j: "Jimmy", p: "Person", base: str) -> str:
    """The insurance box on a vendor's to-do page: always there until a current certificate is on file."""
    if p.kind != "vendor" or (coi_due(j, p.name) is None and not cois(j.db, p.name)):
        return ""
    s, col = coi_status(j, p.name)
    if col == "green":
        return ""
    from .consent import COLORS
    bg, fg = COLORS[col]
    return (f"<div class=card style='background:{bg};color:{fg};border-radius:10px;padding:12px;margin:10px 0'>"
            f"<b>{escape(s)}.</b> Under Glenside's vendor agreement your insurance must cover our cars while they're in "
            f"your care. Upload your certificate of insurance (PDF or photo):"
            f"<form method=post action='{escape(base)}/insurance' enctype='multipart/form-data' style='margin-top:8px'>"
            f"<input type=file name=coi accept='application/pdf,image/*' required><br><label>Expires on "
            f"<input type=date name=coi_expires required></label> <button>Upload</button></form></div>")


# ---- status and badges ----------------------------------------------------------------------
def _reqs(j: "Jimmy", name: str) -> list[dict]:
    from . import consent
    return [r for r in consent.requests_for(j.db, name) if "agreement" in (r.get("parts") or [])]


def pending(j: "Jimmy", name: str, version: str) -> dict | None:
    """An unexpired, unsigned link for this version, if one is out."""
    from . import consent
    for r in reversed(_reqs(j, name)):
        exp = consent._dt(r.get("expires", ""))
        if (r.get("status") == "sent" and r.get("agreement_version") == version and not r.get("used_at")
                and exp and j.now() <= exp):
            return r
    return None


def status(j: "Jimmy", p: "Person | str") -> tuple[str, str]:
    """(short status, color) for a vendor's agreement."""
    from . import consent
    name = p if isinstance(p, str) else p.name
    la = last_approved(j.db)
    e = last_signed(j.db, name)
    if la is None:
        return ("Signed " + fmt_time(j.cfg, consent._dt(e["at"])), "green") if e else ("Agreement not approved yet", "gray")
    if e and e.get("version") == la["version"]:
        return f"Signed {fmt_time(j.cfg, consent._dt(e['at']))} (version {e['version']})", "green"
    r = pending(j, name, la["version"])
    if r:
        how = "texted" if r.get("channel") == "sms" else "emailed"
        seen = " · opened" if r.get("viewed_at") else ""
        return f"Link {how} {fmt_time(j.cfg, consent._dt(r['sent_at']))}{seen} · not signed", "amber"
    if e:
        return f"Signed older version {e.get('version', '')}: needs version {la['version']}", "amber"
    rs = _reqs(j, name)
    if rs and rs[-1].get("status") == "sent":
        return "Link expired · not signed", "amber"
    return "Not sent", "gray"


def _pill(col: str, words: str, title: str) -> str:
    from .consent import COLORS
    bg, fg = COLORS[col]
    return (f"<span class='abadge a-{col}' title='{escape(title)}' style='display:inline-block;background:{bg};"
            f"color:{fg};border-radius:12px;padding:2px 9px;font-size:12px;font-weight:600;white-space:nowrap'>"
            f"{escape(words)}</span>")


def badge(j: "Jimmy", p: "Person | str", short: bool = False) -> str:
    s, col = status(j, p)
    word = {"green": "✓ Agreement signed", "amber": "Agreement pending", "gray": "Agreement not sent",
            "red": "Agreement"}[col]
    if col == "gray" and s.startswith("Agreement not approved"):
        word = "Agreement draft"
    return _pill(col, word if short else s, f"Vendor agreement: {s}")


def coi_badge(j: "Jimmy", name: str, short: bool = False) -> str:
    s, col = coi_status(j, name)
    word = {"green": "✓ Insurance", "amber": "Insurance expiring", "red": "✕ Insurance expired",
            "gray": "No insurance cert"}[col]
    return _pill(col, word if short else s, f"Certificate of insurance: {s}")


# ---- sending -------------------------------------------------------------------------------
def parts_for(j: "Jimmy", p: "Person", consent_wanted: bool) -> list[str]:
    """What a link to this person should ask for. Vendors also get the agreement when one is approved
    and they haven't signed it."""
    from . import consent
    parts = []
    if consent_wanted or (p.kind == "vendor" and not consent.signed(j.db, p.name)):
        parts.append("consent")
    if needs(j.db, p):
        parts.append("agreement")
    return parts or ["consent"]


def _active_vendors(snap: "Snapshot") -> list["Person"]:
    return [p for p in snap.vendors if p.contact_status != "Inactive"]


def send(j: "Jimmy", snap: "Snapshot", sender: "Person", sender_role: str, name: str, channel: str) -> tuple[bool, str]:
    """Owners and managers: send one vendor a link to sign the agreement (and text consent if not signed)."""
    from . import consent
    if not consent.can_send(sender_role):
        raise PermissionError("owners and managers only")
    p = snap.person(name)
    if p is None or p.kind != "vendor":
        return False, f"No vendor named {name}."
    if last_approved(j.db) is None:
        return False, "The agreement isn't approved yet. An owner approves the wording first (Edit the wording)."
    if signed_current(j.db, p.name):
        return False, f"{p.name} already signed this version."
    to, why = consent._check(j, p, channel)
    if why:
        return False, why
    return consent._deliver(j, p, channel, to, sender.name, parts=parts_for(j, p, False))


def _pick(j: "Jimmy", p: "Person") -> tuple[str, str]:
    from . import consent
    channel = "email" if (p.email or "").strip() else "sms" if p.mobile else ""
    if not channel:
        return "", "no address"
    to, why = consent._check(j, p, channel)
    return (channel + "|" + to, "") if not why else ("", why)


def send_all(j: "Jimmy", snap: "Snapshot", by: "Person", by_role: str) -> tuple[bool, str]:
    """Owners: one link to every active vendor who hasn't signed the current version and has no link out."""
    from . import consent
    if (by_role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    la = last_approved(j.db)
    if la is None:
        return False, "Approve the agreement wording first."
    sent, waiting, none_ = 0, [], []
    for p in _active_vendors(snap):
        if signed_current(j.db, p.name) or pending(j, p.name, la["version"]):
            continue
        pick, why = _pick(j, p)
        if not pick:
            (none_ if why == "no address" else waiting).append(p.name)
            continue
        channel, to = pick.split("|", 1)
        ok, _m = consent._deliver(j, p, channel, to, by.name, parts=parts_for(j, p, False))
        sent += ok
    j.db.log("agreement_send_all", person=by.name, actor=by.name, sent=sent, waiting=waiting, no_address=none_)
    msg = f"Jimmy sent {sent} agreement link{'' if sent == 1 else 's'}."
    if waiting:
        msg += f" Not sent now (texting hours or limits): {', '.join(waiting[:8])}."
    if none_:
        msg += f" No mobile or email for: {', '.join(none_[:8])}."
    return True, msg


def auto_on(db: Any) -> bool:
    return db.get(AUTO_KEY) != "0"


def set_auto(j: "Jimmy", by: "Person", on: bool) -> str:
    j.db.put(AUTO_KEY, "1" if on else "0")
    j.db.log("agreement_auto_changed", person=by.name, actor=by.name, on=on)
    return ("Jimmy sends the agreement to new vendors, and to vendors who need to sign a new version." if on
            else "Automatic agreement links are off: use the buttons on Vendor agreement.")


def _seen(db: Any) -> set[str] | None:
    raw = db.get(SEEN)
    if raw is None:
        return None
    try:
        return set(json.loads(raw))
    except ValueError:
        return set()


def auto_send(j: "Jimmy", snap: "Snapshot") -> int:
    """Hourly: one link to each vendor added since the agreement was first approved, and to each vendor who
    signed an older version. One automatic link per vendor per version. Held in test mode."""
    from . import consent
    la = last_approved(j.db)
    vendors = _active_vendors(snap)
    if la is None or not auto_on(j.db) or not vendors:
        return 0
    seen = _seen(j.db)
    if seen is None:  # first run after the first approval: vendors listed now get theirs from the owner button
        j.db.put(SEEN, json.dumps(sorted(p.name.strip().lower() for p in vendors)))
        j.db.log("agreement_auto_baseline", vendors=len(vendors))
        seen = {p.name.strip().lower() for p in vendors}
    todo = []
    for p in vendors:
        if signed_current(j.db, p.name) or pending(j, p.name, la["version"]):
            continue
        if any(r.get("auto") and r.get("agreement_version") == la["version"] for r in _reqs(j, p.name)):
            continue  # one automatic link per version
        if last_signed(j.db, p.name) or p.name.strip().lower() not in seen:
            todo.append(p)
    if not todo:
        return 0
    if j.cfg.test_mode:
        j.db.log("agreement_auto_held", vendors=[p.name for p in todo][:50], reason="test mode")
        return 0
    sent = 0
    for p in todo[:AUTO_PER_RUN]:
        pick, _why = _pick(j, p)
        if not pick:
            continue  # outside texting hours or no address yet: the next run tries again
        channel, to = pick.split("|", 1)
        ok, _m = consent._deliver(j, p, channel, to, AUTO_BY, auto=True, parts=parts_for(j, p, False))
        sent += ok
    return sent


# ---- the signing page section (consent.page draws it) ------------------------------------------
AGREE_CSS = (".agr{max-height:420px;overflow:auto;border:1px solid #ddd;border-radius:8px;padding:4px 12px;"
             "background:#fafafa}.agr h3{font-size:16px;margin:14px 0 6px}.agr p,.agr li{font-size:15px;line-height:1.45}"
             ".agr ul{padding-left:20px;margin:0 0 10px}input[type=date],input[type=file]{font-size:16px;margin:4px 0}")


def page_section(j: "Jimmy", r: dict) -> str:
    la = last_approved(j.db)
    assert la is not None
    return (f"<div class='card terms'><h2 style='margin-top:0;font-size:18px'>Vendor agreement</h2>"
            f"<p class=sm>Between {LEGAL_NAME} and <b>{escape(r['name'])}</b> · version {escape(la['version'])}"
            f" · scroll to read it all</p><div class=agr>{render(la['text'])}</div>"
            f"<p class=sm><a href='/c/{escape(r['token'])}/agreement' target=_blank rel=noopener>Open the agreement "
            f"full screen</a> (to print or save)</p></div>")


def form_fields() -> str:
    return ("<label for=ttl>Your title <span class=sm>(for example Owner, Manager)</span></label>"
            "<input id=ttl type=text name=title maxlength=60 autocomplete=organization-title>"
            "<label>Certificate of insurance <span class=sm>(PDF or photo; you can also email it later)</span></label>"
            "<input type=file name=coi accept='application/pdf,image/*'>"
            "<label for=cx>Insurance expires on</label><input id=cx type=date name=coi_expires>")


def full_page(j: "Jimmy", token: str) -> str:
    """The agreement full screen (to read, print or save). After signing, the exact version they signed."""
    from . import consent
    r = consent.get_request(j.db, token)
    if r is None or "agreement" not in (r.get("parts") or []):
        return consent._gone(j, None, "missing")
    mine = [e for e in history(j.db, r["name"]) if e.get("token") == token[:6]]
    if mine:
        e = mine[-1]
        ver, text = e["version"], e["text"]
        note = f" · signed {fmt_time(j.cfg, consent._dt(e['at']))} Eastern by {e.get('typed_name', '')}"
    else:
        la = last_approved(j.db)
        if la is None or consent._state(j, r):
            return consent._gone(j, None, "missing")
        ver, text, note = la["version"], la["text"], ""
    return consent._shell("Vendor agreement", f"<style>{AGREE_CSS}.agr{{max-height:none}}</style><div class='card terms'>"
                          f"<h2 style='margin-top:0'>{LEGAL_NAME} vendor agreement</h2><p class=sm>Version "
                          f"{escape(ver)} · {escape(r['name'])}{escape(note)}</p><div class=agr>{render(text)}</div></div>",
                          sub="Vendor agreement")


# ---- dashboard -------------------------------------------------------------------------------
def _btn(action: str, who: str, channel: str, label: str, back: str = "") -> str:
    return (f"<form method=post action='/dashboard/agreement' style='display:inline'><input type=hidden name=action "
            f"value={action}><input type=hidden name=who value='{escape(who)}'><input type=hidden name=channel "
            f"value={channel}>" + (f"<input type=hidden name=back value='{escape(back)}'>" if back else "")
            + f"<button class=sec>{escape(label)}</button></form>")


def welcome_cell(j: "Jimmy", p: "Person") -> str:
    """Vendors already on the list never got the automatic welcome (Dec 17: Connor invites them one by one):
    when it went out, and a Send/Resend welcome button (owners and managers)."""
    from . import welcome
    h = welcome.history(j.db, p.name)
    when = ""
    if h:
        from . import consent
        t = consent._dt(h[-1].get("sent_at", ""))
        when = "Sent " + (fmt_time(j.cfg, t) if t else "") + (" (test mode)" if h[-1].get("test_mode") else "")
    if not (p.email or "").strip():
        return f"<small>{escape(when) + '<br>' if when else ''}add an email to send it</small>"
    return ((f"<small>{escape(when)}</small><br>" if when else "")
            + _btn("welcome", p.name, "email", "Resend welcome" if h else "Send welcome"))


def _flash(flash: str, bad: bool) -> str:
    return f"<p class='flash{' bad' if bad else ''}'>{escape(flash)}</p>" if flash else ""


def list_page(j: "Jimmy", snap: "Snapshot", u_owner: bool, flash: str = "", bad: bool = False) -> str:
    from . import consent, vendorview
    from .dashboard import page as dpage
    d, la = doc(j.db), last_approved(j.db)
    vendors = _active_vendors(snap)
    order = {"gray": 0, "amber": 1, "red": 2, "green": 3}
    st = {p.name: status(j, p) for p in vendors}
    vendors.sort(key=lambda p: (order[st[p.name][1]], p.name.lower()))
    n_signed = sum(1 for p in vendors if st[p.name][1] == "green" and signed_current(j.db, p.name))
    rows = []
    for p in vendors:
        acts = ""
        if la is not None and not signed_current(j.db, p.name):
            asked = bool(_reqs(j, p.name))
            if p.mobile:
                acts += _btn("send", p.name, "sms", "Resend by text" if asked else "Text the link")
            if p.email:
                acts += _btn("send", p.name, "email", "Resend by email" if asked else "Email the link")
            acts = acts or "<small>add a mobile or email</small>"
        rows.append(f"<tr><td><a href='/dashboard/agreement/view?who={quote(p.name)}'>{escape(p.name)}</a>"
                    f"<div style='margin-top:4px'>{vendorview.link(p)}</div></td>"
                    f"<td>{badge(j, p)}</td><td>{coi_badge(j, p.name)}</td><td>{consent.badge(j, p, short=True)}</td>"
                    f"<td class=cx>{welcome_cell(j, p)}</td><td class=cx>{acts}</td></tr>")
    if la is None:
        state = ("<p class=bad style='padding:10px;border-radius:8px'><b>Not approved yet.</b> No vendor gets a link "
                 "until an owner reads the wording and presses \"Approve this version\".</p>")
    elif not d.get("approved_at"):
        state = (f"<p>Vendors sign <b>version {escape(la['version'])}</b> (approved by {escape(la.get('approved_by', ''))})."
                 f" A newer draft, version {escape(d['version'])}, waits for an owner's approval.</p>")
    else:
        state = (f"<p>Vendors sign <b>version {escape(la['version'])}</b>, approved by {escape(la.get('approved_by', ''))} "
                 f"{escape(fmt_time(j.cfg, consent._dt(la.get('approved_at', ''))))}.</p>")
    auto = ""
    if la is not None:
        auto = ("<p><b>Automatic:</b> new vendors get one link (email first, else one text in texting hours), and vendors "
                "who signed an older version get one link to sign the new one."
                + (" <i>Held while test mode is on.</i>" if j.cfg.test_mode else "") + "</p>" if auto_on(j.db)
                else "<p><b>Automatic links are off.</b></p>")
    owner_bits = ""
    if u_owner:
        owner_bits = "<p><a class=btn href='/dashboard/agreement/edit' style='text-decoration:none;display:inline-block'>" \
                     + ("Read and approve the wording" if la is None else "Edit the wording") + "</a> "
        if la is not None:
            if any(st[p.name][1] != "green" for p in vendors):
                owner_bits += ("<form method=post action='/dashboard/agreement' style='display:inline'><input type=hidden "
                               "name=action value=send_all><button class=sec>Send to every vendor who hasn't signed"
                               "</button></form> ")
            owner_bits += (f"<form method=post action='/dashboard/agreement' style='display:inline'><input type=hidden "
                           f"name=action value=auto><input type=hidden name=on value='{0 if auto_on(j.db) else 1}'>"
                           f"<button class=sec>{'Turn automatic links off' if auto_on(j.db) else 'Turn automatic links on'}"
                           f"</button></form>")
        owner_bits += "</p>"
    invite = ("<p><b>Invite a vendor:</b> press <b>Send welcome</b> on their row. One email with their work page, "
              "the vendor training video" + (", and one link to sign the agreement and text consent." if la is not None
                                             else ". <span class=bad style='padding:2px 6px;border-radius:6px'>The agreement "
                                             "isn't approved yet, so the welcome carries the text consent link only.</span>")
              + (" <i>Test mode is on: vendors not on the pilot list won't get it.</i>" if j.cfg.test_mode else "")
              + "</p>")
    body = (f"<style>{consent.LIST_CSS}</style>{_flash(flash, bad)}<div class=card><b>{n_signed} of {len(vendors)}</b> "
            f"vendors signed the current agreement. One private link asks a vendor to sign the agreement, their text "
            f"consent (if not signed yet, and optional) and to upload their certificate of insurance.{state}{auto}{invite}"
            f"{owner_bits}</div><div class=tw><table class=cx><tr><th>Vendor</th><th>Agreement</th><th>Insurance</th>"
            f"<th>Text consent</th><th>Welcome</th><th></th></tr>{''.join(rows) or '<tr><td colspan=6>No vendors yet.</td></tr>'}"
            f"</table></div><p><a href='/dashboard/agreement.csv'>Download all signed agreements (CSV)</a></p>")
    return dpage("Vendor agreement", "Glenside Auto Sales · signed vendor agreements and insurance", body)


def edit_page(j: "Jimmy", flash: str = "", bad: bool = False) -> str:
    from . import consent
    from .dashboard import page as dpage
    d = doc(j.db)
    if d.get("approved_at"):
        st = (f"Version {escape(d['version'])} · <b>approved</b> by {escape(d.get('approved_by', ''))} "
              f"{escape(fmt_time(j.cfg, consent._dt(d['approved_at'])))}")
        appr = ""
    else:
        st = (f"Version {escape(d['version'])} · <b>draft, not approved</b>"
              + (f" · saved by {escape(d['saved_by'])}" if d.get("saved_by") else " · Jimmy's starting draft"))
        appr = ("<form method=post action='/dashboard/agreement'><input type=hidden name=action value=approve>"
                "<input type=hidden name=back value='/dashboard/agreement/edit'><button>Approve this version</button>"
                "<span class=sm> Vendors start getting this exact wording. Have your attorney read it first.</span></form>")
    vs = versions(j.db)
    vrows = "".join(f"<tr><td>{escape(v['version'])}</td><td>{escape(v.get('saved_by', ''))}</td><td>"
                    f"{escape(v.get('approved_by', '')) or '-'}</td><td><code>{escape(v.get('sha256', '')[:12])}</code></td>"
                    f"</tr>" for v in vs)
    body = (f"<style>{AGREE_CSS}.edt textarea{{width:100%;min-height:480px;font:14px/1.45 ui-monospace,monospace;"
            f"box-sizing:border-box;padding:10px}}</style>{_flash(flash, bad)}{suggest_card(j.db, '/dashboard/agreement/edit')}"
            f"<div class=card><p>{st}</p>{appr}</div>"
            f"<div class=card><h3 style='margin-top:0'>What vendors see</h3><div class=agr>{render(d['text'])}</div></div>"
            f"<form class='card edt' method=post action='/dashboard/agreement'><h3 style='margin-top:0'>Edit the wording</h3>"
            f"<p class=sm>## starts a heading, - starts a bullet, **words** are bold, a blank line starts a new paragraph. "
            f"Saving makes a new draft version; vendors who signed keep their copy, and after you approve the new "
            f"version each of them gets a link to sign it.</p><input type=hidden name=action value=save_text>"
            f"<textarea name=text>{escape(d['text'])}</textarea><p><button>Save as a new version</button></p></form>"
            + (f"<div class=card><h3 style='margin-top:0'>Versions</h3><table><tr><th>Version</th><th>Saved by</th>"
               f"<th>Approved by</th><th>SHA-256</th></tr>{vrows}</table></div>" if vs else "")
            + "<p><a href='/dashboard/settings/vendors'>Settings &gt; Vendors</a> · "
              "<a href='/dashboard/agreement'>Vendor agreement list</a></p>")
    return dpage("Vendor agreement wording", "Owners only · every save is a new version", body)


def view_page(j: "Jimmy", snap: "Snapshot", name: str, flash: str = "", bad: bool = False) -> str:
    from . import consent, vendorview
    from .dashboard import page as dpage
    p = snap.person(name)
    if p is None or p.kind != "vendor":
        return dpage("Vendor agreement", "", f"<p>No vendor named {escape(name)}.</p>")
    back = f"/dashboard/agreement/view?who={quote(p.name)}"
    acts = ""
    if last_approved(j.db) is not None and not signed_current(j.db, p.name):
        acts = (_btn("send", p.name, "sms", "Text the link", back) if p.mobile else "") + \
               (_btn("send", p.name, "email", "Email the link", back) if p.email else "")
    out = [f"<style>{consent.LIST_CSS}{AGREE_CSS}</style>{_flash(flash, bad)}<div class=card><b>{escape(p.name)}</b> · "
           f"Vendor · {escape(consent._pretty(p.mobile)) or 'no mobile'}{' · ' + escape(p.email) if p.email else ''}"
           f"<br>{badge(j, p)} {coi_badge(j, p.name)} {consent.badge(j, p, short=True)}"
           f"<div style='margin-top:8px' class=cx>{acts} {vendorview.link(p)}</div></div>"]
    certs = cois(j.db, p.name)
    crow = "".join(f"<tr><td>{escape(_mdy(c['expires']))}</td><td>{escape(fmt_time(j.cfg, consent._dt(c['at'])))}</td>"
                   f"<td>{escape(c.get('by', ''))}</td><td><a href='/dashboard/agreement/coi?who={quote(p.name)}&n={i}' "
                   f"target=_blank>{escape(c.get('filename') or 'certificate')}</a></td></tr>"
                   for i, c in reversed(list(enumerate(certs))))
    out.append(f"<div class=card><h3 style='margin-top:0'>Certificate of insurance</h3>"
               + (f"<table><tr><th>Expires</th><th>Added (Eastern)</th><th>By</th><th>File</th></tr>{crow}</table>"
                  if certs else "<p>None on file yet.</p>")
               + f"<form method=post action='/dashboard/agreement' enctype='multipart/form-data' style='margin-top:8px'>"
               f"<input type=hidden name=action value=coi><input type=hidden name=who value='{escape(p.name)}'>"
               f"<input type=hidden name=back value='{escape(back)}'><b>Add one</b> (came by email or paper): "
               f"<input type=file name=coi accept='application/pdf,image/*' required> expires "
               f"<input type=date name=coi_expires required> <button class=sec>Save</button></form></div>")
    for e in reversed(history(j.db, p.name)):
        rq = e.get("request") or {}
        sent = consent._dt(rq.get("sent_at", ""))
        rows = [("Signed", f"{fmt_time(j.cfg, consent._dt(e['at']))} Eastern ({e.get('at', '')} UTC)"),
                ("Typed name", e.get("typed_name", "")), ("Title", e.get("title", "")),
                ("Agreement version", e.get("version", "")), ("Wording SHA-256", e.get("sha256", "")),
                ("Version approved by", e.get("approved_by", "")), ("IP address", e.get("ip", "")),
                ("Browser", e.get("user_agent", "")),
                ("Link sent", f"{fmt_time(j.cfg, sent) if sent else ''} by {rq.get('sent_by', '')} "
                              f"({'text' if rq.get('channel') == 'sms' else 'email'} to {rq.get('to', '')})")]
        sig = e.get("signature_png", "")
        out.append("<div class=card><h3 style='margin-top:0'>Signed vendor agreement</h3><table class=kv>"
                   + "".join(f"<tr><td>{escape(k)}</td><td>{escape(str(v))}</td></tr>" for k, v in rows) + "</table>"
                   + (f"<p><b>Signature</b><br><img class=sigimg alt='Signature' src='{escape(sig)}'></p>" if sig
                      else "<p class=muted>No drawn signature: the typed name is the signature.</p>")
                   + f"<details><summary>Agreement they signed</summary><div class=agr>{render(e.get('text', ''))}"
                     f"</div></details></div>")
    rs = _reqs(j, p.name)
    if rs:
        out.append("<h3>Links sent</h3><div class=tw><table><tr><th>Sent (Eastern)</th><th>How</th><th>By</th>"
                   "<th>Version</th><th>Result</th></tr>" + "".join(
                       f"<tr><td>{escape(fmt_time(j.cfg, consent._dt(r['sent_at'])))}</td>"
                       f"<td>{'Text' if r['channel'] == 'sms' else 'Email'} to {escape(r.get('to', ''))}</td>"
                       f"<td>{escape(r.get('sent_by', ''))}</td><td>{escape(r.get('agreement_version', ''))}</td>"
                       f"<td>{escape(r.get('status', ''))}</td></tr>" for r in reversed(rs)) + "</table></div>")
    out.append(f"<p><a href='/dashboard/consent/view?who={quote(p.name)}'>Text consent record</a> · "
               f"<a href='/dashboard/agreement'>All vendor agreements</a></p>")
    return dpage(f"Vendor agreement: {p.name}", "Glenside Auto Sales · signed record, kept by Jimmy", "".join(out))


def csv_export(j: "Jimmy", snap: "Snapshot") -> str:
    from . import consent
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Vendor", "When (Eastern)", "When (UTC)", "Typed name", "Title", "Version", "Wording SHA-256", "IP",
                "Browser", "Link sent by", "Link sent via", "Insurance expires"])
    for raw_key, raw in sorted(j.db.get_prefix(REC).items()):
        try:
            h = json.loads(raw)
        except ValueError:
            continue
        name = raw_key[len(REC):]
        p = snap.person(name)
        shown = p.name if p else name.title()
        certs = cois(j.db, shown)
        exp = max((c["expires"] for c in certs), default="")
        for e in h:
            rq = e.get("request") or {}
            at = consent._dt(e.get("at", ""))
            w.writerow([shown, local(j.cfg, at).strftime("%Y-%m-%d %I:%M %p") if at else "", e.get("at", ""),
                        e.get("typed_name", ""), e.get("title", ""), e.get("version", ""), e.get("sha256", ""),
                        e.get("ip", ""), e.get("user_agent", ""), rq.get("sent_by", ""), rq.get("channel", ""), exp])
    return buf.getvalue()


def counts(j: "Jimmy", snap: "Snapshot") -> tuple[int, int]:
    vs = _active_vendors(snap)
    return sum(1 for p in vs if signed_current(j.db, p.name)), len(vs)


# ---- routes ---------------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any, go: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from . import consent
    from .dashboard import _vid, adapt

    def sender(req: Request):
        snap, u = need(req)
        if not consent.can_send(u.role):
            raise HTTPException(404)
        return snap, u

    @app.get("/c/{token}/agreement", response_class=HTMLResponse)
    def agreement_full(token: str) -> str:
        return full_page(j, token)

    @app.get("/dashboard/agreement", response_class=HTMLResponse)
    def agreement_list(req: Request, msg: str = "", bad: int = 0) -> str:
        snap, u = sender(req)
        return adapt(j, _vid(list_page(j, snap, u.owner, msg, bool(bad)), 'agreementpage'), u, "/agreement")

    @app.get("/dashboard/agreement/edit", response_class=HTMLResponse)
    def agreement_edit(req: Request, msg: str = "", bad: int = 0) -> str:
        _snap, u = sender(req)
        if not u.owner:
            raise HTTPException(404)
        return adapt(j, edit_page(j, msg, bool(bad)), u, "/agreement")

    @app.get("/dashboard/agreement/view", response_class=HTMLResponse)
    def agreement_view(req: Request, who: str = "", msg: str = "", bad: int = 0) -> str:
        snap, u = sender(req)
        return adapt(j, view_page(j, snap, who, msg, bool(bad)), u, "/agreement")

    @app.get("/dashboard/agreement/coi")
    def agreement_coi(req: Request, who: str = "", n: int = -1) -> Response:
        _snap, u = sender(req)
        certs = cois(j.db, who)
        if not 0 <= n < len(certs):
            raise HTTPException(404)
        c = certs[n]
        j.db.log("coi_viewed", person=who, actor=u.name)
        return Response(j.photo_store.get(c["storage_key"]), media_type=c["content_type"])

    @app.get("/dashboard/agreement.csv")
    def agreement_csv(req: Request) -> Response:
        snap, u = sender(req)
        j.db.log("agreement_export", person=u.name, actor=u.name)
        return Response(csv_export(j, snap), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=vendor-agreements.csv"})

    @app.post("/dashboard/agreement")
    async def agreement_post(req: Request) -> Response:
        snap, u = sender(req)
        data = await req.form()
        form = {k: str(v) for k, v in data.items() if not hasattr(v, "read")}
        act = form.get("action", "")
        back = form.get("back", "")
        back = back if back.startswith("/dashboard/agreement") and "//" not in back else "/dashboard/agreement"
        owner_only = ("save_text", "approve", "auto", "send_all", "suggested")
        if act in owner_only and not u.owner:
            raise HTTPException(404)
        if act == "send":
            ok, msg = send(j, snap, u.person, u.role, form.get("who", ""), form.get("channel", ""))
        elif act == "welcome":  # one vendor's welcome: work page, training video, agreement + consent link
            from . import welcome
            p = snap.person(form.get("who", ""))
            if p is None or p.kind != "vendor":
                raise HTTPException(404)
            ok, msg = welcome.send(j, snap, p, u.name, added=False)
        elif act == "send_all":
            ok, msg = send_all(j, snap, u.person, u.role)
        elif act == "auto":
            ok, msg = True, set_auto(j, u.person, form.get("on") == "1")
        elif act == "save_text":
            ok, msg = save_text(j, u.person, data.get("text", "") if isinstance(data.get("text"), str) else "")
            back = "/dashboard/agreement/edit"
        elif act == "suggested":
            fixed = suggested(j.db)
            ok, msg = save_text(j, u.person, fixed) if fixed else (False, "Nothing to change.")
            back = "/dashboard/agreement/edit"
        elif act == "approve":
            ok, msg = approve(j, u.person)
            back = "/dashboard/agreement/edit" if not ok else "/dashboard/agreement"
        elif act == "coi":
            p = snap.person(form.get("who", ""))
            if p is None or p.kind != "vendor":
                raise HTTPException(404)
            f = data.get("coi")
            blob = await f.read() if hasattr(f, "read") else b""
            ok, msg = add_coi(j, p.name, blob, getattr(f, "content_type", "") or "", getattr(f, "filename", "") or "",
                              form.get("coi_expires", ""), u.name)
        else:
            raise HTTPException(400)
        return go(back + ("" if ok else ("&" if "?" in back else "?") + "bad=1"), msg)
