"""Settings > Roadmap (Marc, Dec 22: "Add the roadmap to a page in the settings with an outline how each thing works,
and then we will keep that updated").

docs/roadmap.md is the only list. This module reads it and draws two things from it:
* /dashboard/settings/roadmap  Owners only (it covers Owner-only plans, like the company financials): each item with
                               what it does, who uses it, the steps, what's built so far and what's still to decide.
* "Coming next" on What Jimmy does (overview.py): only items with a "Public line", because /about needs no sign-in.

A change to that file shows on both pages minutes after it's merged, with no release (Marc, Dec 25: "The road map should
be able to be updated anytime without disrupting the platform"). GitHub sends the merged text to POST /admin/roadmap
(.github/workflows/roadmap.yml, scripts/publish_roadmap.py), and publish() keeps it in the database. The copy that
shipped with the code is used when nothing was sent yet, or when the saved text can't be read.

How to change the roadmap is written at the top of docs/roadmap.md. tests/test_roadmap.py checks its layout."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .db import DB
    from .engine import Jimmy

DOC = Path(__file__).resolve().parent.parent / "docs" / "roadmap.md"
PLANNED, PARTLY, BUILT = "Planned", "Partly built", "Built"
STATUSES = {PLANNED: "info", PARTLY: "warn", BUILT: "ok"}  # status -> pill color (settingshome.LEVELS)
FIELDS = ("Status", "When", "Asked by", "In short", "Who uses it", "See it", "Public line")
HOW, SO_FAR, DECIDE, NOTES = "How it works", "Built so far", "Still to decide", "Notes for the build"
PARTS = (HOW, SO_FAR, DECIDE, NOTES)
KEY = "roadmap:text"  # the text GitHub sent last
MAX_CHARS = 200_000
_db: "DB | None" = None


@dataclass
class Entry:
    title: str
    fields: dict[str, str] = field(default_factory=dict)
    parts: dict[str, list[str]] = field(default_factory=dict)  # the list under each ### heading (not the build notes)

    @property
    def status(self) -> str:
        return self.fields.get("Status", "")

    @property
    def slug(self) -> str:
        return re.sub(r"[^a-z0-9]+", "-", self.title.lower().replace("'", "")).strip("-")

    @property
    def links(self) -> list[tuple[str, str]]:
        """See it: "Office > Titles = /titles; ..." -> [(name, dashboard path)]"""
        out = []
        for bit in filter(None, (b.strip() for b in self.fields.get("See it", "").split(";"))):
            name, _, path = bit.partition(" = ")
            out.append((name.strip(), path.strip()))
        return out


def parse(text: str) -> tuple[str, list[Entry]]:
    """(the Updated date, every item in the file's order)."""
    m = re.search(r"^Updated: (.+)$", text, re.M)
    entries: list[Entry] = []
    part = ""
    for line in text.splitlines():
        if line.startswith("## "):
            entries.append(Entry(line[3:].strip()))
            part = ""
        elif not entries:
            continue
        elif line.startswith("### "):
            part = line[4:].strip()
            entries[-1].parts.setdefault(part, [])
        elif part == NOTES:
            continue
        elif not part and (f := re.match(r"- ([A-Z][\w ]*): (.+)", line)):
            entries[-1].fields[f.group(1)] = f.group(2).strip()
        elif part and (li := re.match(r"(?:-|\d+\.) (.+)", line)):
            entries[-1].parts[part].append(li.group(1).strip())
    return (m.group(1).strip() if m else ""), entries


def problems(text: str) -> list[str]:
    """What's wrong with the layout. A mistyped line would quietly drop off the page, so it's refused instead."""
    updated, es = parse(text)
    out = [] if re.fullmatch(r"[A-Z][a-z]+ \d{1,2}, \d{4}", updated) else ["the Updated date is missing or mistyped"]
    if not es:
        return out + ["no items"]
    if len({e.slug for e in es}) != len(es):
        out.append("two items have the same title")
    for e in es:
        def bad(what: str) -> None:
            out.append(f"{e.title}: {what}")
        if e.status not in STATUSES:
            bad(f"Status is '{e.status}'")
        for k in sorted(set(e.fields) - set(FIELDS)):
            bad(f"unknown line '{k}'")
        for k in ("When", "Asked by", "In short", "Who uses it"):
            if not e.fields.get(k):
                bad(f"no '{k}' line")
        for k in sorted(set(e.parts) - set(PARTS)):
            bad(f"unknown heading '{k}'")
        if len(e.parts.get(HOW, [])) < 3:
            bad(f"'{HOW}' needs at least 3 steps")
        if e.status == PLANNED and (e.links or SO_FAR in e.parts):
            bad(f"Planned, but it has a '{SO_FAR}' or 'See it'")
        if e.status in (PARTLY, BUILT) and not e.links:
            bad("no 'See it' line")
        if e.status == PARTLY and not e.parts.get(SO_FAR):
            bad(f"nothing under '{SO_FAR}'")
        for name, path in e.links:
            if not name or not re.fullmatch(r"(/[a-z0-9-]+)+", path):
                bad(f"'See it' link '{path}'")
    part = ""
    for line in text.partition("\n## ")[2].splitlines():  # the page shows one line per step
        if line.startswith(("## ", "### ")):
            part = line
        elif part != f"### {NOTES}" and line.startswith(" "):
            out.append(f"a step or question runs onto a second line: '{line.strip()[:60]}'")
    return out


def use(db: "DB") -> None:
    """At startup: where the text GitHub sends is kept."""
    global _db
    _db = db


def text() -> str:
    """The newest roadmap: what GitHub sent last, or the copy that shipped with the code."""
    try:
        live = _db.get(KEY) if _db is not None else None
    except Exception:  # noqa: BLE001 - /about has to open even when the database doesn't answer
        live = None
    return live if live and not _problems(live) else DOC.read_text(encoding="utf-8")


@lru_cache(maxsize=4)
def _problems(text: str) -> tuple[str, ...]:
    return tuple(problems(text))


def publish(j: "Jimmy", new: str, sha: str = "") -> tuple[bool, list[str]]:
    """GitHub sent the merged file: (did it change, what's wrong with it). Nothing is saved when something is wrong."""
    if len(new) > MAX_CHARS:
        return False, ["the file is too long"]
    if wrong := problems(new):
        j.db.log("roadmap_refused", sha=sha[:40], problems=wrong[:5])
        return False, wrong
    if j.db.get(KEY) == new:
        return False, []
    j.db.put(KEY, new)
    from . import help as help_
    help_.forget_docs()  # the Help box answers owners from the roadmap too
    j.db.log("roadmap_updated", sha=sha[:40], updated=parse(new)[0], items=len(parse(new)[1]))
    return True, []


@lru_cache(maxsize=4)
def _parsed(text: str) -> tuple[str, list[Entry]]:
    return parse(text)


def load() -> tuple[str, list[Entry]]:
    return _parsed(text())


def coming() -> list[tuple[str, str]]:
    """What isn't finished and may be shown without a sign-in: [(title, one line)]."""
    return [(e.title, e.fields["Public line"]) for e in load()[1] if e.status != BUILT and e.fields.get("Public line")]


def summary() -> str:
    """The Settings card's status words."""
    es = load()[1]
    n = {s: sum(1 for e in es if e.status == s) for s in STATUSES}
    return f"{n[PLANNED]} planned · {n[PARTLY]} partly built · {n[BUILT]} built"


CSS = """<style>.rm{max-width:860px}.rm h3.rg{margin:20px 2px 8px}.rm details{background:#fff;border:1px solid #e1e4e8;border-radius:12px;
margin:0 0 10px;scroll-margin-top:90px}.rm summary{cursor:pointer;list-style:none;padding:14px 16px}
.rm summary::-webkit-details-marker{display:none}.rm summary .t{display:flex;gap:8px 10px;align-items:center;flex-wrap:wrap}
.rm summary .t>b{font-size:17px}.rm summary .st{margin:0}.rm summary .wh{color:#5b616b;font-size:13px}
.rm summary p{margin:6px 0 0;color:#33373d;font-size:15px;line-height:1.5}
.rm summary .more{color:#c62828;font-size:14px;font-weight:600;display:inline-block;margin-top:6px}
.rm details[open] .more .o,.rm details:not([open]) .more .c{display:none}
.rm .in{padding:2px 16px 14px;border-top:1px solid #f0f1f3;font-size:15px;line-height:1.5}.rm h4{margin:14px 0 4px;font-size:15px}
.rm .in ol,.rm .in ul{margin:0;padding-left:22px}.rm .in li{margin:0 0 6px}.rm .in p{margin:10px 0 0}
.rm .dec{background:#fff8e1;border-radius:10px;padding:1px 14px 8px;margin-top:14px}</style>"""
# a link to one item (the search on the Settings home, a link in a message) opens it
JS = """<script>(function(){function o(){var d=location.hash.length>1&&document.getElementById(location.hash.slice(1));
if(d&&d.tagName==='DETAILS'){d.open=true;d.scrollIntoView()}}addEventListener('hashchange',o);o()})();</script>"""


def _list(tag: str, items: list[str]) -> str:
    return f"<{tag}>" + "".join(f"<li>{escape(i)}</li>" for i in items) + f"</{tag}>"


def _card(e: Entry) -> str:
    from .dashboard import NAV
    from .settingshome import pill
    pages = {path for path, *_ in NAV}  # the text can be newer than the code: no link to a page that isn't here yet
    links = [(name, path) for name, path in e.links if path in pages]
    f, p = e.fields, e.parts
    h = [f"<details id={e.slug}><summary><span class=t><b>{escape(e.title)}</b>{pill(STATUSES.get(e.status, 'info'), e.status)}"
         f"<span class=wh>{escape(f.get('When', ''))}</span></span><p>{escape(f.get('In short', ''))}</p>"
         "<span class=more><span class=o>How it works &rsaquo;</span><span class=c>Close</span></span></summary><div class=in>",
         f"<p><b>Who uses it:</b> {escape(f.get('Who uses it', ''))}</p><h4>{HOW}</h4>{_list('ol', p.get(HOW, []))}"]
    if p.get(SO_FAR):
        h.append(f"<h4>{SO_FAR}</h4>{_list('ul', p[SO_FAR])}")
    if links:
        h.append("<p><b>See it:</b> " + " · ".join(f"<a href='/dashboard{escape(path)}'>{escape(name)}</a>"
                                                    for name, path in links) + "</p>")
    if p.get(DECIDE):
        h.append(f"<div class=dec><h4>{DECIDE}</h4>{_list('ul', p[DECIDE])}</div>")
    h.append(f"<p class=muted>Asked for by: {escape(f.get('Asked by', ''))}</p></div></details>")
    return "".join(h)


def page_body() -> str:
    updated, es = load()
    groups = [("Coming up", [e for e in es if e.status != BUILT]), ("Built from this roadmap", [e for e in es if e.status == BUILT])]
    return (f"{CSS}<div class=rm><p class=muted>Updated {escape(updated)}. Tap an item to see how it works. To add or change one, "
            "ask Claude in the Jimmy project; the page changes a few minutes later.</p>"
            + "".join(f"<h3 class=rg>{escape(t)}</h3>" + "".join(map(_card, items)) for t, items in groups if items)
            + f"</div>{JS}")
