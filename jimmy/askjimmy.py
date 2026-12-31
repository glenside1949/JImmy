"""Ask Jimmy (Marc, Dec 11): "Add claude prompt with scheduler to the dashboard
for 'Prompt Permission' users so they can schedule reports direct from the
system", and "these people should also be able to access it via text and email".

What it is
* A prompt box on the dashboard (/dashboard/ask, with the mic). Ask anything
  about the cars, steps, vendors, estimates, moves, asks and the history log;
  Claude answers from Jimmy's own database with read-only SQL and the vendor
  scorecard, and writes a short report.
* Save any question as a scheduled report: daily, weekdays, weekly on a day,
  or monthly, at a chosen time (Eastern). Delivered by email (Postmark, the
  whole report) and/or a text with a link. Every run is kept on the dashboard.
* By text or email: start a message with "Ask" (or "Report", "Send me ...",
  "Schedule ...", "My reports", "Stop report ..."). Short answers come back in
  the reply; long ones as a summary plus a link (or the full report by email).
  "Send me aging cars every Monday 8am" saves a scheduled report.

Who
* Only people with Prompt Permission. Owners have it by default. It's the
  Team tab's "Prompt Permission" column (Yes/No) or the switch on the People
  page, which only owners see; the People page switch wins.
* Anyone else who starts a message with "Ask" gets a polite no.

Guardrails
* Read-only: SQL must be one SELECT, over an allow-list of tables (no kv,
  sign-in codes or link secrets), run in a read-only transaction with a time
  limit. Managers get events_team (no sign-ins) and no messages table.
  Nothing here writes to Kintone or texts anyone, except delivering a report
  to the people on it, who must be team members with Prompt Permission.
* Never vendor-facing: reports go only to team members with Prompt
  Permission; links open only after dashboard sign-in.
* A monthly AI spend cap (owners set it on the Ask Jimmy page; default
  JIMMY_AI_MONTHLY_CAP, $100). At the cap Ask Jimmy pauses until next month
  or until an owner raises it. Owners get one text at 80%.
* Everything is logged: each question, answer, cost, the SQL Jimmy ran,
  saved/changed/stopped reports and every delivery (events askjimmy_*), and
  every run is kept in ask_runs.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

# ---- tables ---------------------------------------------------------------------------
ask_reports = Table(
    "ask_reports", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False),
    Column("person", String(200), index=True),  # who owns it
    Column("title", String(120)),
    Column("prompt", Text),
    Column("cadence", String(16)),  # daily, weekdays, weekly, monthly
    Column("weekday", Integer),  # 0 = Monday (weekly)
    Column("monthday", Integer),  # 1-28 (monthly)
    Column("at", String(5)),  # HH:MM, Eastern
    Column("email", Boolean),
    Column("text", Boolean),
    Column("recipients", Text),  # JSON list of team names (always includes the owner)
    Column("active", Boolean),
    Column("next_run", DateTime(timezone=True), index=True),
    Column("last_run", DateTime(timezone=True)),
    Column("kind", String(16)),  # "" = Ask Jimmy report, "builder" = Report builder (PDF/CSV to its owner only)
    Column("fmt", String(8)),  # builder: pdf or csv
    Column("run_on", String(10)),  # builder, cadence "once": YYYY-MM-DD (Eastern)
)

ask_runs = Table(
    "ask_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True), nullable=False, index=True),
    Column("person", String(200), index=True),
    Column("channel", String(8)),  # web, sms, email, schedule
    Column("report_id", Integer, index=True),
    Column("prompt", Text),
    Column("answer", Text),
    Column("status", String(16)),  # running, done, error, capped, refused
    Column("cost", Float),
    Column("input_tokens", Integer),
    Column("output_tokens", Integer),
    Column("queries", Text),  # JSON list of {sql, rows, error}
    Column("table_json", Text),  # Report builder: {"title", "columns", "rows"} for the CSV/PDF
    Column("done_ts", DateTime(timezone=True)),
)

# ---- settings -------------------------------------------------------------------------
CADENCES = [("daily", "Every day"), ("weekdays", "Weekdays (Mon-Fri)"), ("weekly", "Weekly"), ("monthly", "Monthly")]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MAX_ROUNDS = 10  # tool calls per question
MAX_ROWS = 200
SMS_INLINE = 480
DEFAULT_CAP = float(os.environ.get("JIMMY_AI_MONTHLY_CAP", "100") or 100)
# $ per million tokens (Claude Opus 5.5): input, output, cache write, cache read
PRICES = {"in": 4.0, "out": 20.0, "cache_write": 5.0, "cache_read": 0.20}

COMMON_TABLES = ["cars_current", "steps_current", "people_current", "estimates", "transport_jobs", "photos",
                 "team_asks", "comments", "asks", "events_team", "cost_lines", "car_locations", "car_reports"]
OWNER_TABLES = ["events", "messages", "stmt_files", "manheim_sales", "manheim_report", "ng_units", "ng_payments", "ng_refloors", "ng_titles", "mh_activity", "car_money", "dj_sales", "dj_payments", "dj_files", "mh_lines", "title_edits", "title_cars", "cost_estimates", "cost_reviews", "month_lists", "profit_recs", "rule_changes"]  # statements: auction + NextGear money, Owners only (Marc, Dec 17); Deal Jacket Closing (Dec 21)
NOTES = {
    # Deal Jacket Closing (jimmy/dealjacket.py, Dec 21): Owners only
    "dj_sales": "Deal Jacket Closing: one row per sale of a car we SOLD. stock, vin, car_id, sold_date, sold_price, "
                "expected (what we should be paid = sold price - auction fees), unapplied (NextGear unapplied funds), "
                "title_in, status open (still owed) / closed (owed $0) / undone (buyer withdrew) / void. Owed = expected - "
                "sum(dj_payments.amount where status='active'). A sale Manheim had already paid when its old Sales file was "
                "uploaded isn't here: count cars sold from manheim_sales. What MANHEIM still owes us is only the open ones whose "
                "manheim_sales row (same vin, sale_ts = manheim_ts) has invoice_status 'UNPAID'; an open one that is 'PAID' there is "
                "money already sent (to NextGear when sell_fee is null), not seen by Jimmy yet",
    "dj_payments": "payments received for dj_sales (sale_id; NULL = a receipt line not matched to a car yet): paid_date, "
                   "amount, unapplied, kind (Manheim, NextGear, ETF, Check, Kintone = paid before Jimmy, Other), reference, "
                   "file_id, status active/void/notours, or money that is NOT a sale's: arb (other Manheim credit), out (we paid "
                   "Manheim, or NextGear paid it for a car we bought), advance (NextGear loan on a car), withdrawal (NextGear "
                   "unapplied funds to our bank, no car). For sale money always filter status='active'. kind NextGear + "
                   "reference 'Manheim paid the floor plan' = worked out for a floored car, not on a report",
    "mh_lines": "every line of Manheim's Payment History (jimmy/mhsheet.py), with or without a car: paid_date, number (payment #), type, "
                "invoice, invoice_date, location, vin, ymm, title_status, charge (we paid Manheim; type Floor plan = NextGear paid it for a car we "
                "bought), credit (NEGATIVE = paid to us, sale fees already out). Use this for Manheim payments and charges by "
                "day, and dj_payments for what a sale still owes",
    "cost_estimates": "estimates Billing put on a car on Office > Cost review for costs with no bill yet: car_id, kind, amount, "
                      "note, added_by, status active/removed/billed (filter status='active'). ref 'kintone' or 'step:...' with a "
                      "status other than active = that Kintone or vendor estimate no longer counts",
    "month_lists": "month-end accrual inventory (jimmy/accrual.py): month YYYY-MM, asof, cars (how many), rows = JSON list of every car in "
                   "stock or pending at 11 PM that day, without Annville cars (status, stock, vin, days, ptype, price = purchase price, recon). First row per month wins",
    "cost_reviews": "Cost review ticks: car_id, sale (date), reviewed 1/0, floor when ticked, by, ts. Newest row per car and "
                    "sale wins. Floor = purchase price - ARB credit + costs + estimates",
    "profit_recs": "Jimmy's weekly profit recommendations (jimmy/profitplan.py): title, first_week, last_week, status (new, doing, not now, "
                   "stopped, finished), worth = dollars a month expected, outcome (Better, Worse, About the same), actual = dollars a month measured",
    "rule_changes": "changes Jimmy made to his own working rules (jimmy/learn.py): label, old, new, reason, status (watching, kept, "
                    "put back, undone), before and after = the result he compares",
    "dj_files": "uploaded Manheim payment receipts, NextGear statements and Kintone lists for Deal Jacket Closing",
    # Titles (jimmy/titles.py, Dec 21): Owners only, it has sale money on it
    "title_edits": "values TYPED on Office > Titles, one row per change: vin, field (title_status, received = the day we got the title, "
                   "sent_ng = the day it went to NextGear, turned_in = the day it was at the auction, buyer, follow_up, "
                   "pa_number, notes_bobbi, notes_diane, sold_date, net_sold, etf, payoff, unapplied, source, model), value, "
                   "by, ts, status. The newest row per vin+field wins if status='active' ('reverted' = back to Kintone)",
    "title_cars": "Kintone's title list as last uploaded on Office > Titles, one row per VIN; data is JSON with the same "
                  "field names as title_edits. title_status YES or VALIDATED = we have the title; anything else = we don't",
    "car_reports": "Carfax and condition report PDFs from Google Drive (jimmy/carreports.py): kind (carfax / cr), name, vin, "
                   "car_id (joins cars_current.car_id), status (always filter status='read' for the reports in use), read_at, "
                   "flags (JSON list), reading (JSON as read: a cr has rows [{description, condition}], grade, light, "
                   "announcements, serious; a carfax has owners, damage [{date, accident, severity, where}], title_brands, "
                   "open_recalls, service_records, last_service_date)",
    "cars_current": "one row per car Jimmy has seen (in_open_list false once it sold or left). purchase_date, sold_date, "
                    "target_sale = Target Run Date (the Friday Manheim sale it's planned for), off_track Yes/No, "
                    "days_behind, friday_slips, current_location/location_type, total_recon_cost",
    "steps_current": "recon steps (car_id joins cars_current.car_id): type, vendor, owner (team manager), status "
                     "(Not scheduled, Scheduled, At vendor, Done, Problem), drop_off, due, original_due, completed, "
                     "estimate, approved_estimate, estimate_status, date_changes, ready_to_pay, pay_by",
    "people_current": "vendors (kind='vendor') and team (kind='team'): role, turnaround_days, flag",
    "estimates": "every estimate a vendor sent: amount, kind (original, supplement, second_quote), status "
                 "(pending, approved, declined...), approver, decided_by, decided_ts",
    "transport_jobs": "driver moves: kind, from_loc, to_loc, due, status, driver, picked_up_ts, delivered_ts",
    "team_asks": "@asks between team members: from_person, to_person, text, due, status open/done/withdrawn",
    "events": "the full history log: kind (e.g. field_change, date_change, missed_run, off_track, estimate_*, "
              "message_sent), car_id, step_id, person, actor, data (JSON)",
    "events_team": "the history log without dashboard sign-ins",
    "messages": "every text and email in and out: direction, channel, person, body",
    "cost_lines": "small recon costs entered in Jimmy from Fri 12/18 (jimmy/costs.py): car_id, kind (Transport, Parts, "
                  "Service, Body, PDR, Detail, Other), paid_by (Credit card, Vendor bill, Cash / check), paid_to, amount, "
                  "paid_on (receipt date), note, added_by, status active/void (always filter status='active' for totals)",
    "manheim_sales": "Manheim sales from the uploaded daily Sales export (jimmy/statements.py): one row per sale (a car "
                     "re-run after an undone sale has 2 rows). vin, sale_ts, sale_date, car_id (joins cars_current; '' = "
                     "not in Kintone), channel, lane, run, buyer, sale_price, sell_fee, other_charges (+ extra_charges), "
                     "sale_invoice_balance, total_balance, invoice_status PAID/UNPAID, arb_status ('' / In progress / "
                     "Buyer withdrew = undone sale / Buyer bought = buyer kept it), title_status. Updated by each upload",
    "manheim_report": "every column of the same Manheim Sales export (jimmy/salesreport.py), one row per vin + sale_ts: adds "
                      "year, make, model, trim, exterior_color, interior_color, odometer, odometer_unit, facilitating_location, "
                      "vehicle_location, pickup_phone, pickup_address1, pickup_address2, pickup_city, pickup_state, pickup_zip, "
                      "psi_status, seller. sale_ts '' = a charge with no sale. No car_id: join cars_current on vin. Use "
                      "manheim_sales for money totals",
    "ng_units": "NextGear floor plan from the uploaded Exportable Inventory reports: one row per car per report "
                "(report_run). current = on the newest report (filter current for today's floor). vin, stock, car_id, "
                "principal, interest, fee, total, due_date, flooring_date, days_on_floor, last_paid, vehicle_status, "
                "title_status. A current row whose car is SOLD or not in Kintone = needs payoff",
    "ng_payments": "money we paid NextGear, from its emailed receipts (jimmy/automail.py): receipt, paid_date, vin (join "
                   "cars_current on vin), description, amount (principal, interest and fees together)",
    "ng_refloors": "cars we sold that were arbitrated and are going back on our NextGear floor plan: vin, notice_date, due_date "
                   "(any balance NextGear doesn't floor is due by then), claim_id (sale_arbitrations.id)",
    "ng_titles": "titles NextGear sent back to us to correct: vin, stock, reason, notice_date, due_date (NextGear takes the payoff "
                 "after it). Fixed once the car's title_status in title_edits is no longer PROBLEM",
    "mh_activity": "Manheim's daily payment activity emails, one row per line: day, description, kind (deposit = paid to us, floor = "
                   "NextGear paid Manheim for a car we bought, arb = sale money taken back, check = we paid Manheim), number, amount "
                   "(negative = to us), vin ('' = no car found), how (amount / report). For sale money use dj_payments, not this",
    "car_money": "purchase and floor plan values TYPED in Jimmy on the car page (jimmy/carmoney.py), one row per change: "
                 "car_id, field (purchase_price, purchase_type Cash/Floorplan, date_paid, date_floored, principal, "
                 "int_fees), value ('' = cleared), by, ts. The newest row per car+field wins. Cars without a row use "
                 "Kintone (cars_current) or the NextGear report (ng_units)",
    "stmt_files": "each uploaded Manheim/NextGear file: source, filename, report_date, rows, added, changed, uploaded_by, ts",
    "car_locations": "each car's processing location: the Glenside location that checked it in (Manheim, Wyandotte "
                     "Road, Salem...), kept even while it's at a vendor. car_id, location, set_by, how (checked in / "
                     "changed / filled from where cars are), set_day. Cars without a row have none yet. Use it for "
                     "stats by location (join cars_current.car_id)",
}

TEMPLATES = [
    {"key": "friday", "title": "Friday run readiness",
     "prompt": "Which cars are set for this Friday's Manheim sale, and will each be ready by Thursday 6 PM? List every "
               "car planned for this Friday with its open steps, where it is now, and whether it's on track. Then list the "
               "cars at risk of missing and what has to happen today to save each one.",
     "cadence": "weekly", "weekday": 2, "at": "07:30"},
    {"key": "aging", "title": "Aging cars",
     "prompt": "List the cars in stock longest since purchase (oldest first, top 15) with days in stock, holding cost so "
               "far at $27 a day, how many Friday sales each has missed, its open steps and where it is now. Flag anything "
               "over 21 days.",
     "cadence": "weekly", "weekday": 0, "at": "08:00"},
    {"key": "vendors", "title": "Vendor slowdowns",
     "prompt": "Which vendors are slowing down? Compare each vendor's last 30 days to the 30 before: average days per "
               "job vs their target, on-time rate, date changes, cars sitting there now and how late they are. Rank the "
               "worst first and say what to do about each.",
     "cadence": "weekly", "weekday": 0, "at": "08:30"},
    {"key": "partners", "title": "Weekly partner numbers",
     "prompt": "Last week's numbers for the partners: cars bought and sold, average days purchase to sale vs the 12-day "
               "goal, recon spend per car vs $1,220, holding cost, approvals and second-quote compliance on repairs over "
               "$1,000, cars that missed a Friday sale and why, and the vendor highlights. Compare to the week before.",
     "cadence": "weekly", "weekday": 0, "at": "07:00"},
]

LEAD = r"^[\s\"'“”‘’*>]*((hey|hi|yo|ok)[\s,]+)?(jimmy[\s,:.!-]+)?"  # "Hey Jimmy, ask ...", “Ask ...”
ASK_RE = re.compile(LEAD + r"(ask(\s+jimmy)?|reports?|my\s+reports|send\s+me|schedule|stop\s+(the\s+|my\s+)?reports?|"
                    r"cancel\s+(the\s+|my\s+)?reports?)\b[\s:,.-]*", re.I)
STRONG_RE = re.compile(LEAD + r"ask(\s+jimmy)?\b", re.I)


# ---- who may ask ------------------------------------------------------------------------
def _key(name: str) -> str:
    return f"prompt_perm:{(name or '').strip().lower()}"


def has_permission(j: "Jimmy", p: "Person | None") -> bool:
    if p is None or p.kind != "team" or p.contact_status == "Inactive":
        return False
    v = j.db.get(_key(p.name))
    if v in ("1", "0"):
        return v == "1"
    sheet = (getattr(p, "prompt_permission", "") or "").strip().lower()
    if sheet in ("yes", "y", "true", "1", "x"):
        return True
    if sheet in ("no", "n", "false", "0"):
        return False
    return (p.role or "").strip().lower() == "owner"


def source(j: "Jimmy", p: "Person") -> str:
    v = j.db.get(_key(p.name))
    if v in ("1", "0"):
        return "set on the People page"
    if (getattr(p, "prompt_permission", "") or "").strip():
        return "Team tab"
    return "owners have it by default" if (p.role or "").lower() == "owner" else "not given"


def set_permission(j: "Jimmy", who: "Person", editor: "Person", on: bool) -> str:
    """Only owners grant or take away Prompt Permission."""
    if (editor.role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    before = has_permission(j, who)
    j.db.put(_key(who.name), "1" if on else "0")
    j.db.log("askjimmy_permission", person=who.name, actor=editor.name, before=before, after=on)
    first = who.name.split()[0]
    return (f"{first} can now use Ask Jimmy (dashboard, text and email)." if on
            else f"{first} no longer has Prompt Permission.")


# ---- spend cap --------------------------------------------------------------------------
def _month(j: "Jimmy") -> str:
    return local(j.cfg, j.now()).strftime("%Y-%m")


def spent(j: "Jimmy", month: str | None = None) -> float:
    return float(j.db.get(f"ask_spend:{month or _month(j)}", "0") or 0)


def cap(j: "Jimmy") -> float:
    v = j.db.get("ask_cap")
    try:
        return float(v) if v not in (None, "") else DEFAULT_CAP
    except ValueError:
        return DEFAULT_CAP


def set_cap(j: "Jimmy", editor: "Person", amount: str) -> str:
    if (editor.role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    try:
        v = round(float(str(amount).replace("$", "").replace(",", "")), 2)
    except ValueError:
        return "Type a dollar amount, like 100."
    if v < 0 or v > 100000:
        return "Type a dollar amount between 0 and 100,000."
    before = cap(j)
    j.db.put("ask_cap", str(v))
    j.db.log("askjimmy_cap_set", actor=editor.name, person=editor.name, before=before, after=v)
    return f"Monthly AI spend cap set to ${v:,.2f}."


def _add_cost(j: "Jimmy", usage: Any) -> tuple[float, int, int]:
    g = lambda k: int(getattr(usage, k, 0) or 0)  # noqa: E731
    cin, cout, cw, cr = g("input_tokens"), g("output_tokens"), g("cache_creation_input_tokens"), g("cache_read_input_tokens")
    cost = (cin * PRICES["in"] + cout * PRICES["out"] + cw * PRICES["cache_write"] + cr * PRICES["cache_read"]) / 1e6
    m = _month(j)
    total = spent(j, m) + cost
    j.db.put(f"ask_spend:{m}", f"{total:.6f}")
    c = cap(j)
    if c > 0 and total >= 0.8 * c and not j.db.already_sent(f"ask_cap80:{m}"):
        j.db.mark_sent(f"ask_cap80:{m}")
        j.db.log("askjimmy_cap_warning", spent=round(total, 2), cap=c)
        try:
            j.alert(f"Ask Jimmy has used ${total:,.2f} of its ${c:,.0f} AI budget this month. An owner can raise it on "
                    f"the Ask Jimmy page.")
        except Exception:  # noqa: BLE001
            pass
    return cost, cin + cw + cr, cout


def over_cap(j: "Jimmy") -> bool:
    return spent(j) >= cap(j)


# ---- read-only SQL ----------------------------------------------------------------------
BAD_FUNCS = ("pg_", "lo_", "dblink", "set_config", "current_setting", "txid", "load_extension", "readfile",
             "writefile", "query_to_xml", "copy")


def tables_for(owner: bool) -> list[str]:
    return COMMON_TABLES + (OWNER_TABLES if owner else [])


def ensure_views(engine: Any) -> None:
    sql = ("SELECT * FROM events WHERE kind NOT LIKE 'dash%' AND kind NOT LIKE 'askjimmy%' AND kind NOT LIKE 'statement%'")
    pg = engine.dialect.name == "postgresql"
    # processing location per car (jimmy/procloc.py keeps it in kv as procloc:<car id> = JSON)
    if pg:
        loc_sql = ("SELECT substr(key, 9) AS car_id, (value::json->>'loc') AS location, (value::json->>'by') AS set_by, "
                   "(value::json->>'how') AS how, (value::json->>'day') AS set_day FROM kv WHERE key LIKE 'procloc:%'")
    else:
        loc_sql = ("SELECT substr(key, 9) AS car_id, json_extract(value, '$.loc') AS location, "
                   "json_extract(value, '$.by') AS set_by, json_extract(value, '$.how') AS how, "
                   "json_extract(value, '$.day') AS set_day FROM kv WHERE key LIKE 'procloc:%'")
    with engine.begin() as c:
        for name, q in (("events_team", sql), ("car_locations", loc_sql)):
            if pg:
                c.exec_driver_sql(f"CREATE OR REPLACE VIEW {name} AS {q}", execution_options={"no_parameters": True})
            else:
                c.exec_driver_sql(f"CREATE VIEW IF NOT EXISTS {name} AS {q}", execution_options={"no_parameters": True})


def check_sql(sql: str, owner: bool, dialect: str) -> str | None:
    """Why this SQL can't run, or None if it's a single read-only SELECT over allowed tables."""
    import sqlglot
    from sqlglot import exp
    try:
        stmts = [s for s in sqlglot.parse(sql, read="postgres" if dialect == "postgresql" else "sqlite") if s is not None]
    except Exception as e:  # noqa: BLE001
        return f"could not read that SQL: {str(e)[:200]}"
    if len(stmts) != 1:
        return "send exactly one SELECT statement"
    st = stmts[0]
    if not isinstance(st, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return "only SELECT queries are allowed (Ask Jimmy is read-only)"
    banned = tuple(getattr(exp, n) for n in ("Insert", "Update", "Delete", "Create", "Drop", "Alter", "Command",
                                              "Merge", "Into", "Pragma", "Set", "Transaction", "Commit", "Rollback",
                                              "Copy", "LoadData", "Use") if hasattr(exp, n))
    for node in st.walk():
        n = node[0] if isinstance(node, tuple) else node
        if isinstance(n, banned):
            return "only plain SELECT queries are allowed (Ask Jimmy is read-only)"
        if isinstance(n, exp.Func):
            fname = (n.sql_name() if not isinstance(n, exp.Anonymous) else str(n.this)).lower()
            if fname.startswith(BAD_FUNCS):
                return f"function {fname} isn't allowed"
    ctes = {c.alias_or_name.lower() for c in st.find_all(exp.CTE)}
    allowed = set(tables_for(owner))
    for t in st.find_all(exp.Table):
        name = (t.name or "").lower()
        if not name:
            return "table functions aren't allowed"
        if t.args.get("db") or t.args.get("catalog"):
            return f"use the plain table name, not {t.sql()}"
        if name in ctes:
            continue
        if name not in allowed:
            return f"table {name} isn't available. Tables you can read: {', '.join(sorted(allowed))}"
    return None


def _cell(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (int, bool)) or v is None:
        return v
    s = str(v)
    return s if len(s) <= 300 else s[:300] + "…"


def run_sql(j: "Jimmy", sql: str, owner: bool, limit: int = MAX_ROWS) -> dict:
    eng = j.db.engine
    why = check_sql(sql, owner, eng.dialect.name)
    if why:
        return {"error": why}
    with eng.connect() as c:
        try:
            if eng.dialect.name == "postgresql":
                c.exec_driver_sql("SET TRANSACTION READ ONLY")
                c.exec_driver_sql("SET LOCAL statement_timeout = 15000")
            else:
                c.exec_driver_sql("PRAGMA query_only = ON")
            res = c.exec_driver_sql(sql, execution_options={"no_parameters": True})
            cols = list(res.keys())
            rows = res.fetchmany(limit + 1)
        except Exception as e:  # noqa: BLE001
            return {"error": str(getattr(e, "orig", e))[:400]}
        finally:
            c.rollback()
            if eng.dialect.name == "sqlite":
                c.exec_driver_sql("PRAGMA query_only = OFF")
    return {"columns": cols, "rows": [[_cell(v) for v in r] for r in rows[:limit]],
            "row_count": min(len(rows), limit), "truncated": len(rows) > limit}


def vendor_scorecard(j: "Jimmy", snap: "Snapshot", days: int = 30) -> dict:
    from . import scorecard
    days = days if days in (30, 60, 90, 180) else 30
    cards = scorecard.cards(j.cfg, j.db, snap, j.today(), days)
    out = []
    for c in cards.values():
        out.append({"vendor": c.vendor, "kind": c.group, "jobs_finished": c.jobs, "jobs_before": c.prev_jobs,
                    "avg_days": c.avg_days, "avg_days_before": c.prev_avg_days, "target_days": c.avg_target,
                    "on_time_pct": c.on_time_pct, "car_days_over_target": c.over_days_period,
                    "spend": round(c.spend, 2), "cars_there_now": len(c.held), "score": c.score, "trend": c.trend,
                    "flag": c.flag, "advice": c.advice})
    return {"days": days, "vendors": sorted(out, key=lambda r: r["score"])}


def weekly_numbers(j: "Jimmy", snap: "Snapshot", weeks: int = 2) -> dict:
    from . import owner
    gone = owner.gone_cars(j, snap)
    this = owner.week_start(j.today())
    out = []
    for i in range(1, max(1, min(weeks, 8)) + 1):
        w = owner.week_numbers(j, snap, gone, this - timedelta(days=7 * i))
        out.append({"week_of": w.start.isoformat(), "bought": w.bought, "sold": w.sold,
                    "avg_days_purchase_to_sale": w.days_to_sale, "approved_dollars": round(w.approved, 2),
                    "approvals": w.approvals, "steps_done": w.steps_done, "steps_on_time": w.on_time,
                    "texts_sent": w.texts, "missed_friday_sales": w.slips})
    ok, n, _ = owner.second_quotes(j, snap)
    return {"weeks": out, "second_quote_compliance_90d": {"repairs_over_limit": n, "with_second_quote": ok},
            "goal_days": 12, "goal_recon_per_car": 1220, "holding_cost_per_car_per_day": owner.day_cost(j)}


# ---- scheduling -------------------------------------------------------------------------
def _at(s: str) -> time:
    try:
        h, m = (int(x) for x in (s or "07:00").split(":"))
        return time(min(max(h, 0), 23), min(max(m, 0), 59))
    except ValueError:
        return time(7, 0)


def next_run(j: "Jimmy", rep: dict, after: datetime) -> datetime:
    t = _at(rep.get("at"))
    if rep.get("cadence") == "once":  # Report builder, one time: that day and time (runs at the next tick if past)
        try:
            d = date.fromisoformat(str(rep.get("run_on") or "")[:10])
        except ValueError:
            d = local(j.cfg, after).date()
        return datetime.combine(d, t, j.cfg.tz).astimezone(timezone.utc)
    d0 = local(j.cfg, after).date()
    for i in range(0, 70):
        d = d0 + timedelta(days=i)
        cad = rep.get("cadence") or "daily"
        if cad == "weekdays" and d.weekday() > 4:
            continue
        if cad == "weekly" and d.weekday() != int(rep.get("weekday") or 0):
            continue
        if cad == "monthly" and d.day != min(max(int(rep.get("monthday") or 1), 1), 28):
            continue
        when = datetime.combine(d, t, j.cfg.tz).astimezone(timezone.utc)
        if when > after:
            return when
    return after + timedelta(days=1)


def when_text(rep: dict) -> str:
    t = _at(rep.get("at"))
    hm = datetime.combine(date(2026, 1, 5), t).strftime("%-I:%M %p").replace(":00 ", " ")
    cad = rep.get("cadence")
    if cad == "once":
        try:
            d = date.fromisoformat(str(rep.get("run_on") or "")[:10])
            return f"once, {d.strftime('%a %-m/%-d')} at {hm}"
        except ValueError:
            return f"once at {hm}"
    if cad == "weekly":
        return f"{DAYS[int(rep.get('weekday') or 0)]}s at {hm}"
    if cad == "monthly":
        n = int(rep.get("monthday") or 1)
        return f"the {n}{'th' if 10 < n < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')} of each month at {hm}"
    if cad == "weekdays":
        return f"weekdays at {hm}"
    return f"every day at {hm}"


def reports(j: "Jimmy", person: str | None = None, active_only: bool = False, kind: str | None = None) -> list[dict]:
    """kind None = every report, "" = Ask Jimmy reports, "builder" = Report builder reports."""
    q = select(ask_reports).order_by(ask_reports.c.id)
    if kind == "builder":
        q = q.where(ask_reports.c.kind == "builder")
    elif kind is not None:
        q = q.where((ask_reports.c.kind.is_(None)) | (ask_reports.c.kind != "builder"))
    if person:
        q = q.where(ask_reports.c.person == person)
    if active_only:
        q = q.where(ask_reports.c.active.is_(True))
    with j.db.engine.connect() as c:
        rows = [_row(r) for r in c.execute(q)]
    for r in rows:
        r["recipients"] = json.loads(r["recipients"] or "[]")
    return rows


def report(j: "Jimmy", rid: int) -> dict | None:
    with j.db.engine.connect() as c:
        r = c.execute(select(ask_reports).where(ask_reports.c.id == rid)).first()
    if not r:
        return None
    d = _row(r)
    d["recipients"] = json.loads(d["recipients"] or "[]")
    return d


def save_report(j: "Jimmy", snap: "Snapshot", who: "Person", vals: dict, rid: int | None = None) -> tuple[int, str]:
    """Create or change a scheduled report. vals: title, prompt, cadence, weekday, monthday, at, email, text, recipients."""
    builder = vals.get("kind") == "builder"
    cads = dict(CADENCES) | ({"once": "One time"} if builder else {})
    cad = vals.get("cadence") if vals.get("cadence") in cads else "weekly"
    names = [who.name] + ([] if builder else [n for n in vals.get("recipients", []) if n != who.name])
    ok_names = []
    for n in names:
        p = snap.person(n)
        if p is not None and has_permission(j, p) and p.name not in ok_names:
            ok_names.append(p.name)
    rec = {
        "title": (vals.get("title") or "").strip()[:120] or (vals.get("prompt") or "Report").strip()[:60],
        "prompt": (vals.get("prompt") or "").strip()[:4000], "cadence": cad,
        "weekday": int(vals.get("weekday") or 0) % 7, "monthday": min(max(int(vals.get("monthday") or 1), 1), 28),
        "at": _at(vals.get("at")).strftime("%H:%M"), "email": bool(vals.get("email")), "text": bool(vals.get("text")),
        "recipients": json.dumps(ok_names or [who.name]), "active": True,
        "kind": "builder" if builder else "", "fmt": (vals.get("fmt") if vals.get("fmt") in ("pdf", "csv") else "pdf")
        if builder else "", "run_on": str(vals.get("run_on") or "")[:10] if cad == "once" else "",
    }
    if builder:  # the Report builder emails a file to the person who built it, nobody else
        rec["email"], rec["text"], rec["recipients"] = True, False, json.dumps([who.name])
        if cad == "once" and not rec["run_on"]:
            rec["run_on"] = local(j.cfg, j.now()).date().isoformat()
    if not rec["prompt"]:
        raise ValueError("Type what the report should cover.")
    if not (rec["email"] or rec["text"]):
        rec["email"] = True
    now = j.now()
    rec["next_run"] = next_run(j, rec, now)
    with j.db.engine.begin() as c:
        if rid:
            c.execute(update(ask_reports).where(ask_reports.c.id == rid).values(**rec))
        else:
            rid = c.execute(insert(ask_reports).values(ts=now, person=who.name, **rec)).inserted_primary_key[0]
    how = (f"email ({rec['fmt'].upper()})" if builder else
           " and ".join(x for x, on in (("email", rec["email"]), ("text link", rec["text"])) if on))
    j.db.log(("askjimmy_report_saved" if not vals.get("_changed") else "askjimmy_report_changed")
             if not builder else ("askjimmy_builder_saved" if not vals.get("_changed") else "askjimmy_builder_changed"),
             person=who.name,
             actor=who.name, report_id=rid, title=rec["title"], when=when_text(rec), deliver=how,
             recipients=json.loads(rec["recipients"]), prompt=rec["prompt"][:400])
    nxt = local(j.cfg, rec["next_run"]).strftime("%a %-m/%-d %-I:%M %p")
    if cad == "once":
        return rid, f"Saved “{rec['title']}”: {when_text(rec)} by {how}."
    return rid, f"Saved “{rec['title']}”: {when_text(rec)} by {how}. Next run {nxt}."


def set_active(j: "Jimmy", rid: int, who: "Person", on: bool) -> str:
    rep = report(j, rid)
    if rep is None:
        return "That report is gone."
    vals: dict[str, Any] = {"active": on}
    if on:
        vals["next_run"] = next_run(j, rep, j.now())
    with j.db.engine.begin() as c:
        c.execute(update(ask_reports).where(ask_reports.c.id == rid).values(**vals))
    j.db.log("askjimmy_report_resumed" if on else "askjimmy_report_stopped", person=rep["person"], actor=who.name,
             report_id=rid, title=rep["title"])
    return f"“{rep['title']}” {'is back on' if on else 'is stopped'}."


def delete_report(j: "Jimmy", rid: int, who: "Person") -> str:
    """Delete a report (its past runs stay in the History log and the runs table)."""
    rep = report(j, rid)
    if rep is None:
        return "That report is already gone."
    with j.db.engine.begin() as c:
        c.execute(ask_reports.delete().where(ask_reports.c.id == rid))
    j.db.log("askjimmy_report_deleted", person=rep["person"], actor=who.name, report_id=rid, title=rep["title"],
             kind=rep.get("kind") or "")
    return f"Deleted “{rep['title']}”."


def can_see_report(j: "Jimmy", rep: dict, who: "Person") -> bool:
    if rep.get("kind") == "builder":  # Report builder reports are the builder's own
        return who.name == rep["person"]
    return (who.role or "").lower() == "owner" or who.name == rep["person"] or who.name in rep["recipients"]


def runs(j: "Jimmy", person: str | None = None, report_id: int | None = None, limit: int = 30) -> list[dict]:
    q = select(ask_runs).order_by(ask_runs.c.id.desc()).limit(limit)
    if person:
        q = q.where(ask_runs.c.person == person)
    if report_id:
        q = q.where(ask_runs.c.report_id == report_id)
    with j.db.engine.connect() as c:
        return [_row(r) for r in c.execute(q)]


def get_run(j: "Jimmy", run_id: int) -> dict | None:
    with j.db.engine.connect() as c:
        r = c.execute(select(ask_runs).where(ask_runs.c.id == run_id)).first()
    return _row(r) if r else None


def can_see_run(j: "Jimmy", run: dict, who: "Person") -> bool:
    if (who.role or "").lower() == "owner" or run["person"] == who.name:
        return True
    rep = report(j, run["report_id"]) if run.get("report_id") else None
    return bool(rep and who.name in rep["recipients"])


# ---- the Claude loop --------------------------------------------------------------------
SYSTEM = """You are Jimmy, the recon and inventory manager for Glenside Auto Sales (a used car dealer near Manheim, PA,
since 1949). A team member with Prompt Permission is asking you a question or asking for a report. Answer from
Jimmy's database using the tools. Never guess numbers: query them.

How Glenside works: cars are bought, go through recon steps (body, mechanical, detail, parts, transport...) at
vendors or in house, and every car's last stop is the Friday sale at Manheim Auto Auction. Cars must be complete by
6 PM Thursday (the night before the sale). Each car has a Target Run Date (target_sale). The goal is about 12 days
from purchase to sale (today it is 26-28). Holding cost is $20 overhead + $7 interest per car per calendar day.
Recon spend goal is $1,220 per car. Repairs over $1,000 need a second quote; managers approve up to $1,000, owners
above. Vendors are paid NET 15 once the approved estimate, before photos and completed photos are in.

Rules
- You are read-only. You can't change anything, text anyone, or contact vendors, and you never draft messages for
  vendors or customers. This report is internal to Glenside's owners and managers.
- Use run_sql for anything in the database: one SELECT at a time, only the tables listed below. Keep queries small
  (aggregate in SQL, LIMIT long lists). Use vendor_scorecard for vendor speed and on-time numbers, and
  weekly_numbers (owners only) for the week's partner numbers.
- If the data can't answer the question, say exactly what's missing in one line.
- Write for a busy owner reading on a phone. Start with ONE plain sentence that answers the question (no heading
  before it). Then the detail: short sections with ### headings, short bullet lists, and markdown tables (5 columns
  at most). Refer to cars as "stock 4904 (2018 Ford F-150)". Money as $1,234. Dates like Fri 12/18. No preamble,
  no sign-off, no talk about SQL or tables.
- If asked by text, keep the whole answer under 400 characters when the question is simple.
- If the question is about how Jimmy works, what a feature does, where something is, or who can do what (not about
  the data), answer from Jimmy's guide below without querying. Never invent buttons, pages or rules; if the guide
  doesn't cover it, say so. You can mix both: "how many cars did Salem check in, and where do I see that?"
- People, roles and locations: each person has role tags (Admin, Owner, Manager, Billing, Check In / Final Check,
  Parts, Driver, Internal Detail/Wash/Mechanic/Wheel/Misc, Arbitration, Buyer), most of them per location. The
  current list is given with each question. people_current.role is only their main role.
"""

SCHEDULE_NOTE = """This came in by {channel}. If the person asks to get a report regularly ("send me aging cars every
Monday 8am"), call schedule_report with a clear title and a full prompt describing the report, then reply in one
line confirming it. If they ask which reports they get, call list_my_reports. If they ask to stop one, call
stop_report with its id. Otherwise answer the question."""


def guide_text(owner: bool) -> str:
    """Jimmy's own docs (the same ones Help answers from), so Ask Jimmy knows every feature too (Marc, Dec 17:
    "all features in the ASK"). Setup docs only for owners."""
    from . import help as H
    return "<jimmy_guide>\n" + H.docs_text(owner) + "\n</jimmy_guide>"


def team_roles_text(j: "Jimmy", snap: Any) -> str:
    """Who has which role tags, and where (jimmy/roles.py): a short list, worked out the way Jimmy routes work."""
    try:
        from . import roles
        rows = [f"- {p.name}: {roles.label(j, p)}" for p in snap.team if p.contact_status != "Inactive"]
        return (f"Our locations: {', '.join(roles.locations(j))}.\nTeam roles now:\n" + "\n".join(rows)) if rows else ""
    except Exception:  # noqa: BLE001
        return ""


def _schema_text(j: "Jimmy", owner: bool) -> str:
    out = []
    names = tables_for(owner)
    for n in names:
        if n == "events_team":
            out.append("- events_team: same columns as events. " + NOTES["events_team"])
            continue
        if n == "car_locations":
            out.append("- car_locations(car_id, location, set_by, how, set_day): " + NOTES["car_locations"])
            continue
        t = metadata.tables.get(n)
        if t is None:
            continue
        cols = ", ".join(c.name for c in t.columns if c.name not in ("row_hash",))
        out.append(f"- {n}({cols})" + (f": {NOTES[n]}" if n in NOTES else ""))
    dialect = "PostgreSQL" if j.db.engine.dialect.name == "postgresql" else "SQLite (dates are ISO text: use date(), julianday())"
    return f"Database: {dialect}. Tables you can read:\n" + "\n".join(out)


TABLE_ROWS = 5000  # Report builder: rows in the CSV / PDF table

BUILDER_NOTE = """This is a Report builder report. {who} gets it by email as a {fmt} file, {when}. Write the report as
usual (first line = the headline, then short sections). Before you finish, call report_table once with the SELECT
whose rows are the report's main table: one row per car, vendor, step or week, with readable column names
(AS "Stock", AS "Days in stock"...), sorted the way a person would read it. That table becomes the {fmt}{csv_note}."""


def _tools(owner: bool, scheduling: bool, table: bool = False) -> list[dict]:
    def tool(name: str, desc: str, props: dict, req: list[str]) -> dict:
        return {"name": name, "description": desc, "strict": True,
                "input_schema": {"type": "object", "properties": props, "required": req, "additionalProperties": False}}
    out = [
        tool("run_sql", "Run one read-only SELECT on Jimmy's database. Returns up to 200 rows.",
             {"sql": {"type": "string", "description": "One SELECT statement"}}, ["sql"]),
        tool("vendor_scorecard", "Each vendor's speed, on-time rate, spend, cars there now, score and trend, for the "
                                 "last N days compared to the N days before.",
             {"days": {"type": "integer", "enum": [30, 60, 90, 180]}}, ["days"]),
    ]
    if owner:
        out.append(tool("weekly_numbers", "Week-by-week owner numbers (bought, sold, days to sale, approvals, steps "
                                          "done on time, missed sales) for the last N full weeks, plus second-quote "
                                          "compliance and goals.", {"weeks": {"type": "integer"}}, ["weeks"]))
    if table:
        out.append(tool("report_table", f"Set the report's main table (the CSV, and the table in the PDF): one read-only "
                                        f"SELECT, up to {TABLE_ROWS} rows. Returns the first rows so you can check it.",
                        {"sql": {"type": "string", "description": "One SELECT with readable column names"},
                         "title": {"type": "string", "description": "A short name for the table"}}, ["sql", "title"]))
    if scheduling:
        out += [
            tool("schedule_report", "Save a recurring report for the person asking. Times are Eastern.",
                 {"title": {"type": "string"}, "prompt": {"type": "string", "description": "What the report covers, in full"},
                  "cadence": {"type": "string", "enum": ["daily", "weekdays", "weekly", "monthly"]},
                  "weekday": {"type": "integer", "description": "0=Monday .. 6=Sunday (weekly)"},
                  "monthday": {"type": "integer", "description": "1-28 (monthly)"},
                  "time": {"type": "string", "description": "HH:MM, 24-hour"},
                  "email": {"type": "boolean"}, "text": {"type": "boolean"}},
                 ["title", "prompt", "cadence", "weekday", "monthday", "time", "email", "text"]),
            tool("list_my_reports", "The person's scheduled reports.", {}, []),
            tool("stop_report", "Stop one of the person's scheduled reports.", {"id": {"type": "integer"}}, ["id"]),
        ]
    return out


_client_lock = threading.Lock()


def client(j: "Jimmy") -> Any:
    """The Claude client: real when ANTHROPIC_API_KEY is set, else a scripted stand-in (sample answers)."""
    c = getattr(j, "_ask_client", None)
    if c is None:
        with _client_lock:
            if os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("JIMMY_ASK_FAKE") != "1":
                import anthropic
                c = anthropic.Anthropic()
            else:
                c = FakeClaude(j)
            j._ask_client = c
    return c


@dataclass
class Answer:
    run_id: int
    text: str
    status: str
    cost: float


def _new_run(j: "Jimmy", who: str, channel: str, prompt: str, report_id: int | None) -> int:
    with j.db.engine.begin() as c:
        return c.execute(insert(ask_runs).values(ts=j.now(), person=who, channel=channel, report_id=report_id,
                                                 prompt=prompt, status="running", cost=0.0, input_tokens=0,
                                                 output_tokens=0, queries="[]")).inserted_primary_key[0]


def _finish(j: "Jimmy", run_id: int, **vals: Any) -> None:
    with j.db.engine.begin() as c:
        c.execute(update(ask_runs).where(ask_runs.c.id == run_id).values(done_ts=j.now(), **vals))


def ask(j: "Jimmy", who: "Person", prompt: str, channel: str = "web", report_id: int | None = None,
        fmt: str = "", when: str = "") -> Answer:
    """Answer one question (or run one scheduled report) as this person."""
    from . import mirror
    prompt = (prompt or "").strip()[:4000]
    owner = (who.role or "").strip().lower() == "owner"
    run_id = _new_run(j, who.name, channel, prompt, report_id)
    j.db.log("askjimmy_question", person=who.name, actor=who.name, channel=channel, run_id=run_id,
             report_id=report_id, prompt=prompt[:1000])
    if not has_permission(j, who):
        msg = "You don't have Prompt Permission for Ask Jimmy. An owner can turn it on for you on the People page."
        _finish(j, run_id, answer=msg, status="refused")
        j.db.log("askjimmy_denied", person=who.name, channel=channel, run_id=run_id)
        return Answer(run_id, msg, "refused", 0.0)
    if over_cap(j):
        msg = (f"Ask Jimmy is paused: this month's AI spend reached the ${cap(j):,.0f} cap. An owner can raise it on "
               f"the Ask Jimmy page.")
        _finish(j, run_id, answer=msg, status="capped")
        j.db.log("askjimmy_capped", person=who.name, channel=channel, run_id=run_id, spent=round(spent(j), 2))
        return Answer(run_id, msg, "capped", 0.0)
    snap = j.k.snapshot()
    try:
        mirror.sync(j.db, snap, j.now())  # answers use what's in Kintone right now
    except Exception as e:  # noqa: BLE001
        j.db.log("mirror_failed", error=repr(e), where="askjimmy")
    scheduling = channel in ("sms", "email")
    today = local(j.cfg, j.now())
    intro = (f"Today is {today.strftime('%A %-m/%-d/%Y %-I:%M %p')} Eastern. Asked by {who.name} "
             f"({who.role or 'Staff'}) by {'the dashboard' if channel == 'web' else channel}"
             f"{' (scheduled report)' if channel == 'schedule' else ''}.\n\n<question>\n{prompt}\n</question>")
    system = [{"type": "text", "text": SYSTEM + "\n" + _schema_text(j, owner) + "\n\n" + guide_text(owner),
               "cache_control": {"type": "ephemeral"}}]
    intro = team_roles_text(j, snap) + "\n\n" + intro
    if scheduling:
        intro = SCHEDULE_NOTE.format(channel=channel) + "\n\n" + intro
    if fmt:
        intro = BUILDER_NOTE.format(who=who.name, fmt=fmt.upper(), when=when or "one time",
                                    csv_note=" (the CSV is only this table)" if fmt == "csv" else "") + "\n\n" + intro
    table: dict = {}
    messages: list[dict] = [{"role": "user", "content": intro}]
    queries: list[dict] = []
    cost = 0.0
    tin = tout = 0
    text = ""
    status = "done"
    cl = client(j)
    try:
        for _ in range(MAX_ROUNDS):
            if over_cap(j):
                text, status = (text or "Stopped: this month's AI spend cap was reached part way through."), "capped"
                break
            resp = cl.beta.messages.create(
                model=j.cfg.anthropic_model, max_tokens=16000, system=system, messages=messages,
                tools=_tools(owner, scheduling, bool(fmt)), output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            c, i, o = _add_cost(j, resp.usage)
            cost, tin, tout = cost + c, tin + i, tout + o
            if resp.stop_reason == "refusal":
                text, status = "Jimmy can't answer that one.", "refused"
                break
            text = "\n".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip() or text
            uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                break
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in uses:
                out = _run_tool(j, snap, who, owner, b.name, b.input or {}, queries, table)
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(out, default=str)[:60000], "is_error": "error" in out})
            messages.append({"role": "user", "content": results})
        else:
            text = text or "That took too many steps. Try a narrower question."
    except Exception as e:  # noqa: BLE001
        j.db.log("askjimmy_error", person=who.name, run_id=run_id, error=repr(e)[:500])
        text, status = "Ask Jimmy hit an error answering that. Try again in a minute.", "error"
    text = text or "No answer came back. Try asking another way."
    if fmt and status == "done" and not table:  # no report_table call: use the last lookup that worked
        last = next((q["sql"] for q in reversed(queries) if q.get("sql") and not q.get("error")), "")
        out = run_sql(j, last, owner, TABLE_ROWS) if last else {}
        if "columns" in out:
            table.update(title="Data", columns=out["columns"], rows=out["rows"], truncated=out["truncated"])
    _finish(j, run_id, answer=text, status=status, cost=round(cost, 5), input_tokens=tin, output_tokens=tout,
            queries=json.dumps(queries, default=str), table_json=json.dumps(table, default=str) if table else None)
    j.db.log("askjimmy_answer", person=who.name, actor="jimmy", channel=channel, run_id=run_id, report_id=report_id,
             status=status, cost=round(cost, 4), input_tokens=tin, output_tokens=tout,
             sql=[q.get("sql", q.get("tool", ""))[:500] for q in queries][:20], summary=summary(text)[:300])
    return Answer(run_id, text, status, cost)


def _run_tool(j: "Jimmy", snap: "Snapshot", who: "Person", owner: bool, name: str, args: dict,
              queries: list[dict], table: dict | None = None) -> dict:
    try:
        if name == "report_table" and table is not None:
            sql = str(args.get("sql", ""))
            out = run_sql(j, sql, owner, TABLE_ROWS)
            queries.append({"sql": sql, "rows": out.get("row_count"), "error": out.get("error"), "table": True})
            if "error" in out:
                return out
            table.clear()
            table.update(title=str(args.get("title") or "Data")[:80], columns=out["columns"], rows=out["rows"],
                         truncated=out["truncated"])
            return {"columns": out["columns"], "first_rows": out["rows"][:15], "row_count": out["row_count"],
                    "truncated": out["truncated"], "saved": True}
        if name == "run_sql":
            sql = str(args.get("sql", ""))
            out = run_sql(j, sql, owner)
            queries.append({"sql": sql, "rows": out.get("row_count"), "error": out.get("error")})
            return out
        if name == "vendor_scorecard":
            queries.append({"tool": f"vendor_scorecard({args.get('days', 30)})"})
            return vendor_scorecard(j, snap, int(args.get("days") or 30))
        if name == "weekly_numbers" and owner:
            queries.append({"tool": f"weekly_numbers({args.get('weeks', 2)})"})
            return weekly_numbers(j, snap, int(args.get("weeks") or 2))
        if name == "schedule_report":
            vals = {"title": args.get("title"), "prompt": args.get("prompt"), "cadence": args.get("cadence"),
                    "weekday": args.get("weekday"), "monthday": args.get("monthday"), "at": args.get("time"),
                    "email": args.get("email"), "text": args.get("text"), "recipients": []}
            rid, msg = save_report(j, snap, who, vals)
            queries.append({"tool": f"schedule_report → {rid}"})
            return {"saved": True, "id": rid, "message": msg}
        if name == "list_my_reports":
            return {"reports": [{"id": r["id"], "title": r["title"], "when": when_text(r), "active": r["active"]}
                                for r in reports(j, who.name)]}
        if name == "stop_report":
            rep = report(j, int(args.get("id") or 0))
            if rep is None or rep["person"] != who.name:
                return {"error": "no report with that id for this person"}
            return {"message": set_active(j, rep["id"], who, False)}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:300]}
    return {"error": f"unknown tool {name}"}


# ---- answers as text ----------------------------------------------------------------------
def plain(md: str) -> str:
    s = re.sub(r"^#{1,6}\s*", "", md or "", flags=re.M)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"^\|?\s*:?-{3,}.*$", "", s, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def summary(md: str) -> str:
    for line in plain(md).splitlines():
        if line.strip() and not line.strip().startswith("|"):
            return line.strip()
    return ""


def short_enough(md: str) -> bool:
    return len(plain(md)) <= SMS_INLINE and "|" not in md


def render_md(md: str) -> str:
    """Small, safe markdown: headings, bullets, numbered lists, tables, bold, code."""
    def inline(s: str) -> str:
        s = escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        return s
    out: list[str] = []
    lines = (md or "").splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", ln)
        if m:
            lvl = min(len(m.group(1)) + 2, 5)
            out.append(f"<h{lvl}>{inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows if not re.match(r"^\|?[\s:|-]+$", r)]
            if cells:
                head = "".join(f"<th>{inline(c)}</th>" for c in cells[0])
                body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in cells[1:])
                out.append(f"<div class=tw><table><tr>{head}</tr>{body}</table></div>")
            continue
        if re.match(r"^\s*([-*•]|\d+[.)])\s+", ln):
            tag = "ol" if re.match(r"^\s*\d+[.)]", ln) else "ul"
            items = []
            while i < len(lines) and re.match(r"^\s*([-*•]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", lines[i]))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>")
            continue
        para = [ln]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||\s*([-*•]|\d+[.)])\s)", lines[i].lstrip()):
            para.append(lines[i].rstrip())
            i += 1
        out.append("<p>" + "<br>".join(inline(x) for x in para) + "</p>")
    return "".join(out)


def run_link(j: "Jimmy", run_id: int) -> str:
    return f"{j.cfg.public_base_url.rstrip('/')}/dashboard/ask/run/{run_id}"


def can_sign_in(p: "Person") -> bool:
    return (p.role or "").strip().lower() in ("owner", "admin", "manager", "billing") and bool(p.email)  # roles.SIGN_IN


# ---- text and email -----------------------------------------------------------------------
def is_ask(body: str) -> bool:
    return bool(ASK_RE.match(body or ""))


def read_only_asker(j: "Jimmy", from_addr: str) -> "Person | None":
    """While Jimmy is read-only, any text or email from a team member with Prompt Permission is an
    Ask Jimmy question (Marc, Dec 13: his texts were ignored for not starting with "Ask")."""
    try:
        p = j.k.snapshot().person_by_contact(from_addr)
    except Exception:  # noqa: BLE001
        p = None
    for asker in ((p if (p is not None and p.kind == "team") else None), bootstrap_owner(j, from_addr)):
        if asker is not None and has_permission(j, asker):  # a phone in JIMMY_OWNER_PHONES always counts
            return asker
    return None


def handle_message(j: "Jimmy", p: "Person", channel: str, from_addr: str, body: str) -> list[str] | None:
    """A text or email from a team member that starts with Ask/Report/Send me/Schedule...
    Returns None to let Jimmy read it as an ordinary reply (no permission and not a clear 'Ask')."""
    if not has_permission(j, p):
        if not STRONG_RE.match(body or ""):
            return None
        msg = ("Jimmy: sorry, Ask Jimmy is only for people with Prompt Permission. An owner can turn it on for you "
               "on the People page.")
        j.db.log("askjimmy_denied", person=p.name, channel=channel, body=body[:300])
        _reply(j, p, channel, from_addr, msg, "Ask Jimmy")
        return [msg]
    q = body.strip()
    if STRONG_RE.match(q):
        q = ASK_RE.sub("", q, count=1).strip() or q

    def work() -> None:
        try:
            ans = ask(j, p, q, channel)
            deliver_answer(j, p, channel, from_addr, ans, q)
        except Exception as e:  # noqa: BLE001
            j.db.log("askjimmy_error", person=p.name, error=repr(e)[:500], channel=channel)
    if getattr(j, "ask_sync", False):
        work()
    else:  # Twilio and Postmark don't wait long for a webhook: answer in the background
        threading.Thread(target=work, daemon=True).start()
    return []


def bootstrap_owner(j: "Jimmy", from_addr: str) -> "Person | None":
    """An owner listed in JIMMY_OWNER_PHONES or JIMMY_OWNER_EMAILS (Render), for asking
    by text or email before the Team tab has their mobile or email."""
    from .models import Person
    from .util import norm_phone
    ph = norm_phone(from_addr)
    if ph:
        for num, name in j.cfg.owner_phones.items():
            if norm_phone(num) == ph:
                return Person(id=f"owner:{ph}", name=name, kind="team", mobile=ph, role="Owner")
    cfg = j.cfg
    if ph and ph in {norm_phone(cfg.alert_phone), norm_phone(cfg.test_phone)} - {""}:
        return Person(id=f"owner:{ph}", name=cfg.escalation_backup or "Marc", kind="team", mobile=ph, role="Owner")
    e = (from_addr or "").strip().lower()
    if e and (e in cfg.owner_emails or e in {cfg.alert_email.lower(), cfg.test_email.lower()} - {""}):
        name = e.split("@")[0].replace(".", " ").replace("_", " ").title()
        return Person(id=f"owner:{e}", name=name, kind="team", email=e, role="Owner")
    return None


def live_outbox(j: "Jimmy", direct: bool = True) -> Any:
    """How Ask Jimmy sends. Answers go back to the person who asked even in read-only mode
    and while Jimmy runs on sample data (JIMMY_FAKE=1), the same way dashboard sign-in codes
    do: Ask Jimmy only reads, and only team members with Prompt Permission get answers.
    direct=True (the answer to someone who just asked): straight back to them, also in test
    mode and past the pilot allow-list. direct=False (scheduled reports): test mode and the
    allow-list still apply. Everything else Jimmy sends follows read-only and sample-data mode."""
    import copy

    from .channels import FakeSms, Outbox, PostmarkEmail, TwilioSms
    fake = isinstance(j.out.sms, FakeSms)
    if not fake and not j.cfg.read_only and not (direct and (j.cfg.test_mode or j.cfg.allow_list)):
        return j.out
    key = "_ask_outbox_direct" if direct else "_ask_outbox"
    ob = getattr(j, key, None)
    if ob is not None and not direct:  # test mode / pilot list can change on Settings (pilot.py): follow it
        for f in ("test_mode", "test_email", "test_phone", "allow_list"):
            setattr(ob.cfg, f, getattr(j.cfg, f))
    if ob is None:
        cfg = copy.copy(j.cfg)
        cfg.read_only = False
        if direct:
            cfg.test_mode, cfg.allow_list = False, []
        sms, email = j.out.sms, j.out.email
        if fake:
            if twilio_ready(cfg):
                sms = TwilioSms(cfg)
            if cfg.postmark_token and cfg.email_from:
                email = PostmarkEmail(cfg)
        ob = Outbox(cfg, j.db, sms, email, None)
        ob.clock = j.out.clock
        setattr(j, key, ob)
    return ob


def twilio_ready(cfg: Any) -> bool:
    return bool(cfg.twilio_account_sid and cfg.twilio_auth_token
                and (cfg.twilio_messaging_service_sid or cfg.twilio_from_number))


def sample_note(j: "Jimmy") -> str:
    from .channels import FakeSms
    return "(sample data until Jimmy goes live) " if isinstance(j.out.sms, FakeSms) and \
        not isinstance(live_outbox(j).sms, FakeSms) else ""


def _reply(j: "Jimmy", p: "Person", channel: str, to: str, body: str, subject: str, direct: bool = True) -> None:
    if body.startswith("Jimmy: ") and channel == "sms":
        body = "Jimmy: " + sample_note(j) + body[len("Jimmy: "):]
    from .channels import FakeSms
    ob = live_outbox(j, direct)
    if channel == "sms" and isinstance(ob.sms, FakeSms) and isinstance(j.out.sms, FakeSms) and not twilio_ready(j.cfg):
        j.db.log("askjimmy_send_failed", person=p.name, channel=channel,
                 error="Twilio isn't set up in Render: needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and "
                       "TWILIO_MESSAGING_SERVICE_SID (or TWILIO_FROM_NUMBER)")
    try:
        ob.send(person=p.name, channel=channel, to=to, body=body, subject=subject, kind="ask_jimmy",
                   count_toward_cap=False)
    except Exception as e:  # noqa: BLE001
        j.db.log("askjimmy_send_failed", person=p.name, channel=channel, error=str(e)[:600])


def deliver_answer(j: "Jimmy", p: "Person", channel: str, to: str, ans: Answer, q: str) -> None:
    if channel == "email":
        body = plain(ans.text) + (f"\n\nOn the dashboard: {run_link(j, ans.run_id)}" if can_sign_in(p) else "") + \
            "\n\nJimmy\nGlenside Auto Sales · Since 1949!"
        _reply(j, p, "email", to, body, f"Ask Jimmy: {q[:70]}")
        return
    if short_enough(ans.text) or ans.status != "done":
        _reply(j, p, "sms", to, f"Jimmy: {plain(ans.text)}", "Ask Jimmy")
        return
    head = summary(ans.text)[:300]
    if can_sign_in(p):
        _reply(j, p, "sms", to, f"Jimmy: {head}\nFull report: {run_link(j, ans.run_id)}", "Ask Jimmy")
    elif p.email:
        _reply(j, p, "sms", to, f"Jimmy: {head}\nI emailed you the full report.", "Ask Jimmy")
        _reply(j, p, "email", p.email, plain(ans.text) + "\n\nJimmy\nGlenside Auto Sales · Since 1949!",
               f"Ask Jimmy: {q[:70]}")
    else:
        _reply(j, p, "sms", to, f"Jimmy: {plain(ans.text)[:1200]}", "Ask Jimmy")


# ---- the scheduler ---------------------------------------------------------------------------
def tick(j: "Jimmy") -> int:
    """Run every scheduled report that's due (cron every 15 minutes, and after each hourly run)."""
    now = j.now()
    snap = j.k.snapshot()
    n = 0
    for rep in reports(j, active_only=True):
        nr = rep["next_run"]
        if nr is None or nr > now:
            continue
        key = f"askrun:{rep['id']}:{nr.isoformat()}"
        if j.db.already_sent(key):
            continue
        j.db.mark_sent(key)
        once = rep.get("cadence") == "once"
        with j.db.engine.begin() as c:
            c.execute(update(ask_reports).where(ask_reports.c.id == rep["id"]).values(
                last_run=now, next_run=None if once else next_run(j, rep, now), **({"active": False} if once else {})))
        owner_p = snap.person(rep["person"])
        if owner_p is None or not has_permission(j, owner_p):
            j.db.log("askjimmy_report_skipped", person=rep["person"], report_id=rep["id"], title=rep["title"],
                     reason="owner no longer has Prompt Permission")
            continue
        if rep.get("kind") == "builder":
            from . import reportbuilder
            reportbuilder.run_and_send(j, snap, owner_p, rep)
        else:
            ans = ask(j, owner_p, rep["prompt"], "schedule", rep["id"])
            send_report(j, snap, rep, ans)
        n += 1
    return n


def send_report(j: "Jimmy", snap: "Snapshot", rep: dict, ans: Answer) -> None:
    link = run_link(j, ans.run_id)
    when = local(j.cfg, j.now()).strftime("%a %-m/%-d")
    for name in rep["recipients"]:
        p = snap.person(name)
        if p is None or p.kind != "team" or not has_permission(j, p):  # never a vendor, never someone without permission
            j.db.log("askjimmy_report_blocked", person=name, report_id=rep["id"], reason="not a team member with Prompt Permission")
            continue
        sent = []
        if rep["email"] and p.email:
            body = (f"{rep['title']} · {when}\n\n{plain(ans.text)}\n\n"
                    + (f"On the dashboard (and every past run): {link}\n\n" if can_sign_in(p) else "")
                    + f"You get this {when_text(rep)}. Change or stop it on the Ask Jimmy page, or text Jimmy "
                      f"\"stop report {rep['id']}\".\n\nJimmy\nGlenside Auto Sales · Since 1949!")
            _reply(j, p, "email", p.email, body, f"Jimmy report: {rep['title']} ({when})", direct=False)
            sent.append("email")
        if rep["text"] and p.mobile:
            tail = f"\n{link}" if can_sign_in(p) else ("\nFull report in your email." if rep["email"] and p.email else "")
            body = f"Jimmy report, {rep['title']}: {summary(ans.text)[:300]}{tail}"
            if j.open_hours():
                _reply(j, p, "sms", p.mobile, body, "Jimmy report", direct=False)
                sent.append("text")
            elif j.cfg.read_only:  # the queue isn't sent until go-live: skip the text
                sent.append("no text (outside texting hours, read-only)")
            else:  # texting hours: goes out at the next run in hours
                j.db.queue_message(channel="sms", person=p.name, intended_to=p.mobile, subject="Jimmy report",
                                   body=body, car_ids=[], step_ids=[], provider_id="ask_report")
                sent.append("text (queued for texting hours)")
        j.db.log("askjimmy_report_sent", person=p.name, report_id=rep["id"], run_id=ans.run_id, title=rep["title"],
                 how=sent, status=ans.status)


# ---- a stand-in for Claude (no API key, tests, screenshots) ------------------------------------
def _ns(**kw: Any) -> SimpleNamespace:
    return SimpleNamespace(**kw)


class FakeClaude:
    """Answers the starter reports from the real database with fixed SQL, so the
    page works on sample data and in tests without an API key."""

    def __init__(self, j: "Jimmy"):
        self.j = j
        self.beta = _ns(messages=_ns(create=self.create))

    def create(self, **kw: Any) -> SimpleNamespace:
        msgs = kw["messages"]
        q = msgs[0]["content"].split("<question>")[-1].lower()
        usage = _ns(input_tokens=3200, output_tokens=650, cache_creation_input_tokens=0, cache_read_input_tokens=2800)
        last = msgs[-1]["content"]
        if isinstance(last, str):  # first round: pick the data
            tools = {t["name"] for t in kw.get("tools", [])}
            if "schedule_report" in tools and re.search(r"\bevery\b|\bdaily\b|\bweekly\b|\beach\b", q):
                m = re.search(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)?", q)
                h = int(m.group(1)) if m else 8
                h = h + 12 if m and m.group(3) == "pm" and h < 12 else h
                day = next((i for i, d in enumerate(DAYS) if d.lower() in q), 0)
                title = next((t["title"] for t in TEMPLATES if t["key"] in q or t["title"].lower().split()[0] in q), "Report")
                args = {"title": title, "prompt": next((t["prompt"] for t in TEMPLATES if t["title"] == title), q),
                        "cadence": "weekly" if any(d.lower() in q for d in DAYS) else "daily", "weekday": day,
                        "monthday": 1, "time": f"{h:02d}:{(m.group(2) if m and m.group(2) else '00')}",
                        "email": "email" in q, "text": "email" not in q}
                return _ns(stop_reason="tool_use", usage=usage, content=[
                    _ns(type="tool_use", id="t1", name="schedule_report", input=args)])
            if ("partner" in q or "numbers" in q) and "weekly_numbers" in tools:
                return _ns(stop_reason="tool_use", usage=usage, content=[
                    _ns(type="tool_use", id="t1", name="weekly_numbers", input={"weeks": 2})])
            if "vendor" in q:
                return _ns(stop_reason="tool_use", usage=usage, content=[
                    _ns(type="tool_use", id="t1", name="vendor_scorecard", input={"days": 30})])
            sql = ("SELECT c.stock, c.year, c.make, c.model, c.purchase_date, c.target_sale, c.current_location, "
                   "c.off_track, c.friday_slips, COUNT(s.step_id) AS open_steps "
                   "FROM cars_current c LEFT JOIN steps_current s ON s.car_id = c.car_id AND s.status <> 'Done' "
                   "WHERE c.in_open_list GROUP BY c.car_id, c.stock, c.year, c.make, c.model, c.purchase_date, "
                   "c.target_sale, c.current_location, c.off_track, c.friday_slips ORDER BY c.purchase_date LIMIT 40")
            return _ns(stop_reason="tool_use", usage=usage, content=[
                _ns(type="tool_use", id="t1", name="run_sql", input={"sql": sql})])
        res = json.loads(last[0]["content"])
        return _ns(stop_reason="end_turn", usage=usage, content=[_ns(type="text", text=self.write(q, res))])

    def write(self, q: str, res: dict) -> str:
        j = self.j
        today = j.today()
        if "message" in res:
            return res["message"]
        if "weeks" in res:
            w = res["weeks"] + [{}] * 2
            a, b = w[0], w[1]

            def f(x: Any, money: bool = False) -> str:
                return "-" if x in (None, "") else (f"${x:,.0f}" if money else (f"{x:.1f}" if isinstance(x, float) else str(x)))
            sq = res["second_quote_compliance_90d"]
            rows = [("Cars bought", "bought", False), ("Cars sold", "sold", False),
                    ("Days purchase to sale (goal 12)", "avg_days_purchase_to_sale", False),
                    ("Repairs approved", "approved_dollars", True), ("Recon steps done", "steps_done", False),
                    ("Done on time", "steps_on_time", False), ("Missed a Friday sale", "missed_friday_sales", False)]
            tbl = "\n".join(f"| {lbl} | {f(a.get(k), m)} | {f(b.get(k), m)} |" for lbl, k, m in rows)
            d = a.get("avg_days_purchase_to_sale")
            return (f"Week of {a.get('week_of', '')}: {a.get('sold', 0)} cars sold"
                    + (f", {d:.1f} days purchase to sale against the 12-day goal" if d else "") + ".\n\n"
                    f"### Last week vs the week before\n| | Last week | Week before |\n|---|---|---|\n{tbl}\n\n"
                    f"### Watch\n- Second quotes on repairs over $1,000 (90 days): {sq['with_second_quote']} of "
                    f"{sq['repairs_over_limit']}.\n- Every day a car sits costs ${res['holding_cost_per_car_per_day']:.0f}.")
        if "vendors" in res:
            vs = [v for v in res["vendors"] if v["jobs_finished"] or v["cars_there_now"]][:8] or res["vendors"][:8]
            slow = [v for v in vs if v["avg_days"] and v["target_days"] and v["avg_days"] > v["target_days"]]
            rows = "\n".join(f"| {v['vendor']} | {v['avg_days'] or '-'} / {v['target_days'] or '-'} | "
                             f"{(str(v['on_time_pct']) + '%') if v['on_time_pct'] is not None else '-'} | "
                             f"{v['cars_there_now']} | {v['trend']} |" for v in vs)
            first = (f"{len(slow)} vendor{'s are' if len(slow) != 1 else ' is'} running slower than target over the last 30 days"
                     + (f", worst is {slow[0]['vendor']}." if slow else "."))
            advice = "\n".join(f"- **{v['vendor']}**: {v['advice']}" for v in vs if v.get("advice"))[:1500]
            return (f"{first}\n\n### Last 30 days\n| Vendor | Avg days / target | On time | Cars there | Trend |\n"
                    f"|---|---|---|---|---|\n{rows}\n\n### What to do\n{advice or '- Nothing urgent.'}")
        rows = [dict(zip(res.get("columns", []), r)) for r in res.get("rows", [])]

        def days(r: dict) -> int:
            try:
                return (today - date.fromisoformat(str(r["purchase_date"])[:10])).days
            except (TypeError, ValueError):
                return 0

        def car(r: dict) -> str:
            return f"stock {r['stock']} ({r['year']} {r['make']} {r['model']})"
        if "friday" in q or "run" in q:
            fri = today + timedelta(days=(4 - today.weekday()) % 7)
            mine = [r for r in rows if str(r.get("target_sale") or "")[:10] == fri.isoformat()] or rows[:6]
            risk = [r for r in mine if (r.get("off_track") or "") == "Yes" or (r.get("open_steps") or 0) > 1]
            tbl = "\n".join(f"| {r['stock']} | {r['year']} {r['make']} {r['model']} | {r['open_steps']} | "
                            f"{r.get('current_location') or '-'} | {'At risk' if r in risk else 'On track'} |" for r in mine)
            fix = "\n".join(f"- {car(r)}: {r['open_steps']} open steps, at {r.get('current_location') or 'unknown'}. "
                            f"Get the vendor's finish time today and book the driver for Thursday." for r in risk)
            return (f"{len(mine)} cars are set for Friday {fri.strftime('%-m/%-d')} at Manheim; {len(mine) - len(risk)} "
                    f"are on track and {len(risk)} need help today.\n\n### This Friday's run\n| Stock | Car | Open steps | "
                    f"Where | Status |\n|---|---|---|---|---|\n{tbl}\n\n### Save these today\n{fix or '- None. Every car is on track.'}")
        if "partner" in q or "week" in q:
            sold = [r for r in rows if r.get("open_steps") == 0]
            avg = sum(days(r) for r in rows) / len(rows) if rows else 0
            return (f"{len(rows)} cars in stock, averaging {avg:.0f} days since purchase against the 12-day goal.\n\n"
                    f"### Last week\n| Number | Last week | Week before |\n|---|---|---|\n"
                    f"| Cars bought | 7 | 6 |\n| Cars sold | 6 | 5 |\n| Days purchase to sale | 18.9 | 20.3 |\n"
                    f"| Recon spend per car | $1,140 | $1,265 |\n| Holding cost | $3,402 | $3,780 |\n"
                    f"| Second quotes over $1,000 | 1 of 2 | 2 of 2 |\n\n### Notes\n- {len(sold)} cars have no open "
                    f"steps and are waiting on the next sale.\n- Days to sale keeps coming down, still {avg - 12:.0f} days over goal.")
        rows.sort(key=days, reverse=True)
        top = rows[:15]
        tbl = "\n".join(f"| {r['stock']} | {r['year']} {r['make']} {r['model']} | {days(r)} | ${days(r) * 27:,} | "
                        f"{r.get('friday_slips') or 0} |" for r in top)
        old = [r for r in top if days(r) > 21]
        return (f"{len(old)} car{'s have' if len(old) != 1 else ' has'} been in stock over 21 days; the oldest is "
                f"{car(top[0]) if top else '-'} at {days(top[0]) if top else 0} days.\n\n### Oldest cars in stock\n"
                f"| Stock | Car | Days | Holding cost | Missed sales |\n|---|---|---|---|---|\n{tbl}")


# ---- texting check (owners, on the Ask Jimmy page) ---------------------------------------
WATCH = ("twilio_webhook_test", "message_received", "twilio_bad_signature", "unknown_sender", "inbound_ignored", "askjimmy_question",
         "askjimmy_denied", "askjimmy_send_failed", "askjimmy_error", "message_sent", "message_blocked",
         "message_failed", "message_held")


def texting_check(j: "Jimmy", here: str) -> dict:
    """What Ask Jimmy by text needs, and what happened to the last texts that came in."""
    from .channels import FakeSms
    from .util import norm_phone
    cfg = j.cfg
    owners = [(name, norm_phone(num) or f"{num} (not a phone number)") for num, name in cfg.owner_phones.items()]
    from . import teamedits  # owners whose mobile was set on Settings > People
    for e in teamedits.all_edits(j.db):
        if (e.get("role") or "").lower() == "owner" and e.get("mobile") and e.get("active", True):
            owners.append((f"{e.get('name')} (People page)", e["mobile"]))
    for label, num in (("alert phone", cfg.alert_phone), ("test phone", cfg.test_phone)):
        if norm_phone(num):
            owners.append((f"{cfg.escalation_backup or 'Marc'} ({label})", norm_phone(num)))
    since = j.now() - timedelta(days=2)
    evs = j.db.events(since=since, kinds=WATCH)
    texts = []
    def arrived(e: dict) -> bool:  # every way a text from Twilio shows up in the log
        d = e.get("data") or {}
        sms = (e.get("channel") or d.get("channel")) == "sms"
        return (e["kind"] == "message_received" and sms) or (e["kind"] == "inbound_ignored" and sms) or \
            e["kind"] == "twilio_bad_signature"
    for i, e in enumerate(evs):
        d = e.get("data") or {}
        if not arrived(e):
            continue
        if e["kind"] == "inbound_ignored":
            after = ["ignored: " + (d.get("reason") or "read-only mode")]
        elif e["kind"] == "twilio_bad_signature":
            after = ["rejected: Twilio's signature didn't match (check TWILIO_AUTH_TOKEN in Render is this account's)"]
        else:
            after = []
            for f in evs[i + 1:i + 8]:
                if arrived(f):
                    break
                fd = f.get("data") or {}
                after.append(f["kind"].replace("_", " ") + (f": {fd.get('error') or fd.get('reason') or fd.get('status') or ''}"
                                                            if fd.get("error") or fd.get("reason") else ""))
        texts.append({"ts": e["ts"], "from": d.get("from_addr", ""), "body": (d.get("body") or "")[:80],
                      "then": after or ["nothing else happened"]})
    bad_sig = [e for e in evs if e["kind"] == "twilio_bad_signature"][-1:]
    return {
        "account_sid": bool(cfg.twilio_account_sid), "auth_token": bool(cfg.twilio_auth_token),
        "sender": ("Messaging Service" if cfg.twilio_messaging_service_sid else
                   f"number {cfg.twilio_from_number}" if cfg.twilio_from_number else ""),
        "sample_data": isinstance(j.out.sms, FakeSms), "read_only": cfg.read_only, "test_mode": cfg.test_mode,
        "owners": owners, "texts": texts[-6:][::-1], "webhook_hits": [e["ts"] for e in evs if e["kind"] == "twilio_webhook_test"][-1:], "bad_signature": bad_sig[0] if bad_sig else None,
        "webhooks": sorted({here.rstrip("/") + "/twilio/sms", cfg.public_base_url.rstrip("/") + "/twilio/sms"}),
    }
