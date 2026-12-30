"""Final invoices forwarded to Bill.com (Marc, Dec 15: "All final invoices need to be emailed to
glenside@bill.com. Could Jimmy forward all invoices to glenside@bill.com so it removes a step?").

Before: vendors emailed invoices to info@glensideauto.com and someone forwarded each one to
Bill.com by hand. Now vendors send final invoices to Jimmy (email jimmy@glensideauto.com, or
text a photo to (717) 899-9707). Jimmy reads and files them to their cars (bills.py), then
emails the original file to Glenside's Bill.com inbox, once.

Rules
  * Only invoices. Estimates and statements never go to Bill.com.
  * Only once the vendor is known (bills.py always asks; nothing goes out while it's "Which vendor?").
  * Never twice:
      - the same file (SHA-256 of the bytes) is sent at most once, whoever forwarded it
        (one row per file hash in billcom_sends, enforced by a unique index);
      - the same vendor + invoice number is sent at most once (a second photo or a scan of the
        same invoice). A copy with the same number but a different total is held for a person:
        "Send to Bill.com" on the paper's page sends it anyway;
      - a paper bills.py calls a duplicate (same file, same number, or same total and cars) is never sent;
      - while a line on the invoice is a "possible duplicate" waiting on a person, it waits too.
  * Bill.com's own bills (source "billcom") are never sent back.
  * An owner turns it on in Settings > Vendors > Bill.com, and sets the address there
    (default glenside@bill.com). Off by default. When on, it sends even while Jimmy is
    read-only or in test mode: the address was picked by an owner, like the auction sheet.
    While off, invoices wait; the settings card can send everything waiting in one press.
  * Each send is logged (billcom_sent / billcom_failed / billcom_held / billcom_skipped) and shown
    on the paper's page, in Office > Invoices and on the car page ("Sent to Bill.com" + time).
"""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Float, Integer, String, Table, Text, insert, select, update
from sqlalchemy.exc import IntegrityError

from .db import _row, metadata
from .util import fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Snapshot

DEFAULT_ADDRESS = "glenside@bill.com"
KEY_ADDR = "setting:billcom:address"
KEY_ON = "setting:billcom:on"
EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")

billcom_sends = Table(
    "billcom_sends",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("sha256", String(64), unique=True, nullable=False),  # one send per file, ever
    Column("doc_id", Integer, index=True),
    Column("vendor_key", String(200), index=True),
    Column("doc_number", String(64), index=True),
    Column("total", Float),
    Column("to_addr", String(200)),
    Column("status", String(16), index=True),  # sending / sent / failed
    Column("by", String(200)),
    Column("error", Text),
    Column("sent_ts", DateTime(timezone=True)),
)


# ---- settings ---------------------------------------------------------------------------
def address(j: "Jimmy") -> str:
    return (j.db.get(KEY_ADDR) or "").strip() or DEFAULT_ADDRESS


def is_on(j: "Jimmy") -> bool:
    return (j.db.get(KEY_ON) or "0") == "1"


def inbox_address(j: "Jimmy") -> str:
    """Where vendors send final invoices: Jimmy's own email (Postmark inbound)."""
    return (j.cfg.email_from or "jimmy@glensideauto.com").strip()


def save_settings(j: "Jimmy", form: dict[str, str], by: str) -> str:
    addr = (form.get("address") or "").strip() or DEFAULT_ADDRESS
    if not EMAIL_RE.match(addr):
        return f"Not saved: {addr} doesn't look like an email address."
    on = form.get("on") == "1"
    was_on, was_addr = is_on(j), address(j)
    j.db.put(KEY_ADDR, addr)
    j.db.put(KEY_ON, "1" if on else "0")
    j.db.log("billcom_settings", person=by, actor=by, address=addr, on=on, was_on=was_on, was_address=was_addr)
    if not on:
        return f"Saved. Jimmy won't email invoices to Bill.com ({addr}) until you turn it on."
    n = len(waiting(j))
    return (f"Saved. Jimmy emails each final invoice to {addr} once."
            + (f" {n} invoice{'s are' if n != 1 else ' is'} waiting: press Send them now to send {'them' if n != 1 else 'it'}."
               if n else ""))


# ---- what has been sent ------------------------------------------------------------------
def sends(j: "Jimmy", **where: Any) -> list[dict]:
    q = select(billcom_sends).order_by(billcom_sends.c.id)
    for k, v in where.items():
        q = q.where(getattr(billcom_sends.c, k) == v)
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(q)]


def sent_for(j: "Jimmy", d: dict) -> dict | None:
    """The send of this exact file, or of the same vendor + invoice number and total, if any."""
    mine = next(iter(sends(j, sha256=d["sha256"])), None) if d.get("sha256") else None
    if mine is not None:
        return mine
    if d.get("doc_number") and d.get("vendor_key"):  # another copy of the same invoice (a revised total isn't)
        return next((s for s in sends(j, vendor_key=d["vendor_key"], doc_number=d["doc_number"])
                     if s["status"] == "sent" and (s["total"] is None or d.get("total") is None
                                                   or abs(s["total"] - d["total"]) <= 0.01)), None)
    return None


# ---- may this paper go? -------------------------------------------------------------------
def blocker(j: "Jimmy", d: dict, force: bool = False) -> str:
    """Why this paper doesn't go to Bill.com (empty when it may). Wording is for the paper's page."""
    from . import bills
    if d.get("source") == "billcom":
        return "It came from Bill.com."
    if d["doc_type"] != "invoice":
        return {"estimate": "Estimates don't go to Bill.com.",
                "statement": "Statements don't go to Bill.com."}.get(d["doc_type"], "Only invoices go to Bill.com.")
    if d["status"] == "need_vendor" or not d.get("vendor"):
        return "Waiting for someone to name the vendor."
    paid = bills.paid_state(d)  # only unpaid invoices go to Bill.com for payment (Marc, Dec 17)
    if paid == "paid":
        return "Already paid, so it doesn't go to Bill.com."
    if paid == "unclear":
        return "Jimmy can't tell if it's paid: waiting for billing to say Paid or Not paid."
    if d.get("total") is None and (d.get("reading") or {}).get("doubt"):
        return "Waiting for someone to check the amount."
    if d["status"] == "duplicate":
        return f"Duplicate of paper #{d['dup_of']}." if d.get("dup_of") else "Duplicate."
    if d["status"] not in ("filed", "review"):
        return "Not a bill."
    ls = bills.lines(j, doc_id=d["id"])
    if any(x["status"] == "duplicate" for x in ls):
        return "A line is a possible duplicate: waiting for a person to file or skip it."
    if ls and all(x["status"] == "ignored" for x in ls):
        return "Every line was left off our cars."
    if not force and (d.get("reading") or {}).get("old_file") and sent_for(j, d) is None:  # oldfiles.py (Marc, Dec 30)
        return "It's an older bill, so it may be paid already. Press Send to Bill.com if it still has to be paid."
    if not force and d.get("doc_number") and d.get("vendor_key"):
        other = [s for s in sends(j, vendor_key=d["vendor_key"], doc_number=d["doc_number"])
                 if s["status"] == "sent" and s["doc_id"] != d["id"]]
        if other:
            o = other[0]
            if o["total"] is not None and d["total"] is not None and abs(o["total"] - d["total"]) > 0.01:
                return (f"Invoice #{d['doc_number']} already went to Bill.com from paper #{o['doc_id']} with a "
                        f"different total (${o['total']:,.2f}). Press Send to Bill.com if this is a real revised invoice.")
            return f"Invoice #{d['doc_number']} already went to Bill.com from paper #{o['doc_id']}."
    return ""


def waiting(j: "Jimmy") -> list[dict]:
    """Invoices that may go but haven't (forwarding was off, or the send failed)."""
    from . import bills
    out = []
    for d in bills.docs(j, doc_type="invoice", status=["filed", "review"]):
        s = sent_for(j, d)
        if (s is None or s["status"] == "failed") and not blocker(j, d):
            out.append(d)
    return out


# ---- sending ---------------------------------------------------------------------------------
def _outbox(j: "Jimmy") -> Any:
    """The address was picked by an owner, so the email goes straight there: past read-only,
    test mode and the pilot allow-list (like the auction sheet)."""
    import copy

    from .channels import Outbox
    cfg = copy.copy(j.cfg)
    cfg.read_only = False
    cfg.test_mode = False
    cfg.allow_list = []
    ob = Outbox(cfg, j.db, j.out.sms, j.out.email, None)
    ob.clock = j.out.clock
    return ob


def _filename(d: dict) -> str:
    ext = (d.get("storage_key") or "x.pdf").rsplit(".", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9]+", "-", f"{d['vendor'] or 'vendor'} invoice {d['doc_number'] or d['id']}").strip("-")
    return f"{name}.{ext}"


def _cars(j: "Jimmy", d: dict, snap: "Snapshot | None") -> list[tuple[str, str]]:
    from . import bills
    out = []
    for x in bills.lines(j, doc_id=d["id"], status="filed"):
        car = snap.car(x["car_id"]) if snap is not None and x["car_id"] else None
        out.append((x["car_id"], (car.label if car else x["car_id"] or "?")
                    + (f" ${x['amount']:,.2f}" if x["amount"] is not None else "")))
    return out


def maybe_forward(j: "Jimmy", doc_id: int, by: str = "Jimmy", snap: "Snapshot | None" = None,
                  force: bool = False) -> str:
    """Send one paper to Bill.com if it should go. Returns a short line on what happened ("" when
    nothing applies). Called when bills.py finishes a paper and when a person sorts its last line."""
    from . import bills
    d = bills.doc(j, doc_id)
    if d is None:
        return ""
    why = blocker(j, d, force=force)
    if why:
        if d["doc_type"] == "invoice" and d["status"] in ("filed", "review"):
            j.db.log("billcom_held", person=by, doc_id=doc_id, why=why)
        return ""
    prior = sent_for(j, d)
    if prior is not None and prior["status"] in ("sent", "sending") and (prior["sha256"] == d["sha256"] or not force):
        if prior["doc_id"] != doc_id:
            j.db.log("billcom_skipped", person=by, doc_id=doc_id, sent_with=prior["doc_id"], why="already sent")
        return ""
    if not is_on(j):
        j.db.log("billcom_held", person=by, doc_id=doc_id, why="Bill.com forwarding is off")
        return ""
    to = address(j)
    now = j.now()
    # claim the file hash first: a second forward of the same file racing this one can't send it again
    row = next(iter(sends(j, sha256=d["sha256"])), None)
    try:
        with j.db.engine.begin() as c:
            if row is None:
                sid = c.execute(insert(billcom_sends).values(
                    ts=now, sha256=d["sha256"], doc_id=doc_id, vendor_key=d["vendor_key"], doc_number=d["doc_number"],
                    total=d["total"], to_addr=to, status="sending", by=by)).inserted_primary_key[0]
            else:  # a failed send being tried again
                r = c.execute(update(billcom_sends).where(billcom_sends.c.id == row["id"])
                              .where(billcom_sends.c.status == "failed")
                              .values(status="sending", ts=now, to_addr=to, by=by, error=None))
                if r.rowcount != 1:
                    return ""
                sid = row["id"]
    except IntegrityError:
        return ""
    cars = _cars(j, d, snap)
    total = f"${d['total']:,.2f}" if d["total"] is not None else "?"
    subject = f"Invoice: {d['vendor']}" + (f" #{d['doc_number']}" if d["doc_number"] else "") + f" ({total})"
    body = (f"Vendor: {d['vendor']}\nInvoice number: {d['doc_number'] or '(none on the paper)'}\n"
            f"Invoice date: {d['doc_date'] or '?'}\nTotal: {total}\n"
            + ("Cars:\n" + "\n".join(f"  {c[1]}" for c in cars) + "\n" if cars else "")
            + f"\nForwarded by Jimmy for Glenside Auto Sales (paper #{doc_id}, "
              f"{bills.SOURCES.get(d['source'], d['source'])} from {d['sender'] or '?'}).")
    try:
        blob = j.photo_store.get(d["storage_key"])
        ok = _outbox(j).send(person="Bill.com", channel="email", to=to, body=body, subject=subject,
                             car_ids=[c[0] for c in cars if c[0]], kind="billcom_invoice", count_toward_cap=False,
                             attachments=[{"Name": _filename(d), "Content": blob,
                                           "ContentType": d["content_type"] or "application/octet-stream"}])
        if not ok:
            raise RuntimeError("the email was blocked")
    except Exception as e:  # noqa: BLE001
        err = str(e)[:500]
        with j.db.engine.begin() as c:
            c.execute(update(billcom_sends).where(billcom_sends.c.id == sid).values(status="failed", error=err))
        j.db.log("billcom_failed", person=by, doc_id=doc_id, to=to, error=err)
        j.alert(f"couldn't email {d['vendor']} invoice (paper #{doc_id}) to Bill.com: {err[:150]}")
        return "I couldn't send it to Bill.com; Marc has been told."
    with j.db.engine.begin() as c:
        c.execute(update(billcom_sends).where(billcom_sends.c.id == sid).values(status="sent", sent_ts=now))
    car_ids = [c[0] for c in cars if c[0]]
    j.db.log("billcom_sent", car_id=car_ids[0] if len(car_ids) == 1 else None, person=by, actor=by, doc_id=doc_id,
             to=to, vendor=d["vendor"], number=d["doc_number"], total=d["total"], cars=car_ids,
             sha256=d["sha256"], forced=force)
    return f"Sent to Bill.com ({to})."


def send_waiting(j: "Jimmy", by: str, snap: "Snapshot | None" = None) -> str:
    if not is_on(j):
        return "Turn Bill.com forwarding on first."
    ds = waiting(j)
    n = sum(1 for d in ds if maybe_forward(j, d["id"], by, snap).startswith("Sent"))
    return f"Sent {n} of {len(ds)} waiting invoice{'s' if len(ds) != 1 else ''} to Bill.com."


# ---- what people see -----------------------------------------------------------------------
def status_line(j: "Jimmy", d: dict) -> tuple[str, str]:
    """(state, words) for a paper: sent / waiting / failed / held / no."""
    s = sent_for(j, d)
    if s is not None and s["status"] == "sent":
        other = f" with paper #{s['doc_id']}" if s["doc_id"] != d["id"] else ""
        return "sent", f"Sent to Bill.com{other} {fmt_time(j.cfg, s['sent_ts'])} ({s['to_addr']})"
    why = blocker(j, d)
    if why:
        return ("no" if d["doc_type"] != "invoice" or d.get("source") == "billcom" or why.startswith("Already paid")
                else "held"), why
    if s is not None and s["status"] == "failed":
        return "failed", f"Couldn't send to Bill.com: {s['error'] or 'unknown error'}"
    if not is_on(j):
        return "waiting", "Not sent to Bill.com yet: forwarding is off (Settings > Vendors > Bill.com)"
    return "waiting", "Going to Bill.com"


def doc_card(j: "Jimmy", d: dict, post_to: str, hidden: str, can_send: bool) -> str:
    if d["doc_type"] != "invoice":
        return ""
    state, words = status_line(j, d)
    color = {"sent": "#1b5e20", "failed": "#c62828", "held": "#8a4b00"}.get(state, "#4a4f57")
    btn = ""
    forceable = state == "held" and "Press Send to Bill.com" in words
    if can_send and is_on(j) and (state == "failed" or forceable or (state == "waiting")):
        btn = (f"<form method=post action='{escape(post_to)}' class=fix style='display:inline-flex'>{hidden}"
               "<input type=hidden name=action value=billcom><button>Send to Bill.com</button></form>")
    return f"<p style='color:{color}'><b>{escape(words)}</b> {btn}</p>"


def short(j: "Jimmy", d: dict) -> str:
    """For the car page and the Invoices list: the time it went, or nothing."""
    if d["doc_type"] != "invoice":
        return ""
    s = sent_for(j, d)
    if s is not None and s["status"] == "sent":
        return f"Sent to Bill.com {fmt_time(j.cfg, s['sent_ts'])}"
    return ""


def settings_card(j: "Jimmy") -> str:
    on, addr = is_on(j), address(j)
    n_wait = len(waiting(j))
    n_sent = len([s for s in sends(j) if s["status"] == "sent"])
    n_fail = len([s for s in sends(j) if s["status"] == "failed"])
    state = (f"<b style='color:#1b5e20'>On.</b> Each final invoice goes to <b>{escape(addr)}</b> once."
             if on else "<b style='color:#8a4b00'>Off.</b> Invoices are filed to their cars but not emailed to Bill.com.")
    send_btn = ("<form method=post action='/dashboard/billcom' style='display:inline'><input type=hidden name=action "
                f"value=send_waiting><button>Send them now</button></form>" if on and n_wait else "")
    return (f"<div class=card id=billcom><h3 style='margin-top:0'>Bill.com</h3><p>{state}</p>"
            "<p class=muted>Vendors send final invoices to Jimmy (email "
            f"<b>{escape(inbox_address(j))}</b> or text a photo to (717) 899-9707). Jimmy files each one to its "
            "car, then emails the original file to Bill.com for payment: invoices only (never estimates or "
            "statements), only after the vendor is named, <b>only invoices that aren't paid yet</b>, and never the "
            "same invoice twice (same file, or same vendor and invoice number). When it's on it sends even while "
            "Jimmy is read-only.</p><p class=muted><b>Paid or not:</b> Jimmy reads it off the paper. A PAID stamp, a "
            "$0 balance or a card, check or cash payment means already paid: it isn't sent, and it's added as a cost "
            "on the car (Office &gt; Costs). If Jimmy can't tell, the Billing team gets a <i>Paid or not?</i> item and "
            "it waits. Billing, managers and owners can change it on the invoice's page. <b>No stock number or VIN "
            "on a car:</b> the bill goes to the Billing team's lists and the top of Office &gt; Costs.</p>"
            "<form method=post action='/dashboard/billcom'><input type=hidden name=action value=save>"
            f"<label><b>Bill.com address</b> <input name=address value='{escape(addr, quote=True)}' "
            f"placeholder='{DEFAULT_ADDRESS}' style='width:260px'></label><br>"
            f"<label><input type=checkbox name=on value=1{' checked' if on else ''}> Email final invoices to "
            "Bill.com</label><p><button>Save</button></p></form>"
            f"<p>{n_sent} sent · {n_wait} waiting" + (f" · <span style='color:#c62828'>{n_fail} failed</span>" if n_fail else "")
            + f" {send_btn}</p><p class=muted style='margin-bottom:0'>Each one shows \"Sent to Bill.com\" with the time "
            "on the invoice's page, in <a href='/dashboard/bills'>Office &gt; Invoices</a> and on the car page, and in "
            "the History log.</p></div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi.responses import Response

    @app.post("/dashboard/billcom")
    async def billcom_post(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = {k: str(v) for k, v in (await req.form()).items()}
        edited(u, "billcom", form, req)
        if form.get("action") == "send_waiting":
            msg = send_waiting(j, u.name, snap)
        else:
            msg = save_settings(j, form, u.name)
        return go("/dashboard/settings/vendors#billcom", msg)
