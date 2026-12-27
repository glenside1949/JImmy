"""Manheim's arbitration policies, read from Manheim's own site so Jimmy ARB Intel (arbintel.py) keeps up when they change.

Marc, Dec 25: "what about having manheims policies online at: https://site.manheim.com/solutions/arbitration". That page and
the policies it links to are public. Once a day the hourly run reads each one and keeps its words. A page that can't be read, or
comes back without its policy, never replaces the last good copy; before the first good read Jimmy uses the summary he came with
(jimmy/policy/auction-rules.md). Every claim check gets the kept pages, and a changed page makes open claims get checked again.
Manheim's copy of the NAAA policy is a PDF: the check reads it as the policy, unless an owner uploaded one in Settings, and then
it's watched for changes.

Nothing about Glenside or a car is sent to Manheim: these are plain page reads. Kept in Jimmy's own database (kv).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy

START = "https://site.manheim.com/solutions/arbitration"
_US = "https://site.manheim.com/en/marketplace-policies/us-policies/"
NAAA = "naaa"
PAGES = {  # key: (name, address)
    "main": ("Arbitration at Manheim", START),
    "timelines": ("Arbitration Process Timelines", _US + "arbitration-process-timelines.html"),
    "limited": ("Limited Arbitration Rights Policy", _US + "limited-arbitration-rights-policy.html"),
    "timed": ("Arbitration Policy for Timed Sales", _US + "ove-addendum-naaa-arbitration-policy.html"),
    "psi": ("Post-Sale Inspection Policy", _US + "post-sale-inspection-policy.html"),
    "ready2": ("Ready+2", _US + "ready-plus-two.html"),
    "ev": ("Electric and Hybrid Vehicles Position Statement", _US + "electric-and-hybrid-vehicles-position-statement.html"),
    "seller": ("Seller Arbitration Guide", "https://site.manheim.com/tutorials/manheim-seller-arbitration-guide"),
    NAAA: ("NAAA Arbitration Policy, Manheim's copy", "https://site.manheim.com/en/marketplace-policies/naaa-arbitration.html"),
}
KEY = "arbintel:page:"  # + page key -> {"text", "read", "changed", "error"}
KEY_TRIED = "arbintel:pages:tried"
EVERY_H = 23
MIN_CHARS, MAX_CHARS = 500, 20000  # of one page, in a check


def words(html: str) -> str:
    """The policy's own words: no menus, scripts or footer, so a menu change isn't a policy change."""
    from .inbox import html_to_text
    h = re.sub(r"(?is)<!--.*?-->|<(head|script|style|noscript|nav|header|footer|form|svg|iframe)\b.*?</\1\s*>", " ", html or "")
    m = re.search(r"(?is)<main\b[^>]*>(.*)</main\s*>", h)
    h = re.sub(r"(?i)</(h[1-6]|td|th|dt|dd|section)\s*>", "\n", m[1] if m else h)
    lines = [x for x in (re.sub(r"\s+", " ", x).strip() for x in html_to_text(h).splitlines()) if x]
    if "Ideas in Action" in lines:  # the site's own links, at the bottom of every page
        lines = lines[:lines.index("Ideas in Action")]
    return "\n".join(x for x in lines if x not in ("Skip to content", "Print", "CLOSE"))


def _pdf(j: "Jimmy", blob: Any, old: dict) -> dict:
    """The NAAA policy PDF: kept in the file store under its fingerprint, named by its own effective date."""
    from pypdf import PdfReader

    from .arbintel import MAX_PAGES, MAX_PDF
    if not isinstance(blob, bytes) or not blob.startswith(b"%PDF") or len(blob) > MAX_PDF:
        raise ValueError("not a PDF Jimmy can use")
    pages = PdfReader(io.BytesIO(blob)).pages
    text = re.sub(r"\s+", " ", " ".join(p.extract_text() or "" for p in pages)) if len(pages) <= MAX_PAGES else ""
    if len(text) < MIN_CHARS or "arbitrat" not in text.lower():
        raise ValueError("the PDF came back without the policy")
    mark = hashlib.sha256(text.encode()).hexdigest()[:32]
    if old.get("text") == mark:  # saved again with the same words
        return {"text": mark, "key": old["key"], "name": old["name"]}
    key = f"arb-policy/manheim-{mark}.pdf"
    j.photo_store.put(key, blob, "application/pdf")
    on = re.search(r"effective date:?\s*([A-Z][a-z]+ \d{1,2}, 20\d\d)", text, re.I)
    return {"text": mark, "key": key, "name": f"NAAA Arbitration Guidelines{', effective ' + on[1] if on else ''}, from Manheim's site"}


def _get(url: str) -> str | bytes:
    import httpx
    r = httpx.get(url, timeout=10, follow_redirects=True, headers={"Accept": "text/html, application/pdf"})
    r.raise_for_status()
    if r.url.host != "site.manheim.com":
        raise ValueError(f"sent to {r.url.host}")
    return r.content if r.content.startswith(b"%PDF") else r.text


def kept(j: "Jimmy", key: str) -> dict:
    try:
        return json.loads(j.db.get(KEY + key) or "{}")
    except ValueError:
        return {}


def refresh(j: "Jimmy", force: bool = False) -> str:
    """Read the pages, at most once a day. Says what happened, for the hourly log."""
    from .carreports import _utc
    at = _utc(j.db.get(KEY_TRIED) or "")
    if not force and at and j.now() - at < timedelta(hours=EVERY_H):
        return "manheim pages: not due"
    j.db.put(KEY_TRIED, j.now().isoformat())
    if os.environ.get("JIMMY_FAKE") == "1" and not hasattr(j, "manheim_get"):
        return "manheim pages: off with sample data"
    get = getattr(j, "manheim_get", None) or _get  # tests hand in their own
    changed, failed = [], []
    for key, (name, url) in PAGES.items():
        old = kept(j, key)
        try:
            got = get(url)
            if key == NAAA:
                more = _pdf(j, got, old)
            else:
                more = {"text": words(got if isinstance(got, str) else "")}
                if len(more["text"]) < MIN_CHARS or "arbitrat" not in more["text"].lower():
                    raise ValueError("the page came back without its policy")
            new = {**more, "read": j.now().isoformat(), "changed": old.get("changed", ""), "error": ""}
            if old.get("text") and old["text"] != more["text"]:
                new["changed"] = j.now().isoformat()
                changed.append(name)
        except Exception as e:  # noqa: BLE001  (Manheim is down or said no: the last good copy stays)
            new = {**old, "error": f"{e.__class__.__name__}: {e}"[:200]}
            failed.append(name)
        j.db.put(KEY + key, json.dumps(new))
    if changed or failed:
        j.db.log("arbintel_pages", changed=changed, failed=failed)
    return f"manheim pages: read={len(PAGES) - len(failed)} changed={len(changed)} failed={len(failed)}"


def for_check(j: "Jimmy") -> str:
    """The kept pages, for the claim check. "" before the first good read."""
    out = []
    for key, (name, _url) in PAGES.items():
        text = kept(j, key).get("text") if key != NAAA else ""
        if text:
            out.append(f"<manheim_page name=\"{name}\">\n{text[:MAX_CHARS]}\n</manheim_page>")
    return "\n".join(out)


def naaa(j: "Jimmy") -> dict:
    """Manheim's copy of the NAAA policy, as arbintel.policy() says it, or {}."""
    k = kept(j, NAAA)
    return {"key": k["key"], "name": k["name"], "by": "", "at": "", "auto": True} if k.get("key") else {}


def card(j: "Jimmy") -> str:
    """The list on Settings > Arbitration policy."""
    from .arbintel import _day, policy
    from .carreports import _utc
    from .util import local

    def day(v: Any) -> str:
        at = _utc(v or "")
        return _day(local(j.cfg, at).date()) if at else ""

    rows = ""
    for key, (name, url) in PAGES.items():
        k = kept(j, key)
        say = f"read {day(k['read'])}" if k.get("read") else "not read yet"
        if k.get("changed"):
            say += f", <b>changed {day(k['changed'])}</b>"
            if key == NAAA and not policy(j).get("auto"):
                say += ". Yours, above, may be out of date"
        if k.get("error"):
            say += ". Jimmy couldn't read it on the last try" + (", so he's using his last copy" if k.get("text") else "")
        rows += f"<li><a href='{escape(url, quote=True)}' target=_blank rel=noopener>{escape(name)}</a>: {say}.</li>"
    return ("<h4 style='margin-bottom:4px'>Manheim's policies online</h4><p style='margin-top:0'>Jimmy reads these pages on Manheim's site "
            f"every day and uses what they say now. When one changes, he checks the open claims again.</p><ul>{rows}</ul>"
            "<form method=post action='/dashboard/salearb/policy' style='margin:0 0 14px'><button class=sec name=action value=pages>"
            "Read them now</button></form>")
