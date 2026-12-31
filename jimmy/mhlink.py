"""Manheim's scheduled report email (Marc, Dec 26: "I have manheim sending a report directly to jimmy@ each night ... there is a
link to a CSV that needs to be downloaded then uploaded to Jimmy").

The email (donotreply@manheim.com, "Click the link/s below to access the [Weekly Manheim Report] report") has no numbers in
it, only a link named after the file: Payment_History.csv. Jimmy downloads each report file it links to and files it the same way as
one dropped on Office > Auction & NextGear, so the days the emails overlap never count a payment twice.

What keeps it safe:

* Only an email from Manheim, or a teammate's forward of one, and only links named like a report file (.csv / .xlsx).
* Only from an address Jimmy knows: Manheim's or Cox Automotive's own, or one an Owner has allowed on Auction & NextGear. The
  first time a new address shows up nothing is downloaded until an Owner says yes. Never a private network address.
* The file has to be one of the reports Jimmy reads, for our account, with every payment line readable. Manheim has said it will
  change this report's column names and order: a layout Jimmy doesn't know is never guessed at. Nothing is recorded and the
  email goes to a person, saying which columns came.

A download that fails is tried again by the hourly run, then goes to a person. The link opens our payment report without a sign-in, so it
is never written to the history log or shown on a page. Works in read-only mode; texts nobody.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from datetime import datetime, timedelta
from html import escape, unescape
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Person, Snapshot

BY = "Jimmy (Manheim report email)"
HOSTS = ("manheim.com", "coxautoinc.com")
KEY_OK = "mhlink:host:"  # + address: the Owner who allowed it
TRIES = 6
MAX_BYTES = 25_000_000
SECONDS = 25.0
HOPS = 5
KEEP_DAYS = 14
WAIT, RETRY, DONE, FAILED = "needs_ok", "retry", "done", "failed"

mh_links = Table(
    "mh_links",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),  # when the email came in
    Column("email_id", Integer, index=True),
    Column("name", String(200)),  # Payment_History.csv
    Column("url", Text),  # opens our report with no sign-in: emptied once the file is in or given up on
    Column("host", String(300)),
    Column("status", String(12), index=True),  # needs_ok / retry / done / failed
    Column("tries", Integer),
    Column("result", Text),  # what happened, in words
    Column("done_ts", DateTime(timezone=True)),
)

IS_RE = re.compile(r"Click\s+the\s+link\S*\s+below\s+to\s+access\s+the\s+\[?[^\]\n]{1,120}\]?\s+report", re.I)
# Manheim's own email has no quotes around the address: <a href=https://...>Payment_History.csv</a>
A_RE = re.compile(r"""<a\b[^>]*?href\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'>]+))[^>]*>(.*?)</a>""", re.I | re.S)
FILE_RE = re.compile(r"[\w .()-]{1,120}\.(?:csv|xlsx)", re.I)
TEXT_RE = re.compile(r"([\w.()-]{1,120}\.(?:csv|xlsx))\]?\s*[<(\[]\s*(https://[^\s<>)\]]+)", re.I)


class NoFile(Exception):
    """Why there's no file, in words. again = worth another try."""

    def __init__(self, why: str, again: bool = False):
        super().__init__(why)
        self.again = again


# ---- the email ----------------------------------------------------------------------------------------------
def is_report(em: dict) -> bool:
    from .inbox import html_to_text
    return any(IS_RE.search(t) for t in (em.get("text") or "", html_to_text(em.get("html") or "")))


def links(em: dict) -> list[tuple[str, str]]:
    """[(file name, address)] of the report files the email links to, each address once."""
    from .inbox import html_to_text
    out: dict[str, str] = {}
    for m in A_RE.finditer(em.get("html") or ""):
        url = unescape(m.group(1) or m.group(2) or m.group(3)).strip()
        name = " ".join(html_to_text(m.group(4)).split())
        if not FILE_RE.fullmatch(name):
            name = unquote(urlsplit(url).path).rpartition("/")[2]
        if FILE_RE.fullmatch(name) and url.lower().startswith("https://"):
            out.setdefault(url, name)
    if not out:  # a copy without its page: "Payment_History.csv <https://...>"
        for m in TEXT_RE.finditer(em.get("text") or ""):
            out.setdefault(m.group(2), m.group(1))
    return [(n[:200], u) for u, n in out.items()]


def place(url: str) -> str:
    """The address an Owner allows. On Amazon's shared address the first folder is whose files they are, so it's part of it."""
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if re.fullmatch(r"s3[.-][a-z0-9.-]*amazonaws\.com", host):
        return f"{host}/{p.path.strip('/').partition('/')[0]}"[:300]
    return host[:300]


def allowed(j: "Jimmy", url: str) -> bool:
    where = place(url)
    return any(where == h or where.endswith("." + h) for h in HOSTS) or bool(j.db.get(KEY_OK + where))


# ---- the download ---------------------------------------------------------------------------------------------
def _public(host: str) -> bool:
    try:
        got = {i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise NoFile("Manheim's download address couldn't be reached", again=True) from None
    return bool(got) and all(ipaddress.ip_address(a.partition("%")[0]).is_global for a in got)


def download(url: str) -> bytes:
    """The file behind the link. Every address on the way is checked, a redirect's too."""
    end = datetime.now().timestamp() + SECONDS
    try:
        with httpx.Client(timeout=httpx.Timeout(10), follow_redirects=False) as http:
            for _ in range(HOPS + 1):
                p = urlsplit(url)
                if p.scheme != "https" or p.port not in (None, 443) or not p.hostname or not _public(p.hostname):
                    raise NoFile("the link leads to an address Jimmy won't open")
                with http.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code in (401, 403, 404, 410):
                        raise NoFile(f"Manheim's link didn't open (error {r.status_code}): it may have expired or need a sign-in",
                                     again=r.status_code == 404)
                    if r.status_code != 200:
                        raise NoFile(f"Manheim's download answered with error {r.status_code}", again=True)
                    blob = b""
                    for part in r.iter_bytes():
                        blob += part
                        if len(blob) > MAX_BYTES:
                            raise NoFile("the file is over 25 MB")
                        if datetime.now().timestamp() > end:
                            raise NoFile("the download took too long", again=True)
                    return blob
            raise NoFile("the link keeps sending Jimmy somewhere else")
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise NoFile(f"the download failed ({type(e).__name__})", again=True) from None


def problem(j: "Jimmy", blob: bytes) -> str:
    """Why this file can't be filed with nobody looking, or ''."""
    from . import dealjacket, paymatch, statements
    if not blob.strip():
        return "the file was empty"
    if blob.lstrip()[:1] == b"<":
        return "the link opened a web page, not the file: it probably needs a sign-in now"
    kind = paymatch.kind_of(blob)
    if kind == "history":
        return paymatch.unsure(blob, j.cfg.manheim_account)
    if blob[:2] != b"PK" and (dealjacket.is_remittance(blob) or statements.kind_of("", blob) == "manheim"):
        return ""
    head = paymatch.first_row(blob)
    return "Jimmy doesn't know this file's layout, so Manheim may have changed it" + (f". Its columns: {head}" if head else "")


def _get(j: "Jimmy", snap: "Snapshot", r: dict) -> str:
    """Download and file one link. Returns its new status."""
    from . import statements
    tries = (r["tries"] or 0) + 1
    try:
        blob = download(r["url"])
        why = problem(j, blob)
        if why:
            raise NoFile(why)
        said, status = statements.upload(j, snap, BY, r["name"], blob), DONE
    except NoFile as e:
        said, status = str(e), RETRY if e.again and tries < TRIES else FAILED
    except Exception as e:  # noqa: BLE001  a person sees it
        j.db.log("mh_report_error", link=r["id"], error=type(e).__name__)
        said, status = "something went wrong while Jimmy was filing it", FAILED
    _set(j, r["id"], status=status, tries=tries, result=said[:2000], done_ts=j.now() if status in (DONE, FAILED) else None,
         **({"url": ""} if status in (DONE, FAILED) else {}))
    j.db.log("mh_report", link=r["id"], email_id=r["email_id"], filename=r["name"], host=r["host"], status=status, tries=tries,
             **({} if status == DONE else {"why": said[:300]}))
    return status


# ---- keeping track --------------------------------------------------------------------------------------------
def rows(j: "Jimmy", **where: Any) -> list[dict]:
    q = select(mh_links).order_by(mh_links.c.id)
    for k, v in where.items():
        q = q.where(mh_links.c[k] == v)
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def _set(j: "Jimmy", lid: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(mh_links).where(mh_links.c.id == lid).values(**vals))


def _tell(j: "Jimmy", eid: int | None) -> str:
    """Put how the email's files went on the email itself. Returns it in words."""
    from . import automail, inbox
    rs = rows(j, email_id=eid)
    bad = [r for r in rs if r["status"] in (FAILED, WAIT)]
    said = " ".join({DONE: r["result"], RETRY: f"{r['name']}: {r['result']}. Jimmy tries again every hour."}.get(
        r["status"], f"{r['name']}: {r['result']}.") for r in rs)
    if bad:
        why = f"{bad[0]['name']}: {bad[0]['result']}"
        inbox._upd(j, eid, status=inbox.NEW, why=f"{automail.NEED}{why}"[:200], result=None,
                   reading={**((inbox.get(j, eid) or {}).get("reading") or {}), "summary": (
                       f"Manheim's scheduled report. {said} "
                       + ("An Owner can allow it on Office > Auction & NextGear."
                          if bad[0]["status"] == WAIT else "Download it from the email and upload it on Office > Auction & NextGear."))[:1500]})
        return f"This email is in the Inbox for a person: {why}."
    inbox._upd(j, eid, status=inbox.AUTO, why=automail.WHY, result=said[:2000], handled_by="Jimmy", handled_ts=j.now())
    return said


def take(j: "Jimmy", snap: "Snapshot", em: dict, p: "Person | None", from_addr: str) -> str:
    """The email came in: get its files now. Returns what happened in words."""
    from . import automail, inbox
    ts = j.now()
    found = links(em)
    reading: dict[str, Any] = {"summary": "Manheim's scheduled report."}
    if not found:
        why = "there's no report file link in this Manheim email"
        inbox.file(j, snap, email=em, from_addr=from_addr, body=em.get("text") or "", sender=p, why=automail.NEED + why,
                   status=inbox.NEW, reading=reading)
        return f"This email is in the Inbox for a person: {why}."
    if em.get("html"):
        reading["copy"] = automail._keep(j, em["html"])
    eid = inbox.file(j, snap, email=em, from_addr=from_addr, body=em.get("text") or "", sender=p, why=automail.WHY,
                     status=inbox.AUTO, reading=reading)
    if eid is None:
        return "Already handled."
    for name, url in found:
        ok = allowed(j, url)
        with j.db.engine.begin() as c:
            c.execute(insert(mh_links).values(
                ts=ts, email_id=eid, name=name, url=url, host=place(url), status=RETRY if ok else WAIT, tries=0,
                result="" if ok else f"the link goes to {place(url)}, which Jimmy hasn't been told to trust"))
    for r in rows(j, email_id=eid, status=RETRY):
        _get(j, snap, r)
    return _tell(j, eid)


def again(j: "Jimmy", snap: "Snapshot") -> int:
    """Hourly: the downloads that failed. Returns how many are in now."""
    rs = rows(j, status=RETRY)
    n = sum(_get(j, snap, r) == DONE for r in rs)
    for eid in sorted({r["email_id"] for r in rs}):
        _tell(j, eid)
    return n


def allow(j: "Jimmy", snap: "Snapshot", by: str, where: str) -> str:
    """An Owner trusts this address: get what's waiting there."""
    rs = [r for r in rows(j, status=WAIT) if r["host"] == where]
    if not rs:
        return "Nothing is waiting for that address."
    j.db.put(KEY_OK + where, by)
    j.db.log("mh_report_host_allowed", person=by, actor=by, host=where)
    for r in rs:
        _get(j, snap, r)
    for eid in sorted({r["email_id"] for r in rs}):
        _tell(j, eid)
    ids = {r["id"] for r in rs}
    return f"Jimmy now downloads Manheim's reports from {where}. " + " ".join(
        r["result"] if r["status"] == DONE else f"{r['name']}: {r['result']}." for r in rows(j) if r["id"] in ids)


# ---- on Auction & NextGear -------------------------------------------------------------------------------------
def section(j: "Jimmy", owner: bool) -> str:
    from .util import fmt_time
    rs = [r for r in rows(j) if r["ts"] >= j.now() - timedelta(days=KEEP_DAYS) or r["status"] == WAIT][::-1]
    if not rs:
        return ""
    asks = "".join(
        f"<div class=warn style='margin:0 0 10px'>Manheim's report link goes to <b>{escape(h)}</b>. Jimmy hasn't used that address before, so he "
        "downloaded nothing. " + (
            "<form method=post action='/dashboard/statements/allow' style='display:inline'>"
            f"<input type=hidden name=host value='{escape(h, quote=True)}'><button>Yes, download from there</button></form>"
            if owner else "An Owner has to allow it here.") + "</div>"
        for h in dict.fromkeys(r["host"] for r in rs if r["status"] == WAIT))
    word = {DONE: "Loaded", RETRY: "Trying again every hour", WAIT: "Waiting for an Owner", FAILED: "Needs a person"}
    body = "".join(
        f"<tr><td>{escape(fmt_time(j.cfg, r['ts'], '%a %-m/%-d %-I:%M %p'))}</td><td>{escape(r['name'])}</td>"
        f"<td class='{'' if r['status'] == DONE else 'warn'}'>{word[r['status']]}</td><td>{escape(r['result'] or '')}</td></tr>" for r in rs)
    return (f"<h2 id=mhreports>Manheim's emailed reports, last {KEEP_DAYS} days ({len(rs)})</h2><div class='card stm'>{asks}<p class=muted "
            "style='margin-top:0'>Jimmy downloads these from Manheim's nightly email and files them himself. If one needs a person, "
            "download it from the email and upload it above.</p><table><tr><th>Email came</th><th>File</th><th>Status</th><th>What "
            f"happened</th></tr>{body}</table></div>")
