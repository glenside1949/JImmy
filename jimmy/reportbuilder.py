"""Report builder (Marc, Dec 13): under Reports, each person with Prompt Permission tells Jimmy in plain
words what report they want, when, and PDF or CSV ("aging cars every Monday 8am as a PDF"). Jimmy saves
it, builds it from his records (read-only, same rules and spend cap as Ask Jimmy) and emails the file to
that person only: once now, once later, or on a schedule. Each person sees and manages only their own.

The scheduler, the read-only lookups and the spend cap are Ask Jimmy's (askjimmy.py); this file is the
plain-words setup, the PDF/CSV files, the email and the pages.
"""
from __future__ import annotations

import csv
import io
import json
import re
import threading
from datetime import datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from fastapi import Request
from fastapi.responses import Response

from . import askjimmy as A
from .util import SPEECH_JS, local

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .dashboard import User
    from .engine import Jimmy
    from .models import Person, Snapshot

BASE = "/dashboard/reports/builder"

# Examples under the box (Marc: "give the user examples to ask and schedule so they understand").
EXAMPLES_NOW = [
    "Email me a CSV of every car in stock with stock number, year, make, model, days since purchase and where it is",
    "PDF of the cars that could miss this Friday's sale, what's left on each and who has it",
    "CSV of every repair approved last month with car, vendor, amount and who approved it",
    "PDF comparing our vendors over the last 60 days: speed, on-time rate and spend",
]
EXAMPLES_SCHEDULE = [
    "Every Monday at 8am, a PDF of cars in stock over 21 days with holding cost",
    "Every weekday at 7am, a CSV of recon steps due today and who has each one",
    "Every Thursday at 2pm, a PDF of this Friday's Manheim run and which cars are at risk",
    "On the 1st of each month at 9am, a PDF of last month's recon spend per car and days to sale",
]

DAYNAMES = [d.lower() for d in A.DAYS]


# ---- plain words -> a report setup --------------------------------------------------------
SETUP_SYSTEM = """You set up reports for Jimmy, the recon and inventory manager at Glenside Auto Sales. A team member
tells you, in plain words, what report they want, when, and as PDF or CSV. Call set_up_report once with:
- title: 2-6 words, like "Aging cars" or "Friday run".
- prompt: what the report should cover, in full, without the timing or format words.
- fmt: "csv" if they say CSV, spreadsheet or Excel, else "pdf".
- cadence: "now" (one time, right away: the default when no time is given), "once" (one time on a given day),
  "daily", "weekdays", "weekly" or "monthly".
- weekday 0=Monday..6=Sunday (weekly), monthday 1-28 (monthly), run_on YYYY-MM-DD (once), time HH:MM 24-hour Eastern
  (default 07:00). Use 0, 1 and "" for the ones that don't apply.
Today is {today} Eastern."""


def _setup_tool() -> dict:
    return {"name": "set_up_report", "description": "Save the report setup.", "strict": True, "input_schema": {
        "type": "object", "additionalProperties": False,
        "required": ["title", "prompt", "fmt", "cadence", "weekday", "monthday", "run_on", "time"],
        "properties": {"title": {"type": "string"}, "prompt": {"type": "string"},
                       "fmt": {"type": "string", "enum": ["pdf", "csv"]},
                       "cadence": {"type": "string", "enum": ["now", "once", "daily", "weekdays", "weekly", "monthly"]},
                       "weekday": {"type": "integer"}, "monthday": {"type": "integer"},
                       "run_on": {"type": "string"}, "time": {"type": "string"}}}}


def parse(j: "Jimmy", text: str) -> dict:
    """Plain words -> setup, without Claude (sample data, tests, and the fallback)."""
    t = " " + (text or "").strip() + " "
    low = t.lower()
    fmt = "csv" if re.search(r"\b(csv|spreadsheet|excel)\b", low) else "pdf"
    hm = "07:00"
    m = re.search(r"\b(\d{1,2})(?::(\d\d))?\s*(a\.?m\.?|p\.?m\.?)", low) or re.search(r"\bat (\d{1,2}):(\d\d)\b()", low)
    if m:
        h = int(m.group(1)) % 12 if m.group(3) else int(m.group(1))
        h += 12 if m.group(3) and m.group(3).startswith("p") else 0
        hm = f"{min(h, 23):02d}:{int(m.group(2) or 0):02d}"
    day = next((i for i, d in enumerate(DAYNAMES) if re.search(rf"\b{d}s?\b", low)), None)
    md = re.search(r"\b(?:on )?the (\d{1,2})(?:st|nd|rd|th)\b", low)
    today = local(j.cfg, j.now()).date()
    run_on = ""
    if re.search(r"\b(every day|daily|each day|every morning)\b", low):
        cad = "daily"
    elif re.search(r"\b(weekdays?|every weekday|monday (?:to|through|-) friday)\b", low):
        cad = "weekdays"
    elif md and re.search(r"\b(month|monthly)\b", low):
        cad = "monthly"
    elif re.search(r"\b(monthly|every month|each month)\b", low):
        cad, md = "monthly", None
    elif day is not None and re.search(rf"\b(every|each) {DAYNAMES[day]}\b|\b{DAYNAMES[day]}s\b|\bweekly\b", low):
        cad = "weekly"
    elif re.search(r"\bweekly\b|\bevery week\b", low):
        cad, day = "weekly", 0
    elif "tomorrow" in low or (day is not None and (m or re.search(rf"\b(on|this|next) {DAYNAMES[day]}\b", low))):
        cad = "once"
        d = today + timedelta(days=1) if "tomorrow" in low else \
            today + timedelta(days=(day - today.weekday()) % 7 or 7)
        run_on = d.isoformat()
    else:
        cad = "now"
    title = _title(text)
    return {"title": title[:60], "prompt": text.strip(), "fmt": fmt, "cadence": cad,
            "weekday": day or 0, "monthday": int(md.group(1)) if md else 1, "run_on": run_on, "time": hm}


def _title(text: str) -> str:
    """A short name from the words after "of" ("a PDF of cars in stock over 21 days" -> "Cars in stock over 21 days")."""
    t = re.sub(r"\b(every|each|on the \d{1,2}(st|nd|rd|th) of each) (day|weekday|month|monday|tuesday|wednesday|thursday|"
               r"friday|saturday|sunday)s?\b|\b(mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays|daily|weekly|monthly|"
               r"tomorrow)\b|\bat \d{1,2}(:\d\d)?\s*(am|pm)?",
               " ", text or "", flags=re.I)
    m = re.search(r"\b(?:of|comparing|showing|with)\s+(.+)", t, re.I)
    core = m.group(1) if m else re.sub(r"^\W*(email me|send me|give me)?\s*\b(a|an|the)?\b\s*\b(pdf|csv)?\b\s*", "", t, flags=re.I)
    core = re.split(r",|\.|;|:|\s+and (who|which|what)\b|\s+with\b|\s+and who\b|\s+as an?\b|\s+as (pdf|csv)\b", core, flags=re.I)[0]
    core = re.sub(r"^(the|our|all)\s+", "", core.strip(), flags=re.I)
    words = core.split()[:6]
    return (" ".join(words)[:1].upper() + " ".join(words)[1:]) if words else "My report"


def understand(j: "Jimmy", who: "Person", text: str) -> dict:
    """Plain words -> setup: Claude when it's connected, else parse(). Cost counts toward the cap."""
    cl = A.client(j)
    if isinstance(cl, A.FakeClaude) or A.over_cap(j):
        return parse(j, text)
    try:
        today = local(j.cfg, j.now()).strftime("%A %Y-%m-%d %-I:%M %p")
        resp = cl.beta.messages.create(
            model=j.cfg.anthropic_model, max_tokens=4000, output_config={"effort": "low"},
            system=SETUP_SYSTEM.format(today=today), tools=[_setup_tool()],
            messages=[{"role": "user", "content": f"<request>\n{text[:2000]}\n</request>"}],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        A._add_cost(j, resp.usage)
        use = next((b for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
        if use is not None and resp.stop_reason != "refusal":
            return dict(use.input)
    except Exception as e:  # noqa: BLE001
        j.db.log("askjimmy_error", person=who.name, where="report builder setup", error=repr(e)[:300])
    return parse(j, text)


def create(j: "Jimmy", snap: "Snapshot", who: "Person", text: str) -> tuple[int, str, bool]:
    """Save a report from plain words. Returns (report id, message, build it now)."""
    if not text.strip():
        raise ValueError("Tell Jimmy what report you want.")
    s = understand(j, who, text)
    now_ = s.get("cadence") == "now"
    vals = {"kind": "builder", "title": s.get("title"), "prompt": s.get("prompt") or text,
            "fmt": s.get("fmt"), "cadence": "once" if now_ else s.get("cadence"),
            "weekday": s.get("weekday") or 0, "monthday": s.get("monthday") or 1, "at": s.get("time"),
            "run_on": local(j.cfg, j.now()).date().isoformat() if now_ else s.get("run_on")}
    if now_:
        vals["at"] = local(j.cfg, j.now()).strftime("%H:%M")
    rid, msg = A.save_report(j, snap, who, vals)
    if now_:
        A.set_active(j, rid, who, False)  # the scheduler leaves it alone: it's built right now
        rep = A.report(j, rid) or {}
        msg = f"Building “{rep.get('title')}” now as a {str(rep.get('fmt')).upper()}. It'll be in your email in a minute or two."
    return rid, msg, now_


def form_vals(data: Any) -> dict:
    return {"kind": "builder", "_changed": True, "title": str(data.get("title", "")),
            "prompt": str(data.get("prompt", "")), "fmt": str(data.get("fmt", "pdf")),
            "cadence": str(data.get("cadence", "")), "weekday": str(data.get("weekday", "0")) or "0",
            "monthday": str(data.get("monthday", "1")) or "1", "at": str(data.get("at", "")),
            "run_on": str(data.get("run_on", ""))}


# ---- building and sending ---------------------------------------------------------------------
def run_and_send(j: "Jimmy", snap: "Snapshot", who: "Person", rep: dict) -> A.Answer:
    ans = A.ask(j, who, rep["prompt"], "schedule", rep["id"], fmt=rep.get("fmt") or "pdf", when=A.when_text(rep))
    send_file(j, who, rep, ans)
    return ans


def start_now(j: "Jimmy", who: "Person", rid: int) -> None:
    """Build and email one report right away (in the background, so the page comes back at once)."""
    rep = A.report(j, rid)
    if rep is None:
        return

    def go() -> None:
        try:
            run_and_send(j, j.k.snapshot(), who, rep)
        except Exception as e:  # noqa: BLE001
            j.db.log("askjimmy_error", person=who.name, where="report builder", report_id=rid, error=repr(e)[:300])
    from sqlalchemy import update
    with j.db.engine.begin() as c:
        c.execute(update(A.ask_reports).where(A.ask_reports.c.id == rid).values(last_run=j.now()))
    if getattr(j, "ask_sync", False):
        go()
    else:
        threading.Thread(target=go, daemon=True).start()


def table_of(run: dict) -> dict:
    try:
        t = json.loads(run.get("table_json") or "{}") or {}
    except ValueError:
        t = {}
    if t.get("columns"):
        return t
    tables = _md_tables(run.get("answer") or "")  # no lookup table: use the report's own table
    return tables[0] if tables else {"title": "Report", "columns": ["Report"],
                                     "rows": [[ln] for ln in A.plain(run.get("answer") or "").splitlines() if ln.strip()]}


def _md_tables(md: str) -> list[dict]:
    out, cur = [], []
    for ln in (md or "").splitlines() + [""]:
        if ln.strip().startswith("|"):
            cur.append([c.strip() for c in ln.strip().strip("|").split("|")])
        elif cur:
            rows = [r for r in cur if not all(re.fullmatch(r":?-{2,}:?", c or "-") for c in r)]
            if rows:
                out.append({"title": "Table", "columns": rows[0], "rows": rows[1:]})
            cur = []
    return out


def _cell(v: Any) -> str:
    return "" if v is None else (f"{v:,.2f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v))


def make_csv(run: dict) -> bytes:
    t = table_of(run)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(t["columns"])
    for r in t["rows"]:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8-sig")  # opens cleanly in Excel


def make_pdf(j: "Jimmy", run: dict, title: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    t = table_of(run) if run.get("table_json") else None
    wide = bool(t and len(t["columns"]) > 7)
    size = landscape(letter) if wide else letter
    buf = io.BytesIO()
    m = 0.5 * inch
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=m, rightMargin=m, topMargin=m, bottomMargin=m,
                            title=title, author="Jimmy, Glenside Auto Sales")
    navy = colors.HexColor("#14365d")
    st = {"h": ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=navy),
          "sub": ParagraphStyle("sub", fontName="Helvetica", fontSize=8.5, leading=11, textColor=colors.HexColor("#555555")),
          "lead": ParagraphStyle("lead", fontName="Helvetica-Bold", fontSize=11, leading=15, spaceBefore=8, spaceAfter=4),
          "h3": ParagraphStyle("h3", fontName="Helvetica-Bold", fontSize=11.5, leading=15, textColor=navy, spaceBefore=10,
                               spaceAfter=3),
          "p": ParagraphStyle("p", fontName="Helvetica", fontSize=9.5, leading=13),
          "li": ParagraphStyle("li", fontName="Helvetica", fontSize=9.5, leading=13, leftIndent=12, bulletIndent=2),
          "cell": ParagraphStyle("c", fontName="Helvetica", fontSize=7.5, leading=9),
          "hcell": ParagraphStyle("hc", fontName="Helvetica-Bold", fontSize=7.5, leading=9)}

    def inline(s: str) -> str:
        s = escape(s)
        return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`([^`]*)`", r"\1", s))

    def grid(cols: list, rows: list) -> Table:
        data = [[Paragraph(inline(str(c)), st["hcell"]) for c in cols]]
        data += [[Paragraph(inline(_cell(v)), st["cell"]) for v in r] for r in rows]
        width = size[0] - 2 * m
        tb = Table(data, colWidths=[width / max(len(cols), 1)] * len(cols), repeatRows=1)
        tb.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8ced8")),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
                                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8f9fb")]),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
        return tb

    when = local(j.cfg, run.get("done_ts") or run.get("ts") or j.now())
    story: list = [Paragraph(escape(f"Glenside Auto Sales · {title}"), st["h"]),
                   Paragraph(escape(f"Made by Jimmy {when:%a %-m/%-d/%Y %-I:%M %p} Eastern · from Jimmy's records, "
                                    f"read-only"), st["sub"])]
    first = True
    lines = (run.get("answer") or "").splitlines() + [""]
    tbl: list[str] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("|"):
            tbl.append(s)
            continue
        if tbl:
            for x in _md_tables("\n".join(tbl)):
                story += [Spacer(1, 4), grid(x["columns"], x["rows"])]
            tbl = []
        if not s:
            continue
        if s.startswith("#"):
            story.append(Paragraph(inline(s.lstrip("#").strip()), st["h3"]))
        elif re.match(r"^[-*•]\s+", s):
            story.append(Paragraph(inline(re.sub(r"^[-*•]\s+", "", s)), st["li"], bulletText="•"))
        else:
            story.append(Paragraph(inline(s), st["lead"] if first else st["p"]))
        first = False
    if t and t.get("columns"):
        story += [Paragraph(escape(t.get("title") or "Data") + f" <font size=8 color='#777777'>({len(t['rows'])} rows"
                            + (", first ones only" if t.get("truncated") else "") + ")</font>", st["h3"]),
                  grid(t["columns"], t["rows"])]

    def footer(canvas: Any, doc_: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(m, 0.3 * inch, "Glenside Auto Sales · Since 1949!")
        canvas.drawRightString(size[0] - m, 0.3 * inch, f"page {doc_.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def filename(rep_or_title: Any, run: dict, fmt: str) -> str:
    title = rep_or_title if isinstance(rep_or_title, str) else rep_or_title.get("title") or "report"
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:40] or "report"
    return f"{slug}-{(run.get('ts') or datetime.now()).strftime('%Y-%m-%d')}.{fmt}"


def send_file(j: "Jimmy", who: "Person", rep: dict, ans: A.Answer) -> bool:
    """Email the report to the person who built it, and nobody else. Goes out in read-only mode and on
    sample data too, like Ask Jimmy answers (it only reads, and only goes to its owner)."""
    if who.kind != "team" or not A.has_permission(j, who):
        j.db.log("askjimmy_builder_blocked", person=who.name, report_id=rep["id"], reason="no Prompt Permission")
        return False
    to = who.email or next((e for e in (j.cfg.owner_emails or []) if (who.role or "").lower() == "owner"), "")
    if not to:
        j.db.log("askjimmy_send_failed", person=who.name, channel="email", report_id=rep["id"],
                 error="no email for this person on the Team tab")
        return False
    run = A.get_run(j, ans.run_id) or {}
    fmt = rep.get("fmt") or "pdf"
    when = local(j.cfg, j.now()).strftime("%a %-m/%-d")
    link = j.cfg.public_base_url.rstrip("/") + BASE
    att: list[dict] = []
    if ans.status == "done":
        data = make_csv(run) if fmt == "csv" else make_pdf(j, run, rep["title"])
        att = [{"Name": filename(rep, run, fmt), "Content": data,
                "ContentType": "text/csv" if fmt == "csv" else "application/pdf"}]
        body = (f"{A.summary(ans.text)}\n\nYour report is attached ({fmt.upper()}).\n\n")
    else:
        body = f"Jimmy couldn't build this one: {A.plain(ans.text)}\n\n"
    body += (("You get this " + A.when_text(rep) + ". " if rep.get("cadence") != "once" else "")
             + f"See, change or delete your reports: {link}\n\nJimmy\nGlenside Auto Sales · Since 1949!")
    try:
        ok = A.live_outbox(j, True).send(person=who.name, channel="email", to=to, body=body,
                                         subject=f"Jimmy report: {rep['title']} ({when})", kind="ask_jimmy",
                                         count_toward_cap=False, attachments=att)
    except Exception as e:  # noqa: BLE001
        j.db.log("askjimmy_send_failed", person=who.name, channel="email", report_id=rep["id"], error=repr(e)[:300])
        return False
    j.db.log("askjimmy_builder_sent", person=who.name, report_id=rep["id"], run_id=ans.run_id, title=rep["title"],
             fmt=fmt, status=ans.status, sent=bool(ok), rows=len(table_of(run)["rows"]) if att else 0)
    return bool(ok)


# ---- pages ---------------------------------------------------------------------------------
CSS = """<style>
.rb textarea{width:100%;box-sizing:border-box;font-size:17px;font-family:inherit;padding:12px;border:1px solid #ccd;
border-radius:10px;min-height:96px;resize:vertical}.rb .row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px}
.hint{font-size:13px;color:#666}.ex2{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
@media(max-width:700px){.ex2{grid-template-columns:1fr}}.ex2 h4{margin:0 0 6px;color:#14365d;font-size:14px}
button.ex{display:block;width:100%;text-align:left;background:#f4f6f9;color:#14365d;border:1px solid #dde3ea;border-radius:9px;
padding:9px 11px;margin:0 0 7px;font-size:14px;font-weight:500;line-height:1.3;cursor:pointer}button.ex:hover{background:#e8edf4}
.tag.on{background:#e8f5e9;color:#1b5e20}.tag.off{background:#eee;color:#777}.fmt{font-weight:700;font-size:12px;padding:2px 7px;
border-radius:6px;background:#14365d;color:#fff}.acts{display:inline-flex;gap:6px;flex-wrap:wrap;align-items:center}
.acts form{display:inline;margin:0}.acts a,.acts button,.acts button.del{font-size:13px;padding:6px 10px;margin:0;width:auto}a.sb{display:inline-block;background:#fff;color:#14365d;
border:1px solid #14365d;border-radius:8px;text-decoration:none;font-weight:600}button.del{background:#fff;color:#c62828;
border:1px solid #c62828}.f2{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:700px){.f2{grid-template-columns:1fr}}
.f2 label,.fl{display:block;font-size:13px;color:#555;font-weight:600}.f2 select,.f2 input{width:100%;font-size:15px;padding:8px;
border:1px solid #ccd;border-radius:8px;box-sizing:border-box;margin-top:3px;background:#fff}
label.cb{display:inline-block;margin:4px 14px 4px 0;font-size:14px;font-weight:400;color:#222}
#working{display:none;margin-left:6px;color:#14365d;font-weight:600}.busy #working{display:inline}
</style>"""

JS = """<script>document.querySelectorAll('button.ex').forEach(function(b){b.addEventListener('click',function(){
var t=document.getElementById('rbtext');t.value=b.textContent;t.focus();window.scrollTo({top:0,behavior:'smooth'})})});
document.querySelectorAll('form.rbf').forEach(function(f){f.addEventListener('submit',function(){f.classList.add('busy');
var b=f.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='Working…'}})});
document.querySelectorAll('form.delf').forEach(function(f){f.addEventListener('submit',function(e){
if(!window.confirm('Delete this report? Past copies stay in your email.'))e.preventDefault()})})</script>"""


def _t(j: "Jimmy", ts: datetime | None, fmt: str = "%a %-m/%-d %-I:%M %p") -> str:
    return local(j.cfg, ts).strftime(fmt) if ts else "-"


def _acts(rep: dict, edit: bool = True) -> str:
    rid = rep["id"]
    return (f"<span class=acts>{f'<a class=sb href={chr(39)}{BASE}/{rid}{chr(39)}>Edit</a>' if edit else ''}"
            f"<form method=post action='{BASE}/{rid}/act'><input type=hidden name=action value=run>"
            f"<button class=sec>Send now</button></form>"
            f"<form method=post action='{BASE}/{rid}/act' class=delf><input type=hidden name=action value=delete>"
            f"<button class=del>Delete</button></form></span>")


def main_page(j: "Jimmy", u: "User", flash: str = "", text: str = "") -> str:
    from .dashboard import page
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    box = (f"<div class='card rb'><form class=rbf method=post action='{BASE}'>"
           f"<label class=fl for=rbtext style='font-size:15px;color:#14365d'>Tell Jimmy what report you want, when, and PDF or CSV</label>"
           f"<textarea id=rbtext name=text required placeholder='For example: every Monday at 8am, a PDF of cars in stock "
           f"over 21 days with holding cost'>{escape(text)}</textarea>"
           f"<div class=row><button type=submit>Build my report</button><span id=working>Jimmy is setting it up…</span></div>"
           f"</form><p class=hint>Type it or tap the mic and say it. No time given = Jimmy builds it now and emails it to "
           f"you. Say a day and time to schedule it. Reports go only to you, at {escape(u.person.email or u.email)}. "
           f"Jimmy only reads; he can't change anything."
           + (" Reports still email you while Jimmy is in read-only mode." if j.cfg.read_only else "") + "</p>"
           f"<div class=ex2><div><h4>Get one now</h4>"
           + "".join(f"<button type=button class=ex>{escape(x)}</button>" for x in EXAMPLES_NOW)
           + "</div><div><h4>Schedule it</h4>"
           + "".join(f"<button type=button class=ex>{escape(x)}</button>" for x in EXAMPLES_SCHEDULE)
           + "</div></div><p class=hint>Tap an example to put it in the box, change it if you like, then Build my report."
             "</p></div>")
    mine = A.reports(j, u.name, kind="builder")
    rows = "".join(
        f"<tr><td><b>{escape(r['title'])}</b><br><small class=muted>{escape(r['prompt'][:110])}"
        f"{'…' if len(r['prompt']) > 110 else ''}</small></td><td><span class=fmt>{escape((r['fmt'] or 'pdf').upper())}</span></td>"
        f"<td>{escape(A.when_text(r))}</td><td><small>{_t(j, r['next_run']) if r['active'] else '-'}</small></td>"
        f"<td><span class='tag {'on' if r['active'] else 'off'}'>"
        f"{'On' if r['active'] else ('Sent' if r['cadence'] == 'once' and r['last_run'] else ('Done' if r['cadence'] == 'once' else 'Stopped'))}"
        f"</span></td><td>{_acts(r)}</td></tr>" for r in reversed(mine))
    reps = (f"<h3>My reports</h3><div class=tw><table><tr><th>Report</th><th>File</th><th>When (Eastern)</th>"
            f"<th>Next</th><th></th><th></th></tr>{rows}</table></div>") if rows else (
        "<h3>My reports</h3><p class=muted>None yet. Tell Jimmy what you want above, or tap an example.</p>")
    ids = {r["id"]: r for r in mine}
    past = [r for r in A.runs(j, u.name, limit=60) if r.get("report_id") in ids][:20]
    prow = "".join(
        f"<tr><td style='white-space:nowrap'><small>{_t(j, r['ts'])}</small></td><td>{escape(ids[r['report_id']]['title'])}"
        f"<br><small class=muted>{escape(A.summary(r['answer'] or '')[:140])}</small></td><td class=acts>"
        + (f"<a class=sb href='{BASE}/file/{r['id']}.pdf'>PDF</a><a class=sb href='{BASE}/file/{r['id']}.csv'>CSV</a>"
           if r["status"] == "done" else ("<span class=tag>building…</span>" if r["status"] == "running"
                                          else f"<span class='tag late'>{escape(r['status'])}</span>"))
        + "</td></tr>" for r in past)
    hist = (f"<h3>Sent to you</h3><div class=tw><table><tr><th>When</th><th>Report</th><th>Download</th></tr>{prow}"
            f"</table></div>") if prow else ""
    return page("Report builder", "Reports · tell Jimmy what you want; he emails it to you as a PDF or CSV",
                f"{CSS}{f}{box}{reps}{hist}{SPEECH_JS}{JS}")


def edit_page(j: "Jimmy", u: "User", rep: dict, flash: str = "") -> str:
    from .dashboard import page
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    cads = [("once", "One time")] + A.CADENCES
    cad = "".join(f"<option value={k}{' selected' if k == rep.get('cadence') else ''}>{v}</option>" for k, v in cads)
    days = "".join(f"<option value={i}{' selected' if i == int(rep.get('weekday') or 0) else ''}>{d}</option>"
                   for i, d in enumerate(A.DAYS))
    at = A._at(rep.get("at")).strftime("%H:%M")
    times = "".join(
        f"<option value='{m // 60:02d}:{m % 60:02d}'{' selected' if f'{m // 60:02d}:{m % 60:02d}' == at else ''}>"
        f"{datetime(2026, 1, 5, m // 60, m % 60).strftime('%-I:%M %p')}</option>" for m in range(5 * 60, 21 * 60 + 1, 15))
    fmts = "".join(f"<label class=cb><input type=radio name=fmt value={k}{' checked' if (rep.get('fmt') or 'pdf') == k else ''}>"
                   f" {lbl}</label>" for k, lbl in (("pdf", "PDF"), ("csv", "CSV (opens in Excel)")))
    run_on = rep.get("run_on") or local(j.cfg, j.now()).date().isoformat()
    form = (f"<form method=post action='{BASE}/{rep['id']}' class='card rb'>"
            f"<label class=fl>Title</label><div class=f2 style='grid-template-columns:1fr'><input type=text name=title "
            f"value='{escape(rep.get('title') or '')}' required></div>"
            f"<label class=fl style='margin-top:10px'>What the report covers</label>"
            f"<textarea name=prompt required>{escape(rep.get('prompt') or '')}</textarea>"
            f"<p class=fl style='margin-top:10px'>File</p>{fmts}"
            f"<div class=f2 style='margin-top:8px'><label>How often<select name=cadence>{cad}</select></label>"
            f"<label>Time (Eastern)<select name=at>{times}</select></label>"
            f"<label>Date (one time)<input type=date name=run_on value='{escape(run_on)}'></label>"
            f"<label>Day (weekly)<select name=weekday>{days}</select></label>"
            f"<label>Day of month (monthly)<input type=number data-mic=1 name=monthday min=1 max=28 value='{int(rep.get('monthday') or 1)}'></label></div>"
            f"<p style='margin-top:14px'><button>Save changes</button></p></form>")
    status = (f"<p class=meta>{escape(A.when_text(rep))} (Eastern) · {escape((rep.get('fmt') or 'pdf').upper())} by email to you"
              + (f" · next {_t(j, rep['next_run'])}" if rep["active"] else " · not scheduled") + "</p>")
    toggle = ""
    if rep.get("cadence") != "once":
        toggle = (f"<form method=post action='{BASE}/{rep['id']}/act'>"
                  f"<input type=hidden name=action value={'stop' if rep['active'] else 'resume'}>"
                  f"<button class=sec>{'Pause it' if rep['active'] else 'Turn it back on'}</button></form>")
    head = (f"<div class=card><b style='font-size:18px'>{escape(rep['title'])}</b>{status}"
            f"<div class=acts>{_acts(rep, edit=False)} {toggle}</div></div>")
    return page("Edit report", "Report builder · change what it covers, when, or PDF / CSV",
                f"{CSS}{f}{head}{form}<p><a href='{BASE}'>← Report builder</a></p>{SPEECH_JS}{JS}")


def register(app: "FastAPI", j: "Jimmy", need: Callable, go: Callable, edited: Callable) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse

    from .dashboard import adapt

    def who(req: Request):
        snap, u = need(req)
        if not u.prompt:
            raise HTTPException(404)
        return snap, u

    def mine(u: "User", rid: int) -> dict:
        rep = A.report(j, rid)
        if rep is None or rep.get("kind") != "builder" or rep["person"] != u.name:
            raise HTTPException(404)
        return rep

    @app.get(BASE, response_class=HTMLResponse)
    def rb_home(req: Request, msg: str = "", text: str = "") -> str:
        snap, u = who(req)
        return adapt(j, main_page(j, u, msg, text), u, "/reports/builder")

    @app.post(BASE)
    async def rb_new(req: Request) -> Response:
        snap, u = who(req)
        text = str((await req.form()).get("text", "")).strip()
        edited(u, "report builder", {"text": text}, req)
        from starlette.concurrency import run_in_threadpool
        try:
            rid, msg, now_ = await run_in_threadpool(create, j, snap, u.person, text)
        except ValueError as e:
            return go(BASE, str(e))
        if now_:
            start_now(j, u.person, rid)
        return go(BASE, msg)

    @app.get(BASE + "/{rid}", response_class=HTMLResponse)
    def rb_edit(req: Request, rid: int, msg: str = "") -> str:
        snap, u = who(req)
        return adapt(j, edit_page(j, u, mine(u, rid), msg), u, "/reports/builder")

    @app.post(BASE + "/{rid}")
    async def rb_save(req: Request, rid: int) -> Response:
        snap, u = who(req)
        mine(u, rid)
        data = await req.form()
        edited(u, "report builder", {k: str(v) for k, v in data.items()}, req)
        try:
            _, msg = A.save_report(j, snap, u.person, form_vals(data), rid)
        except ValueError as e:
            return go(f"{BASE}/{rid}", str(e))
        return go(BASE, msg)

    @app.post(BASE + "/{rid}/act")
    async def rb_act(req: Request, rid: int) -> Response:
        snap, u = who(req)
        rep = mine(u, rid)
        action = str((await req.form()).get("action", ""))
        edited(u, "report builder", {"action": action, "report": rep["title"]}, req)
        if action == "delete":
            return go(BASE, A.delete_report(j, rid, u.person))
        if action == "run":
            start_now(j, u.person, rid)
            return go(BASE, f"Building “{rep['title']}” now. It'll be in your email in a minute or two.")
        if action in ("stop", "resume"):
            return go(f"{BASE}/{rid}", A.set_active(j, rid, u.person, action == "resume"))
        raise HTTPException(400)

    @app.get(BASE + "/file/{run_id}.{ext}")
    def rb_file(req: Request, run_id: int, ext: str) -> Response:
        snap, u = who(req)
        run = A.get_run(j, run_id)
        if run is None or run["person"] != u.name or ext not in ("pdf", "csv") or run["status"] != "done":
            raise HTTPException(404)
        rep = A.report(j, run["report_id"]) if run.get("report_id") else None
        title = rep["title"] if rep else "Report"
        data = make_csv(run) if ext == "csv" else make_pdf(j, run, title)
        return Response(data, media_type="text/csv" if ext == "csv" else "application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename(title, run, ext)}"'})
