"""Signed text consent (Marc, Dec 14: "the text consent should be a text link from the
platform to a hosted page they sign and it's kept on their profile". Pilot task:
collect signed text consents from each pilot vendor and staff member; owner: Connor).

How it works
  * On Settings > Text consent (or a person's card on People), an owner or manager
    presses "Text the link" or "Email the link". Jimmy sends ONE message with a private
    link: /c/<token>. The token is random, works for 14 days, and is for one person.
  * The link opens a hosted page with Glenside's consent wording (CONSENT_VERSION),
    the person's name and masked mobile. They type their full name, sign with a finger
    or mouse (optional: the typed name is their signature) and tick "I agree".
  * Jimmy keeps the signed record in its own database, forever, with: typed name,
    drawn signature (PNG), time (UTC, shown in Eastern), IP address, browser, the exact
    wording they saw and its SHA-256, the consent version, the phone and email it
    covers, and who sent the link, when and how. Nothing is overwritten: signing again
    or withdrawing adds a new entry.
  * A signed consent sets Text Opt-in = Yes for that person. Jimmy lays it over the
    Jimmy Lists sheet every time it reads it (apply(), like teamedits), so it works in
    read-only mode too; once Jimmy is live it also writes Yes to the sheet's Text Opt-In.
    A withdrawal sets Text Opt-in = No. STOP by text still wins over everything.

Compliance calls (state them to Marc):
  * The request text goes out before consent exists, so it is a single, one-off,
    person-initiated transactional message: business name, why, the link, "Msg & data
    rates may apply", HELP and STOP. No reminders by text: Jimmy never re-sends on its own.
  * Text limits: one consent text per person per 24 hours, at most 3 unsigned consent
    texts per person in 30 days, and only 8 AM to 8 PM Eastern, Monday to Saturday.
    Email has no hour limit.
  * Never texted to a number that replied STOP (the Outbox refuses it): use email.
  * Read-only mode: consent links still send (an owner or manager pressed the button
    for one person, and it changes nothing in Kintone) and people can still sign.
    Test mode and the pilot allow-list still apply to the text.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import secrets
from datetime import datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request

from .util import AVATAR, FOOTER, fmt_time, local, norm_phone

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

CONSENT_VERSION = "2026-12-14"
BUSINESS = "Glenside Auto Sales"
JIMMY_NUMBER = "(717) 899-9707"
LINK_DAYS = 14
TEXT_GAP = timedelta(hours=24)
TEXTS_PER_30_DAYS = 3
TEXT_HOURS = (8, 20)  # 8 AM to 8 PM Eastern
TEXT_DAYS = (0, 1, 2, 3, 4, 5)  # Monday to Saturday
SIG_MAX = 300_000  # bytes of the drawn-signature data URL

REQ = "consentreq:"
REC = "consent:"
REQUIRED_KEY = "setting:consent_required"


def wording(support_line: str) -> list[str]:
    """The consent wording, one paragraph per item. Change CONSENT_VERSION whenever this changes."""
    return [
        f"I agree that {BUSINESS} and its staff, including its assistant \"Jimmy\", may send text messages to the mobile number shown above from {JIMMY_NUMBER}.",
        "The texts are about the work I do with or for Glenside Auto Sales: the vehicles and repair steps "
        "assigned to me, estimates, photos and approvals, pickups and drop-offs, schedules and due dates, "
        "payment status, and a daily link to my to-do page. They are not marketing.",
        "Message frequency varies. Message and data rates may apply. Carriers are not liable for delayed "
        "or undelivered messages.",
        f"I can reply STOP at any time to stop all texts, and START to turn them back on. Reply HELP for help. "
        f"{support_line}, or call 215-784-7052.",
        "Agreeing to texts is not a condition of doing business with Glenside Auto Sales: I can ask to be "
        "contacted by email or phone instead.",
        "Glenside Auto Sales does not sell or share my mobile number or my text-message consent with "
        "anyone for their marketing. Privacy policy: https://glensideauto.com/privacy. "
        "Text terms: https://glensideauto.com/sms-terms.",
        "I agree that typing my name and tapping \"I agree and sign\" is my electronic signature, with the "
        "same effect as signing on paper.",
    ]


def wording_hash(paras: list[str]) -> str:
    return hashlib.sha256("\n\n".join(paras).encode()).hexdigest()


# ---- records ---------------------------------------------------------------------------
def _rkey(name: str) -> str:
    return REC + name.strip().lower()


def history(db: Any, name: str) -> list[dict]:
    """Every signed consent and withdrawal for this person, oldest first."""
    try:
        from .speed import active, memo
        raw = memo("consent_records", lambda: db.get_prefix(REC)).get(_rkey(name)) if active() else db.get(_rkey(name))
        return json.loads(raw or "[]")
    except ValueError:
        return []


def current(db: Any, name: str) -> dict | None:
    """The latest signed consent or withdrawal, or None if they never signed."""
    h = history(db, name)
    return h[-1] if h else None


def signed(db: Any, name: str) -> bool:
    c = current(db, name)
    return bool(c and c.get("type") == "signed")


def _add(db: Any, name: str, entry: dict) -> None:
    h = history(db, name)
    h.append(entry)
    db.put(_rkey(name), json.dumps(h))


def required(db: Any) -> bool:
    return db.get(REQUIRED_KEY) == "1"


def apply(db: Any, snap: "Snapshot") -> "Snapshot":
    """Lay signed consents over Text Opt-in (sheet or fake data). A signed consent = Yes,
    a withdrawal = No. With "Only text people who signed" on, no record = No as well."""
    recs = db.get_prefix(REC)
    must = required(db)
    if not recs and not must:
        return snap
    from dataclasses import replace

    def fix(p: "Person") -> "Person":
        raw = recs.get(_rkey(p.name))
        last = None
        if raw:
            try:
                h = json.loads(raw)
                last = h[-1] if h else None
            except ValueError:
                last = None
        if last is not None:
            return replace(p, opted_in=last.get("type") == "signed")
        return replace(p, opted_in=False) if must else p
    snap.team = [fix(p) for p in snap.team]
    snap.vendors = [fix(p) for p in snap.vendors]
    return snap


# ---- requests (the link) ----------------------------------------------------------------
def _requests(db: Any) -> list[dict]:
    from .speed import memo
    return [dict(r) for r in memo("consent_requests", lambda: _read_requests(db))]


def _read_requests(db: Any) -> list[dict]:
    out = []
    for raw in db.get_prefix(REQ).values():
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return sorted(out, key=lambda r: r.get("sent_at", ""))


def requests_for(db: Any, name: str) -> list[dict]:
    n = name.strip().lower()
    return [r for r in _requests(db) if r.get("name", "").lower() == n]


def get_request(db: Any, token: str) -> dict | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{10,64}", token):
        return None
    raw = db.get(REQ + token)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _save_request(db: Any, r: dict) -> None:
    db.put(REQ + r["token"], json.dumps(r))


def link(j: "Jimmy", token: str) -> str:
    return f"{j.cfg.public_base_url.rstrip('/')}/c/{token}"


def _ts(dt: datetime) -> str:
    return dt.isoformat()


def _dt(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def greet(name: str, kind: str) -> str:
    """First name for a team member; the whole business name for a vendor ("Hi Sample Body Shop")."""
    return name if kind == "vendor" else name.split()[0]


def can_send(u_role: str) -> bool:
    return (u_role or "").strip().lower() in ("owner", "manager")


def text_body(first: str, url: str, parts: list[str] | None = None) -> str:
    parts = parts or ["consent"]
    if "agreement" in parts and "consent" in parts:
        return (f"{BUSINESS}: Hi {first}, one-time request: please review and sign our vendor agreement and our "
                f"text consent: {url} Msg & data rates may apply. Reply HELP for help, STOP to opt out.")
    if "agreement" in parts:
        return (f"{BUSINESS}: Hi {first}, please review and sign our vendor agreement: {url} "
                f"Reply HELP for help, STOP to opt out.")
    return (f"{BUSINESS}: Hi {first}, one-time request: we'd like to text you about the cars you work on with us. "
            f"Please review and sign our text consent: {url} Msg & data rates may apply. "
            f"Reply HELP for help, STOP to opt out.")


def email_body(j: "Jimmy", first: str, url: str, parts: list[str] | None = None) -> tuple[str, str]:
    parts = parts or ["consent"]
    if "agreement" in parts:
        both = "consent" in parts
        subject = f"{BUSINESS}: please sign our vendor agreement" + (" and text consent" if both else "")
        body = (f"Hi {first},\n\nPlease read and sign Glenside Auto Sales' vendor agreement"
                + (" and our text-message consent (texts are optional)" if both else "")
                + f". It takes a few minutes and works on a phone:\n{url}\n\n"
                f"The agreement covers turnaround times, estimates and approvals before work, photos, payment (Net 15) "
                f"and your responsibility and insurance for our cars while they're in your care. You can upload your "
                f"certificate of insurance on the same page, or within 30 days.\n\n"
                f"The link is just for you and works for {LINK_DAYS} days.\n\n"
                f"Questions: {j.cfg.support_line} or 215-784-7052.\n\nGlenside Auto Sales · Since 1949!")
        return subject, body
    subject = f"{BUSINESS}: please sign our text-message consent"
    body = (f"Hi {first},\n\nGlenside Auto Sales would like to send you work texts from {JIMMY_NUMBER} about the "
            f"cars you work on with us (repair steps, estimates and approvals, pickups, schedules, payment status).\n\n"
            f"Please read and sign our text consent here (takes a minute, works on a phone):\n{url}\n\n"
            f"The link is just for you and works for {LINK_DAYS} days. You can say no and we'll keep using email "
            f"or phone. Once you sign you can reply STOP to any text to stop them.\n\n"
            f"Questions: {j.cfg.support_line} or 215-784-7052.\n\nGlenside Auto Sales · Since 1949!")
    return subject, body


def _check(j: "Jimmy", p: "Person", channel: str) -> tuple[str, str]:
    """(address, '') if Jimmy may send this person a consent link that way now, else ('', why not)."""
    first = greet(p.name, p.kind)
    now = j.now()
    if channel == "sms":
        to = norm_phone(p.mobile)
        if not to:
            return "", f"{p.name} has no mobile number yet. Add it first (People, or the Jimmy Lists sheet), or email the link."
        if j.db.contact(p.name).get("opted_out"):
            return "", (f"{p.name} replied STOP to Jimmy's texts, so Jimmy can't text them. Email the link instead, "
                        f"or ask them to text START to {JIMMY_NUMBER}.")
        lt = local(j.cfg, now)
        if lt.weekday() not in TEXT_DAYS or not (TEXT_HOURS[0] <= lt.hour < TEXT_HOURS[1]):
            return "", ("Consent texts go out 8 AM to 8 PM Eastern, Monday to Saturday. Email the link now, "
                        "or text it then.")
        texts = [r for r in requests_for(j.db, p.name) if r.get("channel") == "sms"]
        last = _dt(texts[-1]["sent_at"]) if texts else None
        if last and now - last < TEXT_GAP:
            return "", (f"Jimmy texted {first} a consent link {fmt_time(j.cfg, last)}. One text per person per day: "
                        f"email it, or try again tomorrow.")
        recent = [r for r in texts if (d := _dt(r["sent_at"])) and now - d < timedelta(days=30)]
        if not signed(j.db, p.name) and len(recent) >= TEXTS_PER_30_DAYS:
            return "", (f"{first} got {len(recent)} consent texts in 30 days without signing. Jimmy won't text "
                        f"another: call them, or email the link.")
        return to, ""
    if channel == "email":
        to = (p.email or "").strip()
        return (to, "") if to else ("", f"{p.name} has no email yet. Add it first, or text the link.")
    return "", "Pick text or email."


def new_request(j: "Jimmy", p: "Person", channel: str, to: str, by: str, auto: bool = False, via: str = "",
                parts: list[str] | None = None) -> dict:
    """A fresh link record (not saved yet). via = "welcome" when it rides in the welcome email."""
    now = j.now()
    r = {"token": secrets.token_urlsafe(12), "name": p.name, "kind": p.kind, "channel": channel, "to": to,
         "sent_by": by, "sent_at": _ts(now), "expires": _ts(now + timedelta(days=LINK_DAYS)), "used_at": "",
         "status": "", "auto": auto, "parts": parts or ["consent"]}
    if "agreement" in r["parts"]:  # the vendor agreement rides on the same link (agreement.py)
        from . import agreement
        la = agreement.last_approved(j.db)
        r["agreement_version"] = la["version"] if la else ""
    if via:
        r["via"] = via
    return r


def open_link(j: "Jimmy", name: str) -> str:
    """The URL of this person's newest link that still works (sent, unused, not expired), else ''."""
    now = j.now()
    for r in reversed(requests_for(j.db, name)):
        exp = _dt(r.get("expires", ""))
        if r.get("status") == "sent" and not r.get("used_at") and exp and exp > now:
            return link(j, r["token"])
    return ""


def record_sent(j: "Jimmy", r: dict) -> None:
    """The message carrying link r went out: save it and log it (shows on Text consent and People)."""
    r["status"] = "sent"
    _save_request(j.db, r)
    _mark_seen(j.db, [r["name"]])
    j.db.log("consent_request_sent", person=r["name"], actor=r["sent_by"], channel=r["channel"], to=r["to"],
             token=r["token"][:6], auto=r.get("auto", False), expires=r["expires"], via=r.get("via", ""),
             parts=r.get("parts") or ["consent"], agreement_version=r.get("agreement_version", ""),
             read_only=bool(j.cfg.read_only), test_mode=bool(j.cfg.test_mode))


def _deliver(j: "Jimmy", p: "Person", channel: str, to: str, by: str, auto: bool = False,
             parts: list[str] | None = None) -> tuple[bool, str]:
    """Send the link (already checked). by = who pressed the button, or "Jimmy (automatic)"."""
    first = greet(p.name, p.kind)
    r = new_request(j, p, channel, to, by, auto, parts=parts)
    token = r["token"]
    url = link(j, token)
    from .askjimmy import live_outbox
    ob = live_outbox(j, direct=False)  # sends in read-only mode; test mode and the pilot list still apply
    try:
        if channel == "sms":
            ok = ob.send(person=p.name, channel="sms", to=to, body=text_body(first, url, r["parts"]), kind="consent_request",
                         count_toward_cap=False)
        else:
            subject, body = email_body(j, first, url, r["parts"])
            ok = ob.send(person=p.name, channel="email", to=to, body=body, subject=subject, kind="consent_request",
                         count_toward_cap=False)
    except Exception as e:  # noqa: BLE001
        r["status"] = "failed"
        _save_request(j.db, r)
        j.db.log("consent_request_failed", person=p.name, actor=by, channel=channel, to=to, auto=auto, error=str(e)[:600])
        return False, f"The {'text' if channel == 'sms' else 'email'} to {first} didn't go out. {str(e)[:450]}"
    if not ok:
        r["status"] = "blocked"
        _save_request(j.db, r)
        from .channels import why_blocked
        j.db.log("consent_request_blocked", person=p.name, actor=by, channel=channel, to=to, auto=auto,
                 reason=getattr(ob, "last_block", "") or "blocked")
        return False, f"Jimmy didn't send it. {why_blocked(ob, first, channel)} See the History log."
    record_sent(j, r)
    how = "texted" if channel == "sms" else "emailed"
    extra = " (test mode: it went to the test phone/email)" if j.cfg.test_mode else ""
    what = {"consent": "a consent link", "agreement": "a link to sign the vendor agreement"}.get(
        "+".join(r["parts"]), "a link to sign the vendor agreement and text consent")
    return True, f"Jimmy {how} {first} {what}{extra}. It works for {LINK_DAYS} days."


def send(j: "Jimmy", snap: "Snapshot", sender: "Person", sender_role: str, name: str, channel: str) -> tuple[bool, str]:
    """Send one consent link by text ('sms') or email. Owners and managers only.
    Returns (ok, message for the page)."""
    if not can_send(sender_role):
        raise PermissionError("owners and managers only")
    p = snap.person(name)
    if p is None:
        return False, f"No one named {name}."
    to, why = _check(j, p, channel)
    if why:
        return False, why
    _mark_seen(j.db, [p.name])
    from . import agreement
    return _deliver(j, p, channel, to, sender.name, parts=agreement.parts_for(j, p, True))


# ---- automatic links (Marc, Dec 15: "Shouldn't the system automatically send the consent once we add the vendor?")
SEEN = "consentauto:seen"  # names Jimmy has already sent (or decided about) an automatic link for
AUTO_KEY = "setting:consent_auto"  # "0" = owners turned automatic links off
AUTO_BY = "Jimmy (automatic)"
AUTO_PER_RUN = 20


def auto_on(db: Any) -> bool:
    return db.get(AUTO_KEY) != "0"


def _seen(db: Any) -> set[str] | None:
    raw = db.get(SEEN)
    if raw is None:
        return None
    try:
        return set(json.loads(raw))
    except ValueError:
        return set()


def _mark_seen(db: Any, names: list[str]) -> None:
    s = _seen(db)
    if s is None:
        return  # no baseline yet: the first auto_send() takes one
    s |= {n.strip().lower() for n in names}
    db.put(SEEN, json.dumps(sorted(s)))


def _active(snap: "Snapshot") -> list["Person"]:
    return [p for p in list(snap.team) + list(snap.vendors) if p.contact_status != "Inactive"]


def baseline(j: "Jimmy", snap: "Snapshot") -> bool:
    """The first time: everyone already on the lists counts as seen (owners send theirs with the buttons
    or "Send to everyone not asked yet"), so only people added from now on get an automatic link."""
    if _seen(j.db) is not None or not _active(snap):
        return False
    names = sorted({p.name.strip().lower() for p in _active(snap)})
    j.db.put(SEEN, json.dumps(names))
    j.db.log("consent_auto_baseline", people=len(names))
    return True


def _asked(j: "Jimmy", p: "Person") -> bool:
    return current(j.db, p.name) is not None or any(
        r.get("status") in ("sent", "signed") for r in requests_for(j.db, p.name))


def auto_send(j: "Jimmy", snap: "Snapshot") -> int:
    """Send one consent link to each person added since the baseline (team or vendor) who hasn't been asked.
    Email if they have one, else one text inside the consent-text hours (otherwise it waits for the next run).
    Runs every hour (also in read-only mode) and right after someone is added on People. Held in test mode."""
    if not auto_on(j.db) or not _active(snap):  # no lists read (sheet not shared yet): nothing to compare
        return 0
    if baseline(j, snap):
        return 0
    seen = _seen(j.db) or set()
    new = [p for p in _active(snap) if p.name.strip().lower() not in seen]
    if not new:
        return 0
    if j.cfg.test_mode:
        j.db.log("consent_auto_held", people=[p.name for p in new][:50], reason="test mode")
        return 0
    sent = 0
    for p in new[:AUTO_PER_RUN]:
        if _asked(j, p):
            _mark_seen(j.db, [p.name])
            continue
        channel = "email" if (p.email or "").strip() else "sms" if p.mobile else ""
        if not channel:
            continue  # no address yet: try again once they have one
        to, why = _check(j, p, channel)
        if why:
            if channel == "sms" and j.db.contact(p.name).get("opted_out"):
                _mark_seen(j.db, [p.name])
                j.db.log("consent_auto_skipped", person=p.name, reason="texted STOP and has no email")
            continue  # outside texting hours: the next run tries again
        _mark_seen(j.db, [p.name])
        if channel == "email":  # one email: the welcome, with the consent link in it (jimmy/welcome.py)
            from . import welcome
            if not welcome.sent(j.db, p.name):
                ok, _msg = welcome.send(j, snap, p, AUTO_BY, auto=True)
                sent += ok
                continue
        from . import agreement
        ok, _msg = _deliver(j, p, channel, to, AUTO_BY, auto=True, parts=agreement.parts_for(j, p, True))
        sent += ok
    return sent


def send_all_unasked(j: "Jimmy", snap: "Snapshot", by: "Person", by_role: str) -> tuple[bool, str]:
    """Owners: one link to everyone active who was never asked (email first, else text)."""
    if (by_role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    sent, waiting, none_ = 0, [], []
    for p in _active(snap):
        if _asked(j, p) or j.db.contact(p.name).get("opted_out") and not p.email:
            continue
        channel = "email" if (p.email or "").strip() else "sms" if p.mobile else ""
        if not channel:
            none_.append(p.name)
            continue
        to, why = _check(j, p, channel)
        if why:
            waiting.append(p.name)
            continue
        _mark_seen(j.db, [p.name])
        from . import agreement
        ok, _m = _deliver(j, p, channel, to, by.name, parts=agreement.parts_for(j, p, True))
        sent += ok
    j.db.log("consent_send_all", person=by.name, actor=by.name, sent=sent, waiting=waiting, no_address=none_)
    msg = f"Jimmy sent {sent} consent link{'' if sent == 1 else 's'}."
    if waiting:
        msg += f" {len(waiting)} need a text outside texting hours (8 AM to 8 PM, Mon to Sat): {', '.join(waiting[:8])}."
    if none_:
        msg += f" No mobile or email for: {', '.join(none_[:8])}."
    return True, msg


def set_auto(j: "Jimmy", by: "Person", on: bool) -> str:
    j.db.put(AUTO_KEY, "1" if on else "0")
    j.db.log("consent_auto_changed", person=by.name, actor=by.name, on=on)
    return ("Jimmy sends a consent link to each new vendor or team member automatically." if on
            else "Automatic consent links are off: use the buttons on Text consent.")


def withdraw(j: "Jimmy", snap: "Snapshot", by: "Person", by_role: str, name: str, reason: str) -> tuple[bool, str]:
    """Record that a person took back their consent some other way (said so on the phone, by email...)."""
    if not can_send(by_role):
        raise PermissionError("owners and managers only")
    p = snap.person(name)
    if p is None:
        return False, f"No one named {name}."
    reason = " ".join(reason.split())[:300]
    if not reason:
        return False, "Say how they asked (for example: called Connor on 12/14)."
    now = j.now()
    _add(j.db, p.name, {"type": "withdrawn", "at": _ts(now), "by": by.name, "reason": reason})
    j.db.log("consent_withdrawn", person=p.name, actor=by.name, reason=reason)
    try:
        j.k.update_person(p, {"opted_in": False})
    except Exception as e:  # noqa: BLE001
        j.db.log("kintone_error", where="consent_withdraw", error=str(e)[:300])
    return True, f"Recorded: {p.name} withdrew text consent. Text Opt-in is No; Jimmy won't text them."


def set_required(j: "Jimmy", by: "Person", on: bool) -> str:
    j.db.put(REQUIRED_KEY, "1" if on else "0")
    j.db.log("consent_required_changed", person=by.name, actor=by.name, on=on)
    return ("Jimmy now texts only people who signed consent." if on
            else "Jimmy texts people whose Text Opt-in is Yes (sheet or signed consent).")


# ---- the hosted page --------------------------------------------------------------------
PAGE_CSS = ("body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d1d1f}"
            "header{background:#2b2f36;color:#fff;padding:14px 16px;border-bottom:4px solid #c8102e}"
            "header h1{margin:0;font-size:20px}header p{margin:2px 0 0;font-size:14px;opacity:.85}"
            "main{padding:14px;max-width:640px;margin:auto}.card{background:#fff;border-radius:10px;padding:14px;"
            "margin:10px 0;box-shadow:0 1px 2px rgba(0,0,0,.08)}.who{font-size:15px}.terms p{font-size:15px;"
            "line-height:1.45;margin:0 0 10px}.sm{font-size:12px;color:#666}label{display:block;font-weight:600;"
            "margin:12px 0 4px}input[type=text]{width:100%;font-size:17px;padding:10px;box-sizing:border-box;"
            "border:1px solid #bbb;border-radius:8px}canvas{width:100%;height:160px;border:1px dashed #888;"
            "border-radius:8px;background:#fff;touch-action:none}.agree{display:flex;gap:10px;align-items:flex-start;"
            "font-weight:600;margin:14px 0}.agree input{width:24px;height:24px;flex:none}button{font-size:17px;"
            "padding:12px 18px;border-radius:8px;border:1px solid #c8102e;background:#c8102e;color:#fff;width:100%}"
            "button.sec{background:#fff;color:#2b2f36;border-color:#888;width:auto;font-size:14px;padding:6px 12px}"
            ".bad{background:#fdecea;color:#8a1c12;padding:10px;border-radius:8px}.ok{background:#e8f5e9;"
            "color:#1b5e20;padding:12px;border-radius:8px;font-weight:600}")


def _shell(title: str, body: str, sub: str = "Text-message consent") -> str:
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
            f"content='width=device-width,initial-scale=1'><meta name=robots content='noindex,nofollow'>"
            f"<title>{escape(title)}</title><style>{PAGE_CSS}</style></head><body><header>{AVATAR}"
            f"<h1>{escape(BUSINESS)}</h1><p>{escape(sub)}</p></header><main>{body}</main>{FOOTER}</body></html>")


def mask(phone: str) -> str:
    d = re.sub(r"\D", "", phone or "")[-10:]
    return f"(•••) •••-{d[-4:]}" if len(d) == 10 else "no mobile on file"


def _state(j: "Jimmy", r: dict | None) -> str:
    """'' if the link can be signed, else why not."""
    if r is None or r.get("status") not in ("sent", "signed"):
        return "missing"
    if r.get("used_at"):
        return "used"
    exp = _dt(r.get("expires", ""))
    if exp is None or j.now() > exp:
        return "expired"
    return ""


def _gone(j: "Jimmy", r: dict | None, why: str) -> str:
    if why == "used" and r:
        c = current(j.db, r["name"])
        when = fmt_time(j.cfg, _dt(c["at"])) if c and c.get("at") else ""
        return _shell("Already signed", f"<div class=card><p class=ok>Thanks, {escape(greet(r['name'], r.get('kind', '')))}: you "
                      f"already signed{' on ' + escape(when) + ' (Eastern)' if when else ''}.</p><p>Reply STOP to any "
                      f"text from {JIMMY_NUMBER} to stop texts at any time.</p></div>")
    msg = ("This link has expired. Ask Glenside Auto Sales for a new one." if why == "expired"
           else "This link isn't valid. Ask Glenside Auto Sales for a new one.")
    return _shell("Link not valid", f"<div class=card><p class=bad>{msg}</p><p class=sm>{escape(BUSINESS)} · "
                  f"215-784-7052</p></div>")


SIG_JS = """<script>(function(){var c=document.getElementById('sig'),x=c.getContext('2d'),d=false,used=false,
f=document.getElementById('sigdata');function fit(){var r=c.getBoundingClientRect(),s=window.devicePixelRatio||1;
c.width=r.width*s;c.height=r.height*s;x.setTransform(s,0,0,s,0,0);x.lineWidth=2.5;x.lineCap='round';x.lineJoin='round';
x.strokeStyle='#111';used=false;f.value=''}fit();
function p(e){var r=c.getBoundingClientRect(),t=e.touches?e.touches[0]:e;return[t.clientX-r.left,t.clientY-r.top]}
function down(e){e.preventDefault();d=true;var q=p(e);x.beginPath();x.moveTo(q[0],q[1])}
function move(e){if(!d)return;e.preventDefault();var q=p(e);x.lineTo(q[0],q[1]);x.stroke();used=true}
function up(){if(d&&used)f.value=c.toDataURL('image/png');d=false}
c.addEventListener('mousedown',down);c.addEventListener('mousemove',move);window.addEventListener('mouseup',up);
c.addEventListener('touchstart',down,{passive:false});c.addEventListener('touchmove',move,{passive:false});
c.addEventListener('touchend',up);document.getElementById('clr').onclick=function(){fit()};})();</script>"""


def _show(j: "Jimmy", r: dict) -> tuple[bool, bool]:
    """(show text consent, show vendor agreement) for this link. A vendor's link asks for the agreement and,
    if they haven't signed it yet, text consent; parts already signed elsewhere since are left out."""
    from . import agreement
    parts = r.get("parts") or ["consent"]
    show_a = "agreement" in parts and agreement.last_approved(j.db) is not None \
        and not agreement.signed_current(j.db, r["name"])
    show_c = "consent" in parts and (parts == ["consent"] or not signed(j.db, r["name"]))
    return show_c, show_a


def page(j: "Jimmy", token: str, err: str = "") -> str:
    r = get_request(j.db, token)
    why = _state(j, r)
    if why:
        return _gone(j, r, why)
    assert r is not None
    show_c, show_a = _show(j, r)
    if not show_c and not show_a:
        return _gone(j, r, "used")
    if not r.get("viewed_at"):
        r["viewed_at"] = _ts(j.now())
        _save_request(j.db, r)
    j.db.log("consent_page_viewed", person=r["name"], token=token[:6], parts=r.get("parts") or ["consent"])
    p = j.k.snapshot().person(r["name"])
    return _page_html(j, r, token, show_c, show_a, p.mobile if p else "", err)


def preview_page(j: "Jimmy", p: "Person", action: str) -> str:
    """What this vendor's signing link looks like before they sign, for "View as vendor" (vendorview.py).
    Always the unsigned page (agreement, when one is approved, plus text consent); nothing is saved or logged here.
    action: where the preview form posts (it saves nothing)."""
    from . import agreement
    show_a = agreement.last_approved(j.db) is not None
    r = {"name": p.name, "kind": p.kind, "token": "preview", "parts": ["consent"] + (["agreement"] if show_a else [])}
    return _page_html(j, r, "preview", True, show_a, p.mobile, "").replace("action='/c/preview'", f"action='{action}'")


def _page_html(j: "Jimmy", r: dict, token: str, show_c: bool, show_a: bool, phone: str, err: str) -> str:
    from . import agreement
    optional = show_c and show_a  # texts are never a condition of the agreement
    paras = wording(j.cfg.support_line)
    terms = ""
    if show_c:
        terms = ("<div class='card terms'><h2 style='margin-top:0;font-size:18px'>Text messages from Glenside Auto Sales"
                 + (" <span class=sm>(optional)</span>" if optional else "") + "</h2>"
                 + "".join(f"<p>{escape(t)}</p>" for t in paras)
                 + f"<p class=sm>Version {CONSENT_VERSION}</p></div>")
    agr = (f"<style>{agreement.AGREE_CSS}</style>" + agreement.page_section(j, r)) if show_a else ""
    boxes = ""
    if show_a:
        boxes += (f"<label class=agree><input type=checkbox name=agree_agreement value=1 required> I agree to the vendor "
                  f"agreement above for {escape(r['name'])}.</label>")
    if show_c:
        if optional:  # the law needs "optional"; vendors also need to know why texts matter (Marc, Dec 17)
            boxes += ("<p class=sm style='margin:10px 0 0'><b>Texts are how Jimmy tells you about your cars.</b> "
                      "Without them you'll only get email.</p>")
        boxes += (f"<label class=agree><input type=checkbox name=agree value=1{'' if optional else ' required'}> "
                  f"I agree to get texts from Glenside Auto Sales as described above."
                  + (" <span class=sm style='font-weight:400'>(optional: leave it unticked and we'll use email or "
                     "phone)</span>" if optional else "") + "</label>")
    who = (f"<div class=card><div class=who><b>For:</b> {escape(r['name'])}"
           f"{' (vendor)' if r.get('kind') == 'vendor' else ''}"
           + (f"<br><b>Mobile:</b> {escape(mask(phone))}" if show_c else "") + "</div>"
           f"<p class=sm>Not you? Don't sign: call 215-784-7052.</p></div>")
    body = (who + (f"<p class=bad>{escape(err)}</p>" if err else "") + agr + terms
            + f"<form class=card method=post action='/c/{escape(token)}' enctype='multipart/form-data'>"
            f"<label for=nm>Your full name</label><input id=nm type=text name=name autocomplete=name required "
            f"maxlength=80 placeholder='First and last name'>"
            + (agreement.form_fields() if show_a else "")
            + f"<label>Sign here <span class=sm>(finger or mouse; optional, your typed name is your signature)</span></label>"
            f"<canvas id=sig aria-label='Signature box'></canvas><input type=hidden name=sig id=sigdata>"
            f"<div style='text-align:right;margin-top:4px'><button type=button class=sec id=clr>Clear</button></div>"
            f"{boxes}<button>I agree and sign</button>"
            f"<p class=sm>Jimmy keeps a copy of what you signed, with the time and your device's internet address."
            + (" You can reply STOP to any text to stop them." if show_c else "") + f"</p></form>{SIG_JS}")
    return _shell("Vendor agreement" if show_a else "Text consent", body,
                  sub="Vendor agreement" if show_a else "Text-message consent")


def sign(j: "Jimmy", token: str, form: dict[str, str], ip: str, ua: str,
         coi: tuple[bytes, str, str] | None = None) -> tuple[bool, str]:
    """Store what was signed (text consent, vendor agreement, or both) and an optional insurance
    certificate (blob, content type, file name). Returns (ok, html)."""
    from . import agreement
    r = get_request(j.db, token)
    why = _state(j, r)
    if why:
        return False, _gone(j, r, why)
    assert r is not None
    show_c, show_a = _show(j, r)
    if not show_c and not show_a:
        return False, _gone(j, r, "used")
    optional = show_c and show_a
    typed = " ".join(str(form.get("name", "")).split())[:80]
    if not typed or len(typed) < 3:
        return False, page(j, token, "Type your full name.")
    if show_a and str(form.get("agree_agreement", "")) != "1":
        return False, page(j, token, "Tick \"I agree to the vendor agreement\" to sign.")
    consents = show_c and str(form.get("agree", "")) == "1"
    if show_c and not optional and not consents:
        return False, page(j, token, "Tick \"I agree\" to sign.")
    blob, ctype, fname = coi or (b"", "", "")
    exp = str(form.get("coi_expires", ""))
    if show_a and blob:
        if not (ctype.startswith("image/") or ctype == "application/pdf") or len(blob) > agreement.COI_MAX:
            return False, page(j, token, "The insurance certificate must be a PDF or photo under 10 MB.")
        if not agreement.parse_expiry(exp):
            return False, page(j, token, "Enter the date your insurance expires (it's on the certificate).")
    sig = str(form.get("sig", ""))
    if sig and (len(sig) > SIG_MAX or not sig.startswith("data:image/png;base64,")):
        sig = ""
    if sig:
        try:
            base64.b64decode(sig.split(",", 1)[1], validate=True)
        except Exception:  # noqa: BLE001
            sig = ""
    snap = j.k.snapshot()
    p = snap.person(r["name"])
    now = j.now()
    paras = wording(j.cfg.support_line)
    done = []
    if show_a:
        title = " ".join(str(form.get("title", "")).split())[:60]
        agreement.record(j, r, p, typed, title, sig, ip, ua)
        done.append(f"the vendor agreement (version {escape(agreement.signed_version(j.db, r['name']))})")
        if blob:
            agreement.add_coi(j, r["name"], blob, ctype, fname, exp, f"{r['name']} (signing page)")
    if consents:
        rec = {"type": "signed", "at": _ts(now), "typed_name": typed, "signature_png": sig, "ip": ip[:64],
               "user_agent": ua[:300], "version": CONSENT_VERSION, "wording": paras,
               "wording_sha256": wording_hash(paras), "phone": norm_phone(p.mobile) if p else "",
               "email": (p.email if p else "") or "", "kind": r.get("kind", ""), "token": token[:6],
               "request": {k: r.get(k, "") for k in ("channel", "to", "sent_by", "sent_at", "viewed_at")}}
        _add(j.db, r["name"], rec)
        j.db.set_contact(r["name"], opted_out=0)  # signing is a fresh yes (Twilio still needs START after a STOP)
        j.db.log("consent_signed", person=r["name"], actor=r["name"], typed_name=typed, ip=ip[:64],
                 version=CONSENT_VERSION, drawn=bool(sig), channel=r.get("channel"), sent_by=r.get("sent_by"))
        if p is not None:
            try:
                j.k.update_person(p, {"opted_in": True})  # read-only mode drops (and logs) this; apply() covers it
            except Exception as e:  # noqa: BLE001
                j.db.log("kintone_error", where="consent_sign", error=str(e)[:300])
        done.append("work texts")
    r["used_at"] = _ts(now)
    r["status"] = "signed"
    _save_request(j.db, r)
    first = greet(r["name"], r.get("kind", ""))
    if not show_a:
        html = _shell("Signed", f"<div class=card><p class=ok>Thanks, {escape(first)}. You're signed up for work texts "
                      f"from Glenside Auto Sales at {escape(JIMMY_NUMBER)}.</p><p>Signed {escape(fmt_time(j.cfg, now))} "
                      f"Eastern as <b>{escape(typed)}</b>.</p><p>Reply STOP to any text to stop them, HELP for help. If "
                      f"you ever texted STOP to that number before, text START to it once so texts can reach you.</p></div>"
                      "<div class='card terms'><b>What you agreed to</b>" + "".join(f"<p>{escape(t)}</p>" for t in paras)
                      + f"<p class=sm>Version {CONSENT_VERSION}</p></div>")
        return True, html
    ins, col = agreement.coi_status(j, r["name"])
    ins_line = (f"<p>Insurance certificate received. {escape(ins)}.</p>" if blob else
                f"<p><b>Next:</b> send your certificate of insurance within 30 days ({escape(ins.lower())}). "
                f"Upload it on your Jimmy page (the link in Jimmy's morning text or email) or reply to Jimmy's email with it.</p>")
    texts = (f"<p>You're signed up for work texts from {escape(JIMMY_NUMBER)}. Reply STOP to any text to stop them.</p>"
             if consents else ("<p>You didn't sign up for texts, so Jimmy will email you instead: your morning list link, and a note "
                         "when a car needs you. Just reply to Jimmy's emails. Texting is still recommended: it's faster. "
                         "Ask your Glenside contact to switch you any time.</p>" if show_c else ""))
    html = _shell("Signed", f"<div class=card><p class=ok>Thanks, {escape(first)}. You signed "
                  f"{' and '.join(done)}.</p><p>Signed {escape(fmt_time(j.cfg, now))} Eastern as <b>{escape(typed)}</b>."
                  f"</p>{ins_line}{texts}<p class=sm><a href='/c/{escape(token)}/agreement'>Your copy of the agreement"
                  f"</a> (print or save it)</p></div>", sub="Vendor agreement")
    return True, html


# ---- dashboard -------------------------------------------------------------------------
# badge colors (Marc, Dec 15: "Once signed the vendor should turn green or something")
COLORS = {"green": ("#e8f5e9", "#1b5e20"), "amber": ("#fff4e5", "#a15c00"), "gray": ("#eceef1", "#4a4f57"),
          "red": ("#fdecea", "#b71c1c")}


def status(j: "Jimmy", p: "Person | str") -> tuple[str, str]:
    """(short status, color): green Signed, amber Link sent, gray Not sent, red STOP or withdrawn."""
    name = p if isinstance(p, str) else p.name
    c = current(j.db, name)
    from .speed import active, memo
    stopped = ((memo("contacts", j.db.contacts).get(name) or {}) if active() else j.db.contact(name)).get("opted_out")
    if c and c.get("type") == "signed":
        s = f"Signed {fmt_time(j.cfg, _dt(c['at']))}"
        return (s + " · texted STOP since", "red") if stopped else (s, "green")
    if c and c.get("type") == "withdrawn":
        return f"Withdrawn {fmt_time(j.cfg, _dt(c['at']))}", "red"
    if stopped:
        return "Texted STOP", "red"
    reqs = [r for r in requests_for(j.db, name) if r.get("status") == "sent"]
    if reqs:
        r = reqs[-1]
        how = "texted" if r["channel"] == "sms" else "emailed"
        seen = " · opened" if r.get("viewed_at") else ""
        auto = " automatically" if r.get("auto") else ""
        exp = _dt(r.get("expires", ""))
        if exp and j.now() > exp:
            return f"Link {how}{auto} {fmt_time(j.cfg, _dt(r['sent_at']))} · expired", "amber"
        return f"Link {how}{auto} {fmt_time(j.cfg, _dt(r['sent_at']))}{seen} · not signed", "amber"
    return "Not sent", "gray"


def badge(j: "Jimmy", p: "Person | str", short: bool = False) -> str:
    """A colored pill with the consent status, styled inline so it looks the same on every page."""
    s, col = status(j, p)
    bg, fg = COLORS[col]
    word = {"green": "✓ Consent signed", "amber": "Consent link sent", "gray": "Consent not sent",
            "red": "✕ " + ("Withdrawn" if s.startswith("Withdrawn") else "Texted STOP")}[col]
    return (f"<span class='cbadge c-{col}' title='Text consent: {escape(s)}' style='display:inline-block;background:{bg};"
            f"color:{fg};border-radius:12px;padding:2px 9px;font-size:12px;font-weight:600;white-space:nowrap'>"
            f"{escape(word if short else s)}</span>")


def people_line(j: "Jimmy", p: "Person") -> str:
    """One line on the person's People card."""
    s, _ = status(j, p)
    return (f"<div class=ct>Text consent: {badge(j, p)} · <a href='/dashboard/consent/view?who="
            f"{quote(p.name)}'>{'view' if s.startswith('Signed') else 'send or resend the link'}</a></div>")


LIST_CSS = (".tag.ok{background:#e8f5e9;color:#1b5e20}.tag.warn{background:#fff4e5;color:#a15c00}"
            ".cx td form{display:inline}.cx button{font-size:13px;padding:4px 9px;margin:2px}.sigimg{max-width:min(100%,420px);"
            "background:#fff;border:1px solid #ddd;border-radius:6px}.kv td:first-child{color:#666;white-space:nowrap;"
            "padding-right:12px}.terms p{font-size:14px}")


def _vendor_badges(j: "Jimmy", p: "Person") -> str:
    """A vendor's agreement and insurance pills next to the consent pill (Marc, Dec 15: insurance "greenlight")."""
    if p.kind != "vendor":
        return ""
    from . import agreement, vendorview
    return (f"<br><a href='/dashboard/agreement/view?who={quote(p.name)}' style='text-decoration:none'>"
            f"{agreement.badge(j, p, short=True)} {agreement.coi_badge(j, p.name, short=True)}</a>"
            f"<div style='margin-top:4px'>{vendorview.link(p)}</div>")


def list_page(j: "Jimmy", snap: "Snapshot", u_owner: bool, flash: str = "", bad: bool = False) -> str:
    from .dashboard import page as dpage
    people = _active(snap)
    order = {"gray": 0, "amber": 1, "red": 2, "green": 3}  # who still needs a link first, signed last
    st = {p.name: status(j, p) for p in people}
    people.sort(key=lambda p: (order[st[p.name][1]], p.kind != "vendor", p.name.lower()))
    n_signed = sum(1 for p in people if st[p.name][1] == "green")
    rows = []
    for p in people:
        asked = bool(requests_for(j.db, p.name))
        acts = ""
        if p.mobile:
            acts += _btn("send", p.name, "sms", "Resend by text" if asked else "Text the link")
        if p.email:
            acts += _btn("send", p.name, "email", "Resend by email" if asked else "Email the link")
        rows.append(f"<tr><td><a href='/dashboard/consent/view?who={quote(p.name)}'>{escape(p.name)}</a></td>"
                    f"<td>{'Vendor' if p.kind == 'vendor' else escape(p.role or 'Staff')}</td>"
                    f"<td>{escape(_pretty(p.mobile)) or '-'}</td><td>{badge(j, p)}{_vendor_badges(j, p)}</td>"
                    f"<td>{'Yes' if p.opted_in else 'No'}</td><td>{acts or '<small>add a mobile or email</small>'}</td></tr>")
    not_yet = [p for p in people if st[p.name][1] != "green"]
    f = f"<p class='flash{' bad' if bad else ''}'>{escape(flash)}</p>" if flash else ""
    ro = " Read-only mode is on: consent links still send and people can still sign." if j.cfg.read_only else ""
    if auto_on(j.db):
        auto = ("<b>Automatic:</b> when a new vendor or team member is added (on People or the Jimmy Lists sheet), "
                "Jimmy sends them one link within the hour: by email if they have one, otherwise one text between "
                "8 AM and 8 PM Eastern, Monday to Saturday."
                + (" <i>Held while test mode is on.</i>" if j.cfg.test_mode else ""))
    else:
        auto = "<b>Automatic links are off</b> (Settings &gt; Texting &amp; consent)."
    legend = " ".join(f"<span style='display:inline-block;background:{COLORS[c][0]};color:{COLORS[c][1]};"
                      f"border-radius:12px;padding:2px 9px;font-size:12px;font-weight:600'>{w}</span>"
                      for c, w in (("green", "Signed"), ("amber", "Link sent"), ("gray", "Not sent"),
                                   ("red", "STOP or withdrawn")))
    btn = ("<form method=post action='/dashboard/consent' style='margin-top:8px'><input type=hidden name=action "
           "value=send_all><button class=sec>Send to everyone not asked yet</button></form>"
           if u_owner and any(st[p.name][1] == "gray" for p in people) else "")
    names = ", ".join(escape(p.name) for p in not_yet) or "everyone has signed"
    nyc = f"<div class=card><b>Not signed yet ({len(not_yet)}):</b> {names}{btn}</div>"
    switch = (f"<div class=card>Only text people who signed: <b>{'On' if required(j.db) else 'Off'}</b> "
              f"(<a href='/dashboard/settings/texting#consent'>Settings &gt; Texting &amp; consent</a>)</div>") if u_owner else ""
    body = (f"<style>{LIST_CSS}</style>{f}<div class=card><b>{n_signed} of {len(people)}</b> people signed. "
            f"Each link opens a private page to sign Glenside's text consent (version {CONSENT_VERSION}). The signed "
            f"copy is kept on their record and sets their Text Opt-in to Yes. Texts go out 8 AM to 8 PM Eastern, "
            f"Monday to Saturday, at most one a day per person.{ro}<p style='margin:8px 0 0'>{auto}</p>"
            f"<p style='margin:8px 0 0'>{legend}</p></div>{nyc}{switch}"
            f"<div class=tw><table class=cx><tr><th>Name</th><th>Role</th><th>Mobile</th><th>Consent</th>"
            f"<th>Text Opt-in</th><th></th></tr>{''.join(rows) or '<tr><td colspan=6>No one yet.</td></tr>'}</table></div>"
            f"<p><a href='/dashboard/consent.csv'>Download all consents (CSV)</a></p>")
    return dpage("Text consent", "Glenside Auto Sales · signed text-message consents", body)


def settings_card(j: "Jimmy") -> str:
    """Owner settings > Text consent: automatic links, and "Only text people who signed"."""
    req, auto = required(j.db), auto_on(j.db)

    def sw(action: str, on: bool) -> str:
        return (f"<form method=post action='/dashboard/consent' style='display:inline'><input type=hidden name=action "
                f"value={action}><input type=hidden name=back value='/dashboard/owner'><input type=hidden name=on "
                f"value='{0 if on else 1}'><button class=sec>{'Turn off' if on else 'Turn on'}</button></form>")
    return (f"<div class=card id=consent><h3 style='margin-top:0'>Text consent</h3>"
            f"<p><b>Send consent links automatically:</b> {'On' if auto else 'Off'}. "
            + ("Each new vendor or team member gets one link: email if they have one, otherwise one text in texting "
               "hours. Held while test mode is on; still sent in read-only mode. " if auto else
               "Use the buttons on <a href='/dashboard/consent'>Text consent</a>. ") + sw("auto", auto) + "</p>"
            + f"<p><b>Only text people who signed:</b> {'On' if req else 'Off'}. "
            + ("Jimmy texts only people with a signed consent on <a href='/dashboard/consent'>Text consent</a>. "
               if req else "Jimmy texts anyone whose Text Opt-in is Yes on the Jimmy Lists sheet or who signed on "
               "<a href='/dashboard/consent'>Text consent</a>. ") + sw("required", req) + "</p></div>")


def _btn(action: str, who: str, channel: str, label: str, back: str = "") -> str:
    return (f"<form method=post action='/dashboard/consent'><input type=hidden name=action value={action}>"
            f"<input type=hidden name=who value='{escape(who)}'><input type=hidden name=channel value={channel}>"
            + (f"<input type=hidden name=back value='{escape(back)}'>" if back else "")
            + f"<button class=sec>{escape(label)}</button></form>")


def _pretty(ph: str) -> str:
    from .teamedits import pretty
    return pretty(ph) if ph else ""


def view_page(j: "Jimmy", snap: "Snapshot", name: str, flash: str = "", bad: bool = False) -> str:
    from .dashboard import page as dpage
    p = snap.person(name)
    if p is None:
        return dpage("Text consent", "", f"<p>No one named {escape(name)}.</p>")
    back = f"/dashboard/consent/view?who={quote(p.name)}"
    f = f"<p class='flash{' bad' if bad else ''}'>{escape(flash)}</p>" if flash else ""
    acts = (_btn("send", p.name, "sms", "Text the link", back) if p.mobile else "") + \
           (_btn("send", p.name, "email", "Email the link", back) if p.email else "")
    out = [f"<style>{LIST_CSS}</style>{f}<div class=card><b>{escape(p.name)}</b> · "
           f"{'Vendor' if p.kind == 'vendor' else escape(p.role or 'Staff')} · {escape(_pretty(p.mobile)) or 'no mobile'}"
           f"{' · ' + escape(p.email) if p.email else ''}<br>{badge(j, p)} · "
           f"Text Opt-in: <b>{'Yes' if p.opted_in else 'No'}</b>{_vendor_badges(j, p)}<div style='margin-top:8px' class=cx>{acts}</div></div>"]
    for e in reversed(history(j.db, p.name)):
        when = fmt_time(j.cfg, _dt(e.get("at", "")))
        if e.get("type") == "withdrawn":
            out.append(f"<div class=card><b>Withdrawn</b> {escape(when)} Eastern · recorded by {escape(e.get('by', ''))}"
                       f"<br>{escape(e.get('reason', ''))}</div>")
            continue
        rq = e.get("request") or {}
        sent = _dt(rq.get("sent_at", ""))
        rows = [("Signed", f"{when} Eastern ({e.get('at', '')} UTC)"), ("Typed name", e.get("typed_name", "")),
                ("Mobile covered", _pretty(e.get("phone", ""))), ("Email on file", e.get("email", "")),
                ("Consent version", e.get("version", "")), ("Wording SHA-256", e.get("wording_sha256", "")),
                ("IP address", e.get("ip", "")), ("Browser", e.get("user_agent", "")),
                ("Link sent", f"{fmt_time(j.cfg, sent) if sent else ''} by {rq.get('sent_by', '')} "
                              f"({'text' if rq.get('channel') == 'sms' else 'email'} to {rq.get('to', '')})")]
        sig = e.get("signature_png", "")
        out.append("<div class=card><h3 style='margin-top:0'>Signed consent</h3><table class=kv>"
                   + "".join(f"<tr><td>{escape(k)}</td><td>{escape(str(v))}</td></tr>" for k, v in rows) + "</table>"
                   + (f"<p><b>Signature</b><br><img class=sigimg alt='Signature' src='{escape(sig)}'></p>" if sig
                      else "<p class=muted>No drawn signature: the typed name is the signature.</p>")
                   + "<details><summary>Wording they signed</summary><div class=terms>"
                   + "".join(f"<p>{escape(t)}</p>" for t in e.get("wording", [])) + "</div></details></div>")
    reqs = requests_for(j.db, p.name)
    if reqs:
        out.append("<h3>Links sent</h3><div class=tw><table><tr><th>Sent (Eastern)</th><th>How</th><th>By</th>"
                   "<th>Opened</th><th>Result</th></tr>" + "".join(
                       f"<tr><td>{escape(fmt_time(j.cfg, _dt(r['sent_at'])))}</td>"
                       f"<td>{'Text' if r['channel'] == 'sms' else 'Email'} to {escape(r.get('to', ''))}</td>"
                       f"<td>{escape(r.get('sent_by', ''))}</td>"
                       f"<td>{escape(fmt_time(j.cfg, _dt(r['viewed_at']))) if r.get('viewed_at') else '-'}</td>"
                       f"<td>{escape(r.get('status', ''))}</td></tr>" for r in reversed(reqs)) + "</table></div>")
    if signed(j.db, p.name):
        out.append(f"<details class=card><summary>They asked to stop texts another way (phone call, email...)</summary>"
                   f"<form method=post action='/dashboard/consent'><input type=hidden name=action value=withdraw>"
                   f"<input type=hidden name=who value='{escape(p.name)}'><input type=hidden name=back value='{escape(back)}'>"
                   f"<input type=text name=reason required placeholder='How they asked, e.g. called Connor 12/14' "
                   f"style='width:100%;padding:8px;margin:6px 0'><button class=sec>Record withdrawal</button></form></details>")
    out.append("<p><a href='/dashboard/consent'>All text consents</a></p>")
    return dpage(f"Text consent: {p.name}", "Glenside Auto Sales · signed record, kept by Jimmy", "".join(out))


def csv_export(j: "Jimmy", snap: "Snapshot") -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Kind", "Entry", "When (Eastern)", "When (UTC)", "Typed name", "Mobile", "Email", "Version",
                "Wording SHA-256", "IP", "Browser", "Link sent by", "Link sent via", "Withdrawal reason"])
    for raw_key, raw in sorted(j.db.get_prefix(REC).items()):
        try:
            h = json.loads(raw)
        except ValueError:
            continue
        for e in h:
            name = raw_key[len(REC):]
            p = snap.person(name)
            rq = e.get("request") or {}
            at = _dt(e.get("at", ""))
            w.writerow([p.name if p else name.title(), e.get("kind") or (p.kind if p else ""), e.get("type", ""),
                        local(j.cfg, at).strftime("%Y-%m-%d %I:%M %p") if at else "", e.get("at", ""),
                        e.get("typed_name", ""), e.get("phone", ""), e.get("email", ""), e.get("version", ""),
                        e.get("wording_sha256", ""), e.get("ip", ""), e.get("user_agent", ""),
                        rq.get("sent_by", "") or e.get("by", ""), rq.get("channel", ""), e.get("reason", "")])
    return buf.getvalue()


# ---- routes ----------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any, go: Any, ip_ua: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, Response

    from .dashboard import _vid, adapt

    def sender(req: Request):
        snap, u = need(req)
        if not can_send(u.role):
            raise HTTPException(404)
        return snap, u

    @app.get("/c/{token}", response_class=HTMLResponse)
    def consent_page(token: str) -> str:
        return page(j, token)

    @app.post("/c/{token}", response_class=HTMLResponse)
    async def consent_sign(token: str, req: Request) -> HTMLResponse:
        data = await req.form()
        form = {k: str(v) for k, v in data.items() if not hasattr(v, "read")}
        f = data.get("coi")
        coi = None
        if hasattr(f, "read"):
            blob = await f.read()
            coi = (blob, f.content_type or "", f.filename or "") if blob else None
        ip, ua = ip_ua(req)
        ok, html = sign(j, token, form, ip, ua, coi)
        return HTMLResponse(html, status_code=200 if ok else 400)

    @app.get("/dashboard/consent", response_class=HTMLResponse)
    def consent_list(req: Request, msg: str = "", bad: int = 0) -> str:
        snap, u = sender(req)
        return adapt(j, _vid(list_page(j, snap, u.owner, msg, bool(bad)), 'consentpage'), u, "/consent")

    @app.get("/dashboard/consent/view", response_class=HTMLResponse)
    def consent_view(req: Request, who: str = "", msg: str = "", bad: int = 0) -> str:
        snap, u = sender(req)
        return adapt(j, view_page(j, snap, who, msg, bool(bad)), u, "/consent")

    @app.get("/dashboard/consent.csv")
    def consent_csv(req: Request) -> Response:
        snap, u = sender(req)
        j.db.log("consent_export", person=u.name, actor=u.name)
        return Response(csv_export(j, snap), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=text-consents.csv"})

    @app.post("/dashboard/consent")
    async def consent_post(req: Request) -> Response:
        snap, u = sender(req)
        form = {k: str(v) for k, v in (await req.form()).items()}
        act = form.get("action", "")
        back = form.get("back", "")
        back = back if back.startswith(("/dashboard/consent", "/dashboard/owner")) and "//" not in back \
            else "/dashboard/consent"
        if act == "send":
            ok, msg = send(j, snap, u.person, u.role, form.get("who", ""), form.get("channel", ""))
        elif act == "withdraw":
            ok, msg = withdraw(j, snap, u.person, u.role, form.get("who", ""), form.get("reason", ""))
        elif act == "required":
            if not u.owner:
                raise HTTPException(404)
            ok, msg = True, set_required(j, u.person, form.get("on") == "1")
        elif act == "auto":
            if not u.owner:
                raise HTTPException(404)
            ok, msg = True, set_auto(j, u.person, form.get("on") == "1")
        elif act == "send_all":
            if not u.owner:
                raise HTTPException(404)
            ok, msg = send_all_unasked(j, snap, u.person, u.role)
        else:
            raise HTTPException(400)
        return go(back + ("" if ok else ("&" if "?" in back else "?") + "bad=1"), msg)
