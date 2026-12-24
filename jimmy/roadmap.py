"""Settings > Roadmap (Marc, Dec 22: "Add the roadmap to a page in the settings with an outline how each thing works,
and then we will keep that updated").

docs/roadmap.md is the only list. This module reads it and draws two things from it:
* /dashboard/settings/roadmap  Owners only (it covers Owner-only plans, like the company financials): each item with
                               what it does, who uses it, the steps, what's built so far and what's still to decide.
* "Coming next" on What Jimmy does (overview.py): only items with a "Public line", because /about needs no sign-in.

How to change the roadmap is written at the top of docs/roadmap.md. tests/test_roadmap.py checks its layout."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "roadmap.md"
PLANNED, PARTLY, BUILT = "Planned", "Partly built", "Built"
STATUSES = {PLANNED: "info", PARTLY: "warn", BUILT: "ok"}  # status -> pill color (settingshome.LEVELS)
FIELDS = ("Status", "When", "Asked by", "In short", "Who uses it", "See it", "Public line")
HOW, SO_FAR, DECIDE, NOTES = "How it works", "Built so far", "Still to decide", "Notes for the build"
PARTS = (HOW, SO_FAR, DECIDE, NOTES)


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


@lru_cache(maxsize=1)
def load() -> tuple[str, list[Entry]]:
    """The file ships with the code, so it only changes with an update."""
    return parse(DOC.read_text(encoding="utf-8"))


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
    from .settingshome import pill
    f, p = e.fields, e.parts
    h = [f"<details id={e.slug}><summary><span class=t><b>{escape(e.title)}</b>{pill(STATUSES.get(e.status, 'info'), e.status)}"
         f"<span class=wh>{escape(f.get('When', ''))}</span></span><p>{escape(f.get('In short', ''))}</p>"
         "<span class=more><span class=o>How it works &rsaquo;</span><span class=c>Close</span></span></summary><div class=in>",
         f"<p><b>Who uses it:</b> {escape(f.get('Who uses it', ''))}</p><h4>{HOW}</h4>{_list('ol', p.get(HOW, []))}"]
    if p.get(SO_FAR):
        h.append(f"<h4>{SO_FAR}</h4>{_list('ul', p[SO_FAR])}")
    if e.links:
        h.append("<p><b>See it:</b> " + " · ".join(f"<a href='/dashboard{escape(path)}'>{escape(name)}</a>"
                                                    for name, path in e.links) + "</p>")
    if p.get(DECIDE):
        h.append(f"<div class=dec><h4>{DECIDE}</h4>{_list('ul', p[DECIDE])}</div>")
    h.append(f"<p class=muted>Asked for by: {escape(f.get('Asked by', ''))}</p></div></details>")
    return "".join(h)


def page_body() -> str:
    updated, es = load()
    groups = [("Coming up", [e for e in es if e.status != BUILT]), ("Built from this roadmap", [e for e in es if e.status == BUILT])]
    return (f"{CSS}<div class=rm><p class=muted>Updated {escape(updated)}. Tap an item to see how it works. To add or change one, "
            "ask Claude in the Jimmy project; the page changes with the next nightly update.</p>"
            + "".join(f"<h3 class=rg>{escape(t)}</h3>" + "".join(map(_card, items)) for t, items in groups if items)
            + f"</div>{JS}")
