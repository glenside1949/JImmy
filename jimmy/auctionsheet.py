"""The Thursday night auction sheet (Marc, Dec 13: "Thursday night at 8 PM, I would
like this list recreated and emailed").

It recreates the sheet Glenside keeps for each Friday sale ("12-11-26 Auction
Sheet.pdf"): one row per car going to that sale, same columns, same order
(grouped by make the way the sheet is), and a blank Sold Price column to fill in
at the sale. Every Thursday at 8 PM Eastern Jimmy emails it to the people on the
list (owners by default) as a PDF, with the same table in the email itself.

Columns and where each one comes from:
  Run #          the Inventory field "Run #", and the sheet's order (runnum.py); blank and last when a car has none
  DAYS           days from IN STOCK to the sale date
  IN STOCK       the Inventory "In Stock" date
  YEAR, MAKE, MODEL & TRIM, Miles, Stock Number, Source, Buyer: the car details
  CR, PAID, Date We Paid, ARB, Total Recon, Estimates, Principal, Title Status:
                 read from the Inventory field with that name. Jimmy finds each by its
                 name; an owner can pick the right field on the sheet page.
                 PAID, Total Recon and Estimates are the Cost review's numbers (costreview.py,
                 Marc, Dec 21): a price typed in Jimmy wins, Total Recon = every cost on the
                 car, Estimates = what Billing expects but has no bill for yet.
  Floor          PAID - ARB + Total Recon + Estimates (how last week's sheet adds up); "NO PRICE"
                 when the car has no purchase price
  Sold Price     blank, filled in by hand at the sale

  A car pulled from this run (pulled.py) stays on the sheet, marked PULLED there.

Which cars: exactly the auction list's cars (auction.cars_for), so the two always
match: IN STOCK or PENDING with this sale as the Target Run Date. Until Dec 21 the
sheet also took cars with no Target Run Date and cars whose sale had passed, which put
the whole lot (163 cars) on a 50-car sale (Marc, Dec 21).

The sheet only reads. Whether it goes out while Jimmy is still read-only is an
owner setting on the page (on by default, like Ask Jimmy reports).
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, Any

from . import auction, carpage, salecal
from .models import Car, Snapshot
from .util import local

if TYPE_CHECKING:
    from .engine import Jimmy

SEND_HOUR = 20  # 8 PM Eastern, on the sale-cutoff day (Thursday)
KEY_TO = "setting:auction_sheet:to"
KEY_READ_ONLY = "setting:auction_sheet:read_only_ok"
KEY_FIELD = "setting:auction_sheet:field:"

COLUMNS = [("run", "Run #"), ("days", "DAYS"), ("in_stock", "IN STOCK"), ("cr", "CR"), ("year", "YEAR"),
           ("make", "MAKE"), ("model", "MODEL & TRIM"), ("miles", "Miles"), ("stock", "Stock Number"),
           ("source", "Source"), ("buyer", "Buyer"), ("paid", "PAID"), ("date_paid", "Date We Paid"),
           ("arb", "ARB"), ("recon", "Total Recon"), ("estimates", "Estimates"), ("principal", "Principal"),
           ("floor", "Floor"), ("title", "Title Status"), ("sold", "Sold Price")]
NO_PRICE = "NO PRICE"  # no purchase price: costs alone are not a Floor
MONEY = ("paid", "arb", "recon", "estimates", "principal", "floor")

# Inventory fields read by name: (label on the sheet, phrases that name it best first, words that rule a field out)
FIELDS: dict[str, tuple[str, tuple[tuple[str, ...], ...], tuple[str, ...]]] = {
    "run": ("Run #", (("run", "number"), ("run", "no"), ("run", "num"), ("run", "order"), ("run",)),
            ("date", "target", "red", "list", "sale", "notes", "status", "cost", "again", "lane")),
    "cr": ("CR", (("cr",), ("condition", "report"), ("cr", "grade"), ("condition", "grade"), ("grade",)), ()),
    "paid": ("PAID", (("paid",), ("purchase", "price"), ("price", "paid"), ("buy", "price"), ("purchase", "cost")),
             ("date", "we", "by", "status")),
    "date_paid": ("Date We Paid", (("date", "we", "paid"), ("date", "paid"), ("paid", "date"), ("paid", "on")), ()),
    "arb": ("ARB", (("arb",), ("arbitration",), ("arb", "credit")), ("date", "status")),
    "recon": ("Total Recon", (("total", "recon"), ("recon", "total"), ("recon", "cost"), ("recon",)),
              ("unbilled", "date", "status", "estimate", "estimates")),
    "estimates": ("Estimates", (("estimates",), ("estimate",)), ("date", "status", "approved")),
    "principal": ("Principal", (("principal",), ("floor", "plan", "balance"), ("nextgear", "balance")), ("date",)),
    "title": ("Title Status", (("title", "status"), ("title",)), ("clerk", "date")),
}

# Make order of last week's sheet (GM, Ford, Stellantis, then the rest); unknown makes go after, A to Z.
MAKE_ORDER = ["CADILLAC", "BUICK", "GMC", "CHEVROLET", "FORD", "RAM", "JEEP", "CHRYSLER", "DODGE", "LINCOLN",
              "TESLA", "HYUNDAI", "KIA", "HONDA", "TOYOTA", "SUBARU", "NISSAN", "INFINITI", "MAZDA", "VOLKSWAGEN",
              "AUDI", "MERCEDES-BENZ", "BMW", "LAND ROVER", "FIAT", "ALFA ROMEO"]
MAKE_ALIASES = {"CHEVY": "CHEVROLET", "VW": "VOLKSWAGEN", "MERCEDES": "MERCEDES-BENZ", "MERCEDES BENZ": "MERCEDES-BENZ",
                "LANDROVER": "LAND ROVER", "ALFA": "ALFA ROMEO", "DODGE RAM": "RAM"}


# ---- reading values ------------------------------------------------------------------------
def _words(s: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", (s or "").lower()) if w]


def _score(code: str, label: str, phrases: tuple[tuple[str, ...], ...], avoid: tuple[str, ...]) -> tuple | None:
    best = None
    for text in (label, code):
        ws = _words(text)
        if not ws or any(a in ws for a in avoid):
            continue
        for i, ph in enumerate(phrases):
            if all(p in ws for p in ph):
                exact = 0 if ws == list(ph) else 1
                cand = (i, exact, len(ws), len(text))
                best = cand if best is None or cand < best else best
                break
    return best


def all_codes(j: "Jimmy", snap: Snapshot) -> tuple[list[str], dict[str, str]]:
    """Every Inventory field code Jimmy has seen, and its name in Kintone when known."""
    from .fields import field_list
    raw = getattr(j, "kintone_raw", None)
    codes = field_list(j, snap)
    try:
        names = raw.labels() if raw is not None else {}
    except Exception:  # noqa: BLE001
        names = {}
    return codes, names or {}


def field_codes(j: "Jimmy", snap: Snapshot) -> dict[str, str]:
    """Sheet column -> Inventory field code ('' when not found). An owner's pick wins."""
    codes, names = all_codes(j, snap)
    out: dict[str, str] = {}
    taken: set[str] = set()
    for name, (_label, phrases, avoid) in FIELDS.items():
        picked = j.db.get(KEY_FIELD + name) or ""
        if picked:
            out[name] = picked
            continue
        scored = [(s, c) for c in codes if c not in taken and (s := _score(c, names.get(c, ""), phrases, avoid))]
        if name == "arb":  # money, not "Purchase ARB Notes" or "Purchase ARB Requested" (a date)
            scored = [(s, c) for s, c in scored if _is_money(snap, c)]
        if name == "run":  # a number, or blank on every car
            scored = [(s, c) for s, c in scored if _some_number(snap, c)]
        out[name] = min(scored)[1] if scored else ""
        if out[name]:
            taken.add(out[name])
    return out


def _is_money(snap: Snapshot, code: str) -> bool:
    """Some car has a value in this field, and every value is a number."""
    vals = [v for c in snap.cars if (v := (c.details or {}).get(code)) not in (None, "")]
    return bool(vals) and all(_num(v) is not None for v in vals)


def _some_number(snap: Snapshot, code: str) -> bool:
    vals = [v for c in snap.cars if (v := (c.details or {}).get(code)) not in (None, "")]
    return not vals or any(_num(v) is not None for v in vals)


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("$", "").replace(",", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    try:
        x = float(s.strip("()"))
    except ValueError:
        return None
    return -x if neg else x


def money(x: float | None) -> str:
    if x is None:
        return ""
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def _date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    s = str(v or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _mdy(d: date | None) -> str:
    return f"{d:%m/%d/%Y}" if d else ""


def _cr(v: Any) -> str:
    x = _num(v)
    if x is None:
        return str(v or "").strip()
    return f"{x:g}"


def _make(m: str) -> str:
    u = re.sub(r"\s+", " ", (m or "").strip().upper())
    return MAKE_ALIASES.get(u, u)


# ---- the sheet -----------------------------------------------------------------------------
@dataclass
class Sheet:
    sale: date
    rows: list[dict[str, str]]
    made_at: datetime
    codes: dict[str, str] = field(default_factory=dict)
    totals: dict[str, float] = field(default_factory=dict)
    announce: list[dict] = field(default_factory=list)  # known issues not fixed at the final check
    reviewed: tuple[int, int] = (0, 0)  # cost review: cars ticked, cars that need it

    @property
    def filename(self) -> str:
        return f"{self.sale:%m-%d-%y} Auction Sheet.pdf"

    @property
    def title(self) -> str:
        return f"Auction sheet for {self.sale:%a %m/%d/%Y}"


def sale_for(j: "Jimmy", today: date | None = None) -> date:
    return auction.sale_for(j, today)


def cars_for(snap: Snapshot, sale: date) -> list[Car]:
    """The auction list's cars, grouped by make (build() then puts them in run number order)."""
    rank = {m: i for i, m in enumerate(MAKE_ORDER)}
    return sorted(auction.cars_for(snap, sale), key=lambda c: (rank.get(_make(c.make), len(MAKE_ORDER)), _make(c.make),
                                       (c.model or "").upper(), c.year or "", c.stock or ""))


def build(j: "Jimmy", snap: Snapshot, sale: date | None = None) -> Sheet:
    from . import costreview, pulled, runnum
    sale = sale or sale_for(j)
    codes = field_codes(j, snap)
    pulls = pulled.by_car(j, sale)
    rows: list[dict[str, str]] = []
    announce: list[dict] = []
    tot = {k: 0.0 for k in MONEY}
    from . import knownissues
    cars, nums = runnum.in_order(j, snap, cars_for(snap, sale), codes)
    figs = costreview.figures(j, snap, cars, codes)
    for c in cars:
        d = c.details or {}
        f = figs[c.id]

        def val(name: str) -> str:
            code = codes.get(name, "")
            return str(d.get(code, "")).strip() if code else ""
        paid, arb, recon, ests, floor, principal = f.paid, f.arb, f.cost, f.est, f.floor, _num(val("principal"))
        for k, x in (("paid", paid), ("arb", arb), ("recon", recon), ("estimates", ests), ("principal", principal),
                     ("floor", floor)):
            tot[k] += x or 0
        ins = c.purchase_date
        rows.append({
            "run": nums[c.id],
            "days": str((sale - ins).days) if ins else "",
            "in_stock": _mdy(ins),
            "cr": _cr(val("cr")),
            "year": c.year or "",
            "make": _make(c.make),
            "model": (c.model or "").upper(),
            "miles": str(c.miles) if c.miles is not None else "",
            "stock": c.stock or "",
            "source": (c.source or "").upper(),
            "buyer": c.buyer or "",
            "paid": money(paid),
            "date_paid": _mdy(_date(val("date_paid"))) or val("date_paid"),
            "arb": money(arb),
            "recon": money(recon),
            "estimates": money(ests),
            "principal": money(principal),
            "floor": money(floor) if floor is not None else NO_PRICE,
            "title": f.title,  # typed on Office > Titles, else Kintone's
            "sold": "PULLED" if c.id in pulls else "",
            "_pulled": pulls[c.id]["reason"] if c.id in pulls else "",
            "_car": c.id,
            "_path": carpage.path(j.cfg, c),
        })
        dis = knownissues.disclosures(j, c)
        if dis:  # Marc, Dec 17: known issues left not fixed are announced at the sale
            announce.append({"run": nums[c.id] or "?", "stock": c.stock or "", "car": " ".join(x for x in (c.year, c.make, c.model) if x),
                             "items": [knownissues.disclose_text(m) for m in dis]})
    return Sheet(sale=sale, rows=rows, made_at=j.now(), codes=codes, totals=tot, announce=announce,
                 reviewed=costreview.progress(j, sale, figs, pulls))


def announce_html(sheet: Sheet) -> str:
    """'Announce at the sale': each car's known issues the final check left not fixed (inline styles, for email)."""
    if not sheet.announce:
        return ""
    li = "".join(f"<li style='margin:2px 0'><b>Run {escape(a['run'])} · Stock {escape(a['stock'])}</b> {escape(a['car'])}: "
                 f"{escape('; '.join(a['items']))}</li>" for a in sheet.announce)
    return ("<div style='font-family:Arial,sans-serif;font-size:13px;margin-top:10px'><b style='color:#c62828'>"
            f"Announce at the sale ({len(sheet.announce)} car{'s' if len(sheet.announce) != 1 else ''})</b>"
            f"<div style='color:#666;font-size:12px'>Known issues the final check marked not fixed.</div>"
            f"<ul style='margin:4px 0;padding-left:18px'>{li}</ul></div>")


# ---- output: HTML table (email body, dashboard) and PDF (attachment) --------------------------
RIGHT = {"run", "days", "miles"} | set(MONEY)


def html_table(sheet: Sheet, base: str | None = None, edit: bool = False) -> str:
    """Inline styles only, so it looks the same in every email app. Unless base is None,
    each Stock Number links to the car's dashboard page (base + /dashboard/car/...).
    edit (dashboard only): cars can be moved (runorder.py)."""
    from . import runorder
    th = "style='border:1px solid #999;padding:3px 4px;background:#eef1f5;font-size:11px;white-space:nowrap'"
    out = [f"<thead><tr>{''.join(f'<th {th}>{escape(lbl)}</th>' for _k, lbl in COLUMNS)}</tr></thead><tbody>"]
    for r in sheet.rows:
        cells = []
        for k, _lbl in COLUMNS:
            v = r.get(k, "")
            if k == "stock" and base is not None and r.get("_path"):
                v_html = f"<a href='{escape(base)}/dashboard{escape(r['_path'])}'>{escape(v)}</a>"
            elif k == "sold" and r.get("_pulled"):
                v_html = f"<b style='color:#c62828'>PULLED: {escape(r['_pulled'])}</b>"
            elif k == "run" and edit:
                v_html = runorder.cell(v, r.get("stock", ""))
            else:
                v_html = escape(v)
            al = "right" if k in RIGHT else "left"
            cells.append(f"<td{' class=ron' if edit and k == 'run' else ''} style='border:1px solid #ccc;padding:2px 4px;font-size:11px;text-align:{al};"
                         f"white-space:nowrap'>{v_html}</td>")
        tint = " style='background:#fdecea'" if r.get("_pulled") else ""
        if edit:
            tint += runorder.row_attrs(r["_car"], r.get("stock", ""))
        out.append(f"<tr{tint}>{''.join(cells)}</tr>")
    return f"<table style='border-collapse:collapse;font-family:Arial,sans-serif'>{''.join(out)}</tbody></table>"


def summary(sheet: Sheet) -> str:
    n = len(sheet.rows)
    t = sheet.totals
    n_pulled = sum(1 for r in sheet.rows if r.get("_pulled"))
    return (f"{n} car{'s' if n != 1 else ''} for the {sheet.sale:%a %m/%d/%Y} sale"
            + (f" ({n_pulled} PULLED from this run)" if n_pulled else "") + f" · PAID {money(t['paid'])} · "
            f"Total Recon {money(t['recon'])} · Estimates {money(t['estimates'])} · Floor {money(t['floor'])}"
            + (f" · cost review {sheet.reviewed[0]} of {sheet.reviewed[1]} cars done" if n else "")
            + (f" · {len(sheet.announce)} to announce" if sheet.announce else ""))


# Widths and the smaller-print columns are measured off Marc's printout of 12/18 (scaled to the page).
PDF_WIDTHS = {"run": 37, "days": 36, "in_stock": 51, "cr": 19, "year": 31, "make": 83, "model": 173, "miles": 47,
              "stock": 77, "source": 128, "buyer": 46, "paid": 47, "arb": 41, "recon": 65, "estimates": 56,
              "principal": 49, "floor": 47, "title": 67, "sold": 89}
PDF_SMALL = {"in_stock", "cr", "year", "make", "model", "source"}


def pdf(sheet: Sheet, cfg: Any = None) -> bytes:
    """Letter landscape laid out like Marc's own printout (Dec 21): 22 cars a page, narrow columns for
    the short values, wide ones for MODEL & TRIM, Source and Sold Price, header row on every page.
    Date We Paid isn't on his printout, so it stays on the dashboard and in the email only."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle

    buf = io.BytesIO()
    size = landscape(letter)
    margin = 0.2 * inch
    cols = [(k, lbl) for k, lbl in COLUMNS if k in PDF_WIDTHS]
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=margin, rightMargin=margin, topMargin=0.2 * inch,
                            bottomMargin=0.3 * inch, title=sheet.title, author="Jimmy, Glenside Auto Sales")
    scale = (size[0] - 2 * margin) / sum(PDF_WIDTHS.values())
    data = [[lbl for _k, lbl in cols]]
    for r in sheet.rows:
        data.append([r.get(k, "") for k, _ in cols])
    t = Table(data, colWidths=[PDF_WIDTHS[k] * scale for k, _ in cols],
              rowHeights=[22] + [23.2] * len(sheet.rows), repeatRows=1)
    style = [("FONT", (0, 0), (-1, -1), "Helvetica", 7.2), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#bbbbbb")),
             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
             ("LEFTPADDING", (0, 0), (-1, -1), 1.5), ("RIGHTPADDING", (0, 0), (-1, -1), 1.5)]
    from reportlab.pdfbase.pdfmetrics import stringWidth
    for i, (k, lbl) in enumerate(cols):  # long model names and sources shrink to fit their cell
        room = PDF_WIDTHS[k] * scale - 3
        for ri, text in enumerate([lbl] + [r.get(k, "") for r in sheet.rows]):
            font = "Helvetica" if ri else "Helvetica-Bold"
            fs = 6 if k in PDF_SMALL else 7.2 if ri else 6.6
            w = stringWidth(text, font, fs)
            fs = max(3.5, fs * room / w) if w > room else fs
            # leading set so every size of print sits on the same line across the row
            style.append(("FONT", (i, ri), (i, ri), font, fs, 2 * (fs - 2.6)))
    sold = [k for k, _ in cols].index("sold")
    for ri, r in enumerate(sheet.rows, 1):
        if r.get("_pulled"):
            style.append(("TEXTCOLOR", (sold, ri), (sold, ri), colors.HexColor("#c62828")))
    t.setStyle(TableStyle(style))
    when = local(cfg, sheet.made_at) if cfg is not None else sheet.made_at
    head = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=8, leading=10)
    sub = ParagraphStyle("s", fontName="Helvetica", fontSize=6, leading=8, textColor=colors.HexColor("#444444"))
    story = [Paragraph(escape(f"Glenside Auto Sales · {sheet.title}"), head),
             Paragraph(escape(summary(sheet) + f" · made by Jimmy {when:%a %m/%d %I:%M %p}"), sub),
             Spacer(1, 4), t]
    if sheet.announce:  # known issues left not fixed at the final check
        ah = ParagraphStyle("a", fontName="Helvetica-Bold", fontSize=7, leading=9, textColor=colors.HexColor("#c62828"))
        ai = ParagraphStyle("ai", fontName="Helvetica", fontSize=6, leading=8, leftIndent=6)
        story += [Spacer(1, 6), Paragraph(f"Announce at the sale ({len(sheet.announce)})", ah)]
        story += [Paragraph(f"<b>Run {escape(a['run'])} · Stock {escape(a['stock'])}</b> {escape(a['car'])}: "
                            f"{escape('; '.join(a['items']))}", ai) for a in sheet.announce]

    def footer(canvas: Any, doc_: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 5.5)
        canvas.drawRightString(size[0] - margin, 0.2 * inch, f"{sheet.filename[:-4]} · page {doc_.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# ---- who gets it, and the Thursday 8 PM send -------------------------------------------------
def recipients(j: "Jimmy", snap: Snapshot) -> tuple[list[str], bool]:
    """(emails, saved_by_an_owner). Default: every owner with an email (Team tab, or the
    owner emails Render knows before the Team tab is filled)."""
    saved = j.db.get(KEY_TO)
    if saved is not None:
        return [e for e in (x.strip() for x in re.split(r"[,;\s]+", saved)) if e], True
    emails = [p.email.strip() for p in snap.team if p.role.lower() == "owner" and p.email
              and p.contact_status != "Inactive"]
    emails += list(j.cfg.owner_emails or [])
    return list(dict.fromkeys(e.lower() for e in emails if e)), False


EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def save_recipients(j: "Jimmy", text: str, by: str) -> str:
    emails = [e for e in (x.strip().lower() for x in re.split(r"[,;\s]+", text or "")) if e]
    bad = [e for e in emails if not EMAIL_RE.match(e)]
    if bad:
        return f"Not saved: {', '.join(bad)} doesn't look like an email address."
    j.db.put(KEY_TO, ", ".join(dict.fromkeys(emails)))
    j.db.log("auction_sheet_recipients", person=by, actor=by, to=emails)
    return f"Saved. The Thursday auction sheet goes to {', '.join(emails) or 'nobody (turned off)'}."


def read_only_ok(j: "Jimmy") -> bool:
    return (j.db.get(KEY_READ_ONLY) or "1") == "1"


def _outbox(j: "Jimmy") -> Any:
    """The people on the list were chosen by an owner, so the sheet goes straight to them:
    past test mode and the pilot allow-list, and (if the owner setting allows) past read-only."""
    import copy

    from .channels import Outbox
    cfg = copy.copy(j.cfg)
    cfg.read_only = False
    cfg.test_mode = False
    cfg.allow_list = []
    ob = Outbox(cfg, j.db, j.out.sms, j.out.email, None)
    ob.clock = j.out.clock
    return ob


def send(j: "Jimmy", snap: Snapshot, sale: date | None = None, to: list[str] | None = None, by: str = "Jimmy") -> int:
    """Email the sheet. Returns how many emails went out."""
    sheet = build(j, snap, sale)
    to = to if to is not None else recipients(j, snap)[0]
    if not to:
        j.db.log("auction_sheet_skipped", sale=sheet.sale.isoformat(), reason="nobody on the list")
        return 0
    if j.cfg.read_only and not read_only_ok(j):
        j.db.log("auction_sheet_skipped", sale=sheet.sale.isoformat(), reason="read-only mode")
        return 0
    data = pdf(sheet, j.cfg)
    base = (j.cfg.public_base_url or "").rstrip("/")
    if "localhost" in base:
        base = ""
    link = f"{base}/dashboard/auction-sheet?sale={sheet.sale.isoformat()}" if base else ""
    text = (f"{sheet.title}\n\n{summary(sheet)}\n\nThe sheet is attached as a PDF."
            + (f"\nOpen it on the dashboard: {link}" if link else "")
            + "\n\nJimmy\nGlenside Auto Sales · Since 1949!")
    html = (f"<div style='font-family:Arial,sans-serif;font-size:14px'><p><b>{escape(sheet.title)}</b><br>"
            f"{escape(summary(sheet))}</p><p>The sheet is attached as a PDF"
            + (f", or <a href='{escape(link)}'>open it on the dashboard</a>" if link else "") + ".</p>"
            f"{html_table(sheet, base or None)}{announce_html(sheet)}"
            "<p style='color:#666'>Jimmy<br>Glenside Auto Sales · Since 1949!</p></div>")
    att = [{"Name": sheet.filename, "Content": data, "ContentType": "application/pdf"}]
    ob = _outbox(j)
    n = 0
    for email in to:
        try:
            if ob.send(person=email, channel="email", to=email, body=text, subject=f"{sheet.title} ({len(sheet.rows)} cars)",
                       car_ids=[r["_car"] for r in sheet.rows], kind="auction_sheet", count_toward_cap=False,
                       html=html, attachments=att):
                n += 1
        except Exception as e:  # noqa: BLE001
            j.db.log("auction_sheet_send_failed", to=email, error=repr(e)[:300])
    j.db.log("auction_sheet_sent", person=by, actor=by, sale=sheet.sale.isoformat(), cars=len(sheet.rows), to=to,
             sent=n)
    return n


def tick(j: "Jimmy", snap: Snapshot | None = None) -> int:
    """Thursday (the sale-cutoff day) at 8 PM Eastern, once per sale. Called by the
    15-minute reports cron and after each hourly run; a late run still sends until midnight."""
    now = local(j.cfg, j.now())
    today = now.date()
    sale = sale_for(j, today)
    if today != j.cutoff_for(sale) or now.hour < SEND_HOUR:
        return 0
    key = f"auction_sheet:{sale.isoformat()}"
    if j.db.already_sent(key):
        return 0
    if j.cfg.read_only and not read_only_ok(j):
        return 0  # not marked sent: it goes out if an owner allows it (or goes live) before midnight
    j.db.mark_sent(key)
    return send(j, snap or j.k.snapshot(), sale)


# ---- the dashboard page (/dashboard/auction-sheet) --------------------------------------------
# Printing the page itself (Cmd+P) also comes out landscape, table only, header on every page.
PRINT_CSS = ("<style>@page{size:letter landscape;margin:.25in}@media print{.card,.vidlink,.vidline{display:none!important}"
             ".tw{overflow:visible!important}.tw table{width:100%}.tw thead{display:table-header-group}.tw tr{break-inside:avoid}"
             ".tw th,.tw td{font-size:7.5px!important;padding:4px 2px!important;white-space:normal!important}}</style>")


def page_body(j: "Jimmy", snap: Snapshot, sheet: Sheet, owner: bool) -> str:
    to, saved = recipients(j, snap)
    q = f"?sale={sheet.sale.isoformat()}"
    when = f"{j.cutoff_for(sheet.sale):%A %m/%d} at 8 PM"
    ro = j.cfg.read_only and not read_only_ok(j)
    sent_line = ("<span class='tag late'>won't go out while Jimmy is read-only</span>" if ro else
                 f"Jimmy emails it {escape(when)} to <b>{escape(', '.join(to) or 'nobody yet')}</b>"
                 + ("" if saved else " (the owners, until you change the list)"))
    out = [PRINT_CSS, f"<div class=card><p style='margin-top:0'><b>{escape(summary(sheet))}</b></p><p>{sent_line}.</p>"
           "<p class=muted>Same cars as the <a href='/dashboard/auction'>auction list</a>: every car whose Target Run Date is "
           "this sale. A car missing here needs its Target Run Date set. Costs, estimates and Floors come from the "
           f"<a href='/dashboard/costreview{q}'>Cost review</a>.</p>"
           f"<p><a class=btn href='/dashboard/auction-sheet.pdf{q}'>Download the PDF</a> "
           f"&nbsp;<a href='/dashboard/auction-sheet?sale={j.friday_for(sheet.sale + timedelta(days=1)).isoformat()}'>Next sale</a></p></div>"]
    if owner:
        out.append("<div class=card><form method=post action='/dashboard/auction-sheet'>"
                   "<input type=hidden name=action value=send_me>"
                   f"<input type=hidden name=sale value='{sheet.sale.isoformat()}'>"
                   "<button>Email this sheet to me now</button></form><p class=muted style='margin-bottom:0'>Who gets it "
                   "and where each column comes from: <a href='/dashboard/settings/reports#auction'>Settings &gt; Auction sheet &amp; Ask Jimmy</a>."
                   "</p></div>")
    from . import runnum, runorder
    byid = {c.id: c for c in snap.cars}
    out.append(runnum.note(j, [byid[r["_car"]] for r in sheet.rows], {r["_car"]: r["run"] for r in sheet.rows}))
    edit = bool(sheet.rows) and sheet.sale >= j.today()  # (this page is owners only)
    if edit:
        out.append(runorder.bar(sheet.sale, "/dashboard/auction/order", sum(not r["run"] for r in sheet.rows)))
    tbl = html_table(sheet, "", edit) if sheet.rows else "<p>No cars for this sale.</p>"
    out.append(f"<div class=tw style='overflow-x:auto'>{tbl}</div>{announce_html(sheet)}{runorder.JS if edit else ''}")
    return "".join(out)


def settings_card(j: "Jimmy", snap: Snapshot) -> str:
    """The auction sheet's settings, shown on Owner settings (Marc, Dec 13: every setting lives under Settings)."""
    to, saved = recipients(j, snap)
    codes, names = all_codes(j, snap)
    used_codes = field_codes(j, snap)
    rows = []
    for name, (label, _p, _a) in FIELDS.items():
        used = used_codes.get(name, "")
        picked = j.db.get(KEY_FIELD + name) or ""
        filled = sum(1 for c in snap.cars if used and (c.details or {}).get(used) not in (None, ""))
        fallback = (" The Cost review's costs are used." if name == "recon" else
                    " Estimates typed on the Cost review are used." if name == "estimates" else "")
        state = (f"from <code>{escape(names.get(used) or used)}</code> · {filled} of {len(snap.cars)} cars filled"
                 if used else f"<span class='tag late'>not found</span>{fallback}")
        opts = "<option value=''>Let Jimmy find it</option>" + "".join(
            f"<option value='{escape(c, quote=True)}'{' selected' if c == picked else ''}>"
            f"{escape((names.get(c) + ' (' + c + ')') if names.get(c) and names.get(c) != c else c)}</option>"
            for c in sorted(codes, key=lambda c: (names.get(c) or c).lower()))
        rows.append(f"<tr><td><b>{escape(label)}</b></td><td>{state}</td><td><select name='{name}'>{opts}</select></td></tr>")
    return (salecal.settings_card(j) + "<div class=card id=auction><h3 style='margin-top:0'>Auction sheet</h3>"
            "<form method=post action='/dashboard/auction-sheet'><input type=hidden name=action value=to>"
            "<input type=hidden name=back value=owner><b>Send to</b> "
            f"<input name=to style='width:100%' value='{escape(', '.join(to), quote=True)}' "
            "placeholder='marc@glensideauto.com, ben@glensideauto.com'>"
            "<p class=muted>Email addresses, separated by commas. Clear the box and Save to stop the email."
            + ("" if saved else " Until you save a list it goes to the owners.") + "</p>"
            f"<label><input type=checkbox name=read_only_ok value=1{' checked' if read_only_ok(j) else ''}> "
            "Send it even while Jimmy is read-only (it only reads the cars)</label>"
            "<p><button>Save</button></p></form>"
            "<details><summary style='cursor:pointer;font-weight:600'>Where each column comes from</summary>"
            "<p class=muted>Jimmy finds each column in your Inventory app by its name. If one says not found or "
            "shows the wrong numbers, pick the right field and Save. Floor is PAID - ARB + Total Recon + Estimates. "
            "Total Recon is every cost on the car, and Estimates can be changed, on <a href='/dashboard/costreview'>Office &gt; "
            "Cost review</a>.</p>"
            "<form method=post action='/dashboard/auction-sheet'><input type=hidden name=action value=fields>"
            "<input type=hidden name=back value=owner>"
            f"<div class=tw><table><tr><th>Column</th><th>Now</th><th>Field</th></tr>{''.join(rows)}</table></div>"
            "<button>Save</button></form></details></div>")


def act(j: "Jimmy", snap: Snapshot, form: dict, name: str, email: str) -> str:
    a = form.get("action", "")
    if a == "sale_moves":
        return salecal.act(j, form, name)
    if a == "to":
        msg = save_recipients(j, form.get("to", ""), name)
        if not msg.startswith("Not saved"):
            ok = form.get("read_only_ok") == "1"
            j.db.put(KEY_READ_ONLY, "1" if ok else "0")
            if not ok:
                msg += " It waits until Jimmy goes live."
        return msg
    if a == "fields":
        codes = set(all_codes(j, snap)[0])
        for name in FIELDS:
            v = form.get(name, "")
            j.db.put(KEY_FIELD + name, v if v in codes else "")
        j.db.log("auction_sheet_fields", person=name, actor=name,
                 picks={n: j.db.get(KEY_FIELD + n) or "" for n in FIELDS})
        return "Saved. The auction sheet now reads the fields you picked."
    if a == "send_me":
        if not email:
            return "There's no email address for you on the Team tab."
        try:
            sale = date.fromisoformat(form.get("sale", ""))
        except ValueError:
            sale = None
        n = send(j, snap, sale, to=[email], by=name) if not (j.cfg.read_only and not read_only_ok(j)) else 0
        return f"Sent to {email}." if n else "Not sent: Jimmy is read-only and the sheet is set to wait. See the History log."
    return ""
