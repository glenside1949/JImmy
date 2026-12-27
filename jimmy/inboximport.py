"""Bring in old emails (Marc, Dec 22: "my team has been emailing jimmy and its showing its received nothing" ...
"I need them all retrieved and added"). Until Dec 22 the jimmy@ Google mailbox wasn't forwarding to Postmark, so
no email ever reached Jimmy.

An owner uploads the mailbox (Google Takeout's .zip or .mbox) or single emails (Gmail > Download message, .eml) on
Office > Inbox. Every email in it is filed in the Inbox for a person, with its real sender and date. Old emails never
act: no texts, no replies, no car moves, no costs, no arbitration claims, nothing to Bill.com, and no "handled by
Jimmy alone". A bill in one is put on Invoices by a person's tap ("Put it on Invoices").

Never twice: every email is known by its Message-ID header, the same one the live door (app.py) uses, so an email
Jimmy already got (whatever he did with it) or a second upload of the same file is skipped. Emails Jimmy sent, spam,
trash and drafts are skipped and counted. Uploading the file again also picks up reading where it stopped."""
from __future__ import annotations

import mailbox
import os
import shutil
import tempfile
import threading
import zipfile
from datetime import timezone
from email import message_from_binary_file, policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Iterator

from fastapi import Request

from . import inbox as I

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

MAX_UNZIPPED = 1024 * 1024 * 1024  # disk, not memory: emails are read one at a time
SKIP_LABELS = {"spam", "trash", "sent", "drafts", "draft"}
WHY = "older email, brought in later"


def _text(m: EmailMessage) -> str:
    part = m.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        t = part.get_content()
    except Exception:  # noqa: BLE001  an unknown charset: keep what can be read
        t = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return I.html_to_text(t) if part.get_content_type() == "text/html" else t


def _files(m: EmailMessage) -> list[dict]:
    out = []
    for a in m.walk():
        if a.is_multipart() or not (a.get_filename() or a.get_content_disposition() == "attachment"
                                    or a.get_content_maintype() in ("image", "application")):
            continue
        blob = a.get_payload(decode=True) or b""
        if blob:
            out.append({"name": (a.get_filename() or "file")[:200], "ctype": a.get_content_type()[:100], "blob": blob})
    return out


def as_email(m: EmailMessage) -> dict:
    """Same shape as inbox.from_postmark, plus "ts" (when it was sent)."""
    name, addr = parseaddr(str(m.get("From") or ""))
    try:
        ts = parsedate_to_datetime(str(m.get("Date") or ""))
        ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (TypeError, ValueError):
        ts = None
    return {"message_id": I.clean_id(str(m.get("Message-ID") or "")), "from_addr": addr[:300], "from_name": name[:200],
            "subject": str(m.get("Subject") or "")[:500],
            "refs": I.refs_of(m.get("In-Reply-To"), m.get("References")), "text": _text(m)[:I.MAX_TEXT], "files": _files(m), "ts": ts}


def _parse(f: Any) -> EmailMessage:
    return message_from_binary_file(f, policy=policy.default)  # type: ignore[return-value]


def messages(path: str, name: str, work: str) -> Iterator[EmailMessage]:
    """Every email in an uploaded .eml, .mbox or .zip (of those), one at a time."""
    low = name.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            inside = [i for i in z.infolist() if i.filename.lower().endswith((".mbox", ".eml"))]
            if sum(i.file_size for i in inside) > MAX_UNZIPPED:
                raise ValueError("the zip is too big")
            for n, i in enumerate(inside):
                to = os.path.join(work, f"in{n}")  # our own name: never the path written in the zip
                with z.open(i) as src, open(to, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                yield from messages(to, i.filename, work)
                os.unlink(to)
        return
    if low.endswith(".mbox"):
        box = mailbox.mbox(path, factory=_parse, create=False)
        try:
            for k in box.iterkeys():
                yield box[k]  # type: ignore[misc]
        finally:
            box.close()
        return
    with open(path, "rb") as f:
        yield _parse(f)


def run(j: "Jimmy", path: str, name: str, by: str) -> dict:
    """File every email from one upload. Returns the counts and the ids still to be read."""
    snap = j.k.snapshot()
    ours = {j.cfg.email_from.strip().lower(), "jimmy@glensideauto.com"}
    got = {"filed": [], "already": 0, "skipped": 0, "bad": 0, "first": None, "last": None}
    with tempfile.TemporaryDirectory() as work:
        for m in messages(path, name, work):
            try:
                labels = {x.strip().lower() for x in str(m.get("X-Gmail-Labels") or "").split(",")}
                em = as_email(m)
                if not em["from_addr"] and not em["text"].strip() and not em["files"]:
                    got["bad"] += 1
                    continue
                if labels & SKIP_LABELS or em["from_addr"].lower() in ours:
                    got["skipped"] += 1
                    continue
                if not em["message_id"]:  # no Message-ID: known by who, when and what
                    import hashlib
                    em["message_id"] = "noid-" + hashlib.sha256(
                        f"{em['from_addr']}|{em['ts']}|{em['subject']}|{em['text']}".encode()).hexdigest()[:40]
                old = I.by_message_id(j, em["message_id"])
                if old is not None and old["reading"] is None and old["why"] == WHY:
                    got["filed"].append(old["id"])  # filed before, but not read yet
                    got["already"] += 1
                    continue
                if old is not None or I.seen(j, em["message_id"]) or by_hand(j, em, ours):
                    got["already"] += 1
                    continue
                eid = I.file(j, snap, email=em, from_addr=em["from_addr"], body=em["text"],
                             sender=snap.person_by_contact(em["from_addr"]), why=WHY, archive=True)
                got["filed"].append(eid)
                ts = em["ts"] or j.now()
                got["first"] = min(got["first"] or ts, ts)
                got["last"] = max(got["last"] or ts, ts)
            except Exception as e:  # noqa: BLE001  one broken email never stops the rest
                got["bad"] += 1
                j.db.log("inbox_import_failed", person=by, error=repr(e)[:300])
    j.db.log("inbox_import", person=by, actor=by, file=name[:200], filed=len(got["filed"]), already=got["already"],
             skipped=got["skipped"], bad=got["bad"])
    return got


def read_all(j: "Jimmy", ids: list[int]) -> None:
    """Claude reads each one (which cars, a summary, suggestions). Nothing is done or sent."""
    from . import arbmail, inboxchain
    for eid in ids:
        try:
            snap = j.k.snapshot()
            I.read(j, snap, eid)
            arbmail.handle(j, snap, eid, only_read=True)
            inboxchain.on_new(j, snap, eid)
        except Exception as e:  # noqa: BLE001  a person can read it anyway
            j.db.log("inbox_read_failed", email_id=eid, error=repr(e)[:300])


def by_hand(j: "Jimmy", em: dict, ours: set[str]) -> bool:
    """Already forwarded by hand from the jimmy@ mailbox (Marc, Dec 22): "Fwd: <subject>" quoting this sender."""
    sub = em["subject"].strip().lower()
    line = I.first_line(em["text"]).lower()
    for r in I.rows(j):
        if (r["from_addr"] or "").lower() not in ours or not I.FWD_RE.match(r["subject"] or ""):
            continue
        body = (r["body"] or "").lower()
        if I.FWD_RE.sub("", r["subject"], count=1).strip().lower() == sub and em["from_addr"].lower() in body \
                and " ".join(line.split()) in " ".join(body.split()):
            return True
    return False


def words(got: dict, new: int) -> str:
    from .util import fmt_date
    out = f"{new} email{'s' if new != 1 else ''} brought in"
    if got["first"]:
        out += f", sent {fmt_date(got['first'].date())} to {fmt_date(got['last'].date())}"
    extra = [f"{got[k]} {w}" for k, w in (("already", "already here"), ("skipped", "sent by Jimmy, spam or trash"),
                                          ("bad", "couldn't be read")) if got[k]]
    return out + "." + (f" Left out: {', '.join(extra)}." if extra else "") + \
        (" Jimmy is reading them now. Refresh in a few minutes for the cars and suggestions." if got["filed"] else "")


def card() -> str:
    return ("<div class=card><details><summary style='cursor:pointer'><b>Bring in old emails</b></summary>"
            "<p class=muted style='margin:8px 0'>Upload the jimmy@ mailbox (the .zip or .mbox from Google Takeout) or "
            "single emails (.eml). Each one goes to To check with its own sender and date. Old emails never text "
            "anyone, move a car, add a cost or go to Bill.com, and none comes in twice.</p>"
            "<form method=post action='/dashboard/emails/import' enctype='multipart/form-data'>"
            "<input type=file name=file accept='.zip,.mbox,.eml' multiple required> <button>Bring them in</button>"
            "</form></details></div>")


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    @app.post("/dashboard/emails/import")
    async def ib_import(req: Request) -> Any:
        _, u = need(req, owner=True)
        ids: list[int] = []
        said, n = [], 0
        for v in (await req.form()).getlist("file"):
            name = getattr(v, "filename", "") or ""
            if not name.lower().endswith((".zip", ".mbox", ".eml")):
                continue
            n += 1
            with tempfile.NamedTemporaryFile(delete=False) as t:
                shutil.copyfileobj(v.file, t)
            before = I.top_id(j)
            try:
                got = run(j, t.name, name, u.name)
                ids += got["filed"]
                said.append(words(got, sum(1 for i in got["filed"] if i > before)))
            except (zipfile.BadZipFile, ValueError, OSError) as e:
                j.db.log("inbox_import_failed", person=u.name, file=name[:200], error=repr(e)[:300])
                said.append(f"{name}: Jimmy couldn't open that file.")
            finally:
                os.unlink(t.name)
        edited(u, "emails", {"action": "import", "files": str(n)}, req)
        if ids:
            threading.Thread(target=read_all, args=(j, ids), daemon=True).start()
        return go("/dashboard/emails", " ".join(said) or "Pick a .zip, .mbox or .eml file.")
