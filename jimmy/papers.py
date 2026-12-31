"""Every file sent to Jimmy is read and applied, not just kept (Marc, Dec 29: "All files sent in to Jimmy via text or
email should be read and applied. The goal is not just attach it to the car, but it's to actually put the cost on the
car or whatever it says").

Invoices, receipts, estimates and statements are bills.py. This is everything else. bills.ingest reads the file once
and says what it is; then:

  a car's title         -> the car's Title box (carmoney.py)
  a buyer's order       -> the car's Buyer's order box, and its purchase price when the car has none. Never a cost, and
                           never Bill.com
  condition report, Carfax (PDF) -> read into the car like one in the Google Drive folder (carreports.py)
  payment receipt       -> Deal Jacket Closing (dealjacket.py), from the people who may upload there
  insurance certificate -> the vendor's insurance and its expiry date (agreement.py)
  arbitration paper     -> Sales ARB or Purchase ARB, through the Inbox (arbmail.py)
  a Manheim or NextGear report (Excel, CSV) -> the same filing as its upload page (dealjacket.upload)
  Word, Excel, CSV and emails attached to an email -> opened, and what's inside is read like any other paper

Only what's clear is applied. No car on the paper and none in the message: Jimmy asks the sender for the stock number,
and the answer applies it. Anything else he isn't sure about goes to the Inbox as before. Papers from people who aren't
on our lists are never applied without a person; a vendor can only send in its own insurance certificate."""
from __future__ import annotations

import html
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from . import offlist
from .models import Car, Person, Snapshot

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

FOR_A_CAR = {"title": "title", "purchase": "buyer's order", "condition_report": "condition report", "carfax": "Carfax"}
WHY = {"arbitration": "an arbitration paper is attached", "payment": "a payment paper is attached",
       "check": "a photo of a check is attached",
       "insurance": "an insurance certificate is attached", "purchase": "a car purchase or sale paper is attached",
       "title": "a title is attached", "condition_report": "a condition report is attached", "carfax": "a Carfax is attached"}
ASK_KEY = "paper_car_q:"  # + the sender -> {"docs": [ids], "at", "eid"}: papers waiting for a stock number
ASK_HOURS = 48
MAX_TEXT = 15000


# ---- which car ---------------------------------------------------------------------------------------
def _hit(car: Car, wid: str) -> bool:
    vin = (car.vin or "").upper()
    if len(wid) == 17:
        return vin == wid
    return bool(wid) and ((car.stock or "").upper() == wid or (len(wid) >= 6 and vin.endswith(wid)))


def cars_for(snap: Snapshot, rd: Any, message: str) -> tuple[list[tuple[Car, Any]], str]:
    """([(car, its line)], ""), or ([], why a person or the sender has to say)."""
    from . import bills
    said = bills.said_cars(snap, message)
    out: list[tuple[Car, Any]] = []
    named = [ln for ln in rd.lines if ln.car_id]
    for ln in named:
        hits = [c for c in snap.cars if _hit(c, ln.car_id)]
        if len(hits) != 1:
            return [], f"no single car of ours is {ln.car_id}"
        if ln.confidence == "low" or bills.ymm_score(hits[0], ln.year, ln.make, ln.model)[1]:
            return [], f"it's hard to read, but it may be {hits[0].label}"
        if all(c.id != hits[0].id for c, _ in out):
            out.append((hits[0], ln))
    if out:
        if len(out) == 1 and len(said) == 1 and said[0].id != out[0][0].id:
            return [], f"the message says {said[0].label}, but the paper says {out[0][0].label}"
        return out, ""
    car = bills.said_car(snap, rd, message)
    return ([(car, rd.lines[0] if rd.lines else None)], "") if car is not None else ([], "")


# ---- applying one paper ----------------------------------------------------------------------------------
def take(j: "Jimmy", snap: Snapshot, p: Person | None, res: dict, name: str = "") -> None:
    """After bills.ingest: when the file wasn't a bill, do what it says. Changes res: status "applied" when it's done,
    "asked" set when the reply is a question for the sender. Otherwise res stays "not_a_bill": the Inbox."""
    if res.get("status") != "not_a_bill" or p is None:
        return
    try:
        done, said = apply(j, snap, p, res["doc_id"], name)
    except Exception as e:  # noqa: BLE001  never lose the file: a person sees it in the Inbox
        j.db.log("paper_apply_failed", person=p.name, doc_id=res.get("doc_id"), error=repr(e)[:300])
        return
    if done:
        res.update(status="applied", reply=said)
    elif said:
        res.update(asked=True, reply=said)


def apply(j: "Jimmy", snap: Snapshot, p: Person, did: int, name: str = "", car: Car | None = None) -> tuple[bool, str]:
    """(done, in words). Not done with words = a question for the sender. car: the sender's answer to it."""
    from . import bills
    from .brain import bill_from_dict
    d = bills.doc(j, did)
    rd = bill_from_dict(dict(d["reading"] or {}))
    kind = rd.doc_type
    blob, ctype = j.photo_store.get(d["storage_key"]), d["content_type"]
    name = name or f"{WHY.get(kind, 'file').split(' is ')[0]} from {p.name}"
    said = ""
    if kind == "insurance":
        said = _insurance(j, snap, p, rd, blob, ctype, name)
    elif p.kind != "team":
        return False, ""
    elif kind == "payment":
        said = _payment(j, snap, p, blob, ctype)
    elif kind in FOR_A_CAR and rd.confidence != "low" and not (kind == "purchase" and rd.glenside_is != "buyer") \
            and not (kind in ("condition_report", "carfax") and ctype != "application/pdf"):  # a picture is one page of it
        why = ""
        if car is not None:
            cars = [(car, rd.lines[0] if rd.lines else None)]
        else:
            if kind in ("title", "purchase"):  # for a car we sold too (Marc, Dec 31)
                snap = offlist.own(j, snap, texts=[*(ln.car_id for ln in rd.lines), bills.own_words(d["message"])])
            cars, why = cars_for(snap, rd, d["message"] or "")
        if not cars:
            if len({ln.car_id for ln in rd.lines if ln.car_id}) > 1:
                return False, ""  # a paper with several cars: a person
            ask(j, p, did)
            j.db.log("paper_car_asked", person=p.name, doc_id=did, paper=kind, why=why or None)
            return False, (f"got the {FOR_A_CAR[kind]}. Which car is it for?" + (f" I'm not sure: {why}." if why else "")
                           + " Reply with the stock number and I'll put it on that car.")
        done = [_on_car(j, snap, p, kind, c, ln, blob, ctype, name) for c, ln in cars]
        if not all(done):
            return False, ""
        said = " ".join(done)
    if not said:
        return False, ""
    bills._upd(j, bills.bill_docs, did, status="applied", note=said[:500])
    j.db.log("paper_applied", person=p.name, doc_id=did, paper=kind, result=said[:300])
    return True, said


def _on_car(j: "Jimmy", snap: Snapshot, p: Person, kind: str, car: Car, ln: Any, blob: bytes, ctype: str, name: str) -> str:
    from . import carmoney, carreports
    if kind in ("condition_report", "carfax"):
        ok, said = carreports.take(j, snap, car, carreports.CR if kind == "condition_report" else carreports.CARFAX, blob, name)
        if not ok:
            j.db.log("paper_not_applied", person=p.name, car_id=car.id, paper=kind, why=said)
        return said if ok else ""
    out = carmoney.add_doc(j, car, p.name, "title" if kind == "title" else "buyers_order", blob, ctype, name)
    if not out.startswith(("Added", "That file is already")):
        return ""
    said = f"Put the {FOR_A_CAR[kind]} on {car.stock}."
    price = ln.amount if ln is not None and ln.confidence == "high" else None
    if offlist.off(car):
        return said[:-1] + f" ({offlist.words(car)})."
    if kind == "purchase" and price:
        have = carmoney.values(j, car)["purchase_price"][0]
        sees = carmoney.can_see(j, p)
        if have is None:
            carmoney.save(j, car, "Jimmy (from the buyer's order)", {"purchase_price": f"{price:.2f}"})
            said += f" Its purchase price is now ${price:,.2f}." if sees else " Its purchase price is filled in too."
        elif abs(have - price) > 0.5:
            j.db.log("paper_price_differs", car_id=car.id, person=p.name)
            said += (f" The paper says ${price:,.2f}, but the car already has ${have:,.2f}, so I left the price alone." if sees
                     else " Its purchase price was already filled in, so I left that alone.")
    return said


def _payment(j: "Jimmy", snap: Snapshot, p: Person, blob: bytes, ctype: str) -> str:
    from . import dealjacket
    if not dealjacket.can_see(j, p):
        return ""  # only owners and Billing put money on a sale: the Inbox
    ext = {"application/pdf": "pdf", "image/png": "png"}.get(ctype, "jpg")
    return _filed(dealjacket.read_receipt(j, snap, p.name, f"payment paper.{ext}", blob))


def _filed(said: str) -> str:
    """An upload page's answer, or "" when it didn't take the file."""
    return "" if "Nothing changed" in said and "already uploaded" not in said else said


def _insurance(j: "Jimmy", snap: Snapshot, p: Person, rd: Any, blob: bytes, ctype: str, name: str) -> str:
    import hashlib

    from . import agreement, bills
    on_paper = bills.find_vendor(snap, rd.vendor) if rd.vendor else None
    v = p if p.kind == "vendor" else on_paper
    if v is None or (on_paper is not None and on_paper.name != v.name) or (p.kind == "vendor" and on_paper is None) \
            or rd.confidence == "low" or not agreement.parse_expiry(rd.expires) or rd.expires < j.today().isoformat():
        return ""
    if any(c.get("sha256") == hashlib.sha256(blob).hexdigest() for c in agreement.cois(j.db, v.name)):
        return "That insurance certificate is already on file."
    ok, said = agreement.add_coi(j, v.name, blob, ctype, name, rd.expires, p.name)
    return said if ok else ""


# ---- asking for the car -----------------------------------------------------------------------------------
def _asked(j: "Jimmy", name: str) -> dict | None:
    raw = j.db.get(ASK_KEY + name.lower())
    q = json.loads(raw) if raw else None
    return q if q and datetime.fromisoformat(q["at"]) >= j.now() - timedelta(hours=ASK_HOURS) else None


def ask(j: "Jimmy", p: Person, did: int) -> None:
    """Papers sent together are for one car, so one answer covers them; an older question is dropped (Inbox)."""
    q = _asked(j, p.name)
    ids = q["docs"] if q and j.now() - datetime.fromisoformat(q["at"]) < timedelta(minutes=2) and not q.get("eid") else []
    j.db.put(ASK_KEY + p.name.lower(), json.dumps({"docs": [*ids, did], "at": j.now().isoformat()}))


def in_inbox(j: "Jimmy", p: Person, eid: int, results: list[dict]) -> None:
    """The papers Jimmy asked about are on this Inbox card too, so they aren't lost if nobody answers. The answer
    clears the card when nothing else was in the message."""
    q = _asked(j, p.name)
    if q and all(r.get("asked") or r.get("status") in ("applied", "logo") for r in results):
        j.db.put(ASK_KEY + p.name.lower(), json.dumps({**q, "eid": eid}))


def answer(j: "Jimmy", snap: Snapshot, p: Person, text: str) -> str | None:
    """A reply with only a stock number to "Which car is it for?". None when it isn't one."""
    from . import bills, stores
    q = _asked(j, p.name)
    words = [w for w in re.findall(r"[A-Za-z0-9'-]+", text or "") if w.lower() not in stores._FILLER]
    if q is None or len(text or "") > 80 or len(words) != 1 or not re.search(r"\d", words[0]) or len(words[0]) < 4:
        return None
    at = datetime.fromisoformat(q["at"])
    for d in bills.docs(j, sender=p.name, status="review"):  # a receipt asked about since then: the answer is for that
        ts = d["ts"] if d["ts"].tzinfo else d["ts"].replace(tzinfo=timezone.utc)
        if ts > at and stores.waiting_line(j, d):
            return None
    car = bills.find_car(snap, words[0]) or offlist.find(j, snap, words[0], recent=True)
    if car is None:
        return f"no single car has stock number {words[0]}. Check it and reply again."
    out, left = [], []
    for did in q["docs"]:
        rd = (bills.doc(j, did)["reading"] or {})
        ids = {str(ln.get("car_id") or "") for ln in rd.get("lines") or []} - {""}
        if any(len(i) == 17 and i != (car.vin or "").upper() for i in ids):
            left.append(f"the {FOR_A_CAR[rd['doc_type']]} shows VIN {ids.pop()}, which isn't {car.label}. It's in the Inbox for the office.")
            continue
        ok, said = apply(j, snap, p, did, car=car)
        (out if ok else left).append(said or f"I couldn't put the {FOR_A_CAR[rd['doc_type']]} on {car.label}. It's in the Inbox for the office.")
    j.db.put(ASK_KEY + p.name.lower(), "")
    if q.get("eid") and not left:
        from . import inbox
        r = inbox.get(j, q["eid"])
        if r is not None and r["status"] == inbox.NEW:
            inbox._upd(j, r["id"], status=inbox.AUTO, result=" ".join(out), handled_by="Jimmy", handled_ts=j.now())
    said = " ".join(out + left)
    return said[:1].upper() + said[1:]


# ---- spreadsheets, Word files and attached emails ------------------------------------------------------------
def report_kind(j: "Jimmy", name: str, blob: bytes) -> bool:
    """One of the Manheim or NextGear reports an upload page already knows by its columns."""
    from . import dealjacket, paymatch, statements
    if paymatch.kind_of(blob):
        return True
    if blob[:2] == b"PK":
        try:
            return bool(statements.parse_nextgear(blob)[1])
        except Exception:  # noqa: BLE001  another workbook, or a Word file
            return False
    return statements.kind_of(name, blob) == "manheim" or dealjacket.is_remittance(blob)


def _docx(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > 20_000_000:
            return ""
        x = z.read(info).decode("utf-8", errors="replace")
    x = re.sub(r"</w:tc>", "  ", re.sub(r"</w:p>(?!\s*</w:tc>)|<w:br[^>]*>", "\n", x))
    return html.unescape(re.sub(r"<[^>]+>", "", x)).strip()


def _open(name: str, blob: bytes) -> str:
    """The words in a Word, Excel, CSV or text file."""
    from . import dealjacket
    low = name.lower()
    if low.endswith(".docx"):
        return _docx(blob)
    if low.endswith((".xlsx", ".csv", ".txt")):
        got = dealjacket._as_text(name, blob)
        return got[0].decode("utf-8", errors="replace") if got else ""
    return ""


def _inside(blob: bytes) -> tuple[str, list[dict]]:
    """An email attached to an email: its words, and its own attachments."""
    import email
    from email import policy

    from .inbox import html_to_text
    m = email.message_from_bytes(blob, policy=policy.default)
    body = m.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    if body is not None and body.get_content_type() == "text/html":
        text = html_to_text(text)
    files = [{"name": a.get_filename() or "file", "ctype": a.get_content_type(), "blob": a.get_payload(decode=True) or b""}
             for a in m.iter_attachments() if a.get_content_maintype() != "message"]
    return f"From: {m.get('From', '')}\nSubject: {m.get('Subject', '')}\n\n{text}", files


def open_files(j: "Jimmy", snap: Snapshot, p: Person | None, em: dict | None) -> tuple[list[str], list[tuple[bytes, str]]]:
    """An email's attachments that aren't pictures or PDFs. (what was filed, in words; papers to read like any other).
    Only from our own team. A file Jimmy can't open stays on the email, for the Inbox."""
    from . import dealjacket, imagefix, stores
    said: list[str] = []
    media: list[tuple[bytes, str]] = []
    if not em or p is None or p.kind != "team":
        return said, media
    files = list(em.get("files") or [])
    for f in list(files):
        if (f.get("ctype") or "").lower() == "message/rfc822" or (f.get("name") or "").lower().endswith(".eml"):
            try:
                text, more = _inside(f.get("blob") or b"")
            except Exception as e:  # noqa: BLE001
                j.db.log("paper_open_failed", name=f.get("name"), error=repr(e)[:200])
                continue
            em["text"] = f"{em.get('text') or ''}\n\n---------- Forwarded message ----------\n{text}"[:20000]
            em["files"] = [*em["files"], *more]
            files += more
            media += [imagefix.fix(x["blob"], x["ctype"], x["name"]) for x in more if imagefix.accepted(x["blob"], x["ctype"], x["name"])]
    for f in files:
        name, blob = f.get("name") or "file", f.get("blob") or b""
        if not blob or imagefix.accepted(blob, f.get("ctype") or "", name):
            continue
        try:
            if name.lower().endswith((".xlsx", ".csv")) and report_kind(j, name, blob):
                if dealjacket.can_see(j, p):
                    got = _filed(dealjacket.upload(j, snap, p.name, name, blob))
                    said += [got] if got else []
                continue  # someone who can't upload it, or a layout Jimmy doesn't trust: the Inbox
            text = _open(name, blob)
        except Exception as e:  # noqa: BLE001
            j.db.log("paper_open_failed", name=name, error=repr(e)[:200])
            continue
        if text.strip() and len(text) <= MAX_TEXT:  # longer than any bill: a list for a person
            media.append((stores._pdf(name, text), "application/pdf"))
    return said, media
