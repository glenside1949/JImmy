"""Purchase info from the Kintone Inventory app's "Purchase Type" section (Marc, Dec 14).

Shown on the car page and on the check-in and final inspection forms, read only:
Red / Green Light + notes, Incoming CR (score) + the CR report file, Incoming
Carfax file + Carfax notes, Last Service Date, Est Processing Time, Check In
Notes, Pre-Existing Conditions, Check In Photos, Purchase ARB Requested + notes.

* Jimmy finds each field by its name in Kintone (the form's labels, or the
  field code when the form can't be read). An owner can pick a different field
  on Owner settings > Inventory fields > Purchase info; that pick always wins.
* Files (CR report, Carfax, check-in photos) are never linked to Kintone
  directly. Jimmy downloads them with its own API token when someone taps one,
  through /car/<code>/<VIN>/kfile/<item>/<n>, so nobody needs a Kintone seat.
* Vendors never see any of it. Jimmy never writes these fields, except blank ones from a report, once an owner
  turns that on (carreports.py, which also fills blanks here from the PDFs in Google Drive).
"""
from __future__ import annotations

import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car

# key, label shown in Jimmy, file field?, phrases that name it (best first), words that rule a field out
ITEMS: list[tuple[str, str, bool, tuple[str, ...], tuple[str, ...]]] = [
    ("light", "Red / Green Light", False, ("red green light", "green light", "red light", "light"), ("note",)),
    ("light_notes", "Light notes", False, ("red green light notes", "light notes"), ()),
    ("cr_score", "Incoming CR", False, ("incoming cr", "cr score", "cr grade", "condition grade", "incoming cr grade"),
     ("report", "note", "photo", "sale", "selling", "outgoing", "resale")),
    # the CR the car is being sold with (crdrop.py, Marc Dec 18); usually typed in Jimmy instead
    ("cr_sale", "Sale CR", False, ("sale cr", "selling cr", "outgoing cr", "resale cr", "auction cr", "sale cr grade",
                                   "sale condition grade"), ("report", "note", "photo", "incoming", "date")),
    ("cr_report", "CR report", True, ("incoming cr report", "cr report", "condition report"), ()),
    # the CR the car runs on, for the CR tracker (crtrack.py, Marc Dec 21): Kintone's plain CR / CR Date / CR Notes,
    # filled in when the car is graded for the sale. Not the Incoming CR. Shown only on the tracker.
    ("run_cr", "CR (for the sale)", False, ("cr", "current cr", "latest cr"),
     ("incoming", "sale", "selling", "report", "note", "date", "photo", "arb", "drop", "status", "by", "fee")),
    ("run_cr_date", "CR date", False, ("cr date", "date of cr"), ("incoming", "note")),
    ("run_cr_notes", "CR notes", False, ("cr notes", "cr note"), ("incoming",)),
    ("carfax", "Carfax", True, ("incoming carfax", "carfax report", "carfax"), ("note",)),
    ("carfax_notes", "Carfax notes", False, ("carfax notes", "carfax note"), ()),
    ("last_service", "Last service", False, ("last service date", "last service"), ()),
    ("est_processing", "Est processing time", False, ("est processing time", "estimated processing time",
                                                     "processing time"), ()),
    ("checkin_notes", "Check-in notes", False, ("checkin notes", "checkin note"), ()),
    ("pre_existing", "Pre-existing conditions", False, ("preexisting conditions", "preexisting condition",
                                                        "preexisting"), ()),
    ("checkin_photos", "Check-in photos", True, ("checkin photos", "checkin photo", "checkin pictures"), ()),
    ("arb_requested", "Purchase ARB requested", False, ("purchase arb requested", "arb requested", "arbitration requested",
                                                       "purchase arb"), ("note", "completion", "complete", "adjustment")),
    ("arb_notes", "ARB notes", False, ("purchase arb notes", "arb notes", "arbitration notes"), ("kevin",)),
    # the rest of Kintone's Purchase ARB fields (Marc, Dec 21: "cars that we already have a purchase arb in kintone"):
    # also shown only with arbitration
    ("arb_adjust", "Requested adjustment", False, ("requested adjustment", "arb adjustment"), ()),
    ("arb_followup", "Kevin ARB notes", False, ("kevin arb notes", "arb follow up notes", "arb update notes"), ()),
    ("arb_done", "Purchase ARB completion date", False, ("purchase arb completion date", "arb completion date",
                                                         "arb completed", "arb complete date"), ()),
    # Kintone's own Vehicle Location (Marc, Dec 20: "import the locations ... might as well use the api"):
    # used as the car's location where Jimmy has none, once an owner turns it on (checkinimport.live_locations)
    # Kintone's Check In Date (Marc, Dec 20: a car checked in in Kintone must not need a check-in in Jimmy)
    ("checkin_date", "Check-in date", False, ("checkin date", "date checked in"), ()),
    ("kintone_location", "Vehicle location", False, ("vehicle location", "car location"), ("type", "note")),
    # sale arbitrations: a buyer arbitrated a car we sold (salearb.py, Marc Dec 21). Shown only there.
    ("sale_arb", "Sale arbitration", False, ("arbitration", "sale arbitration", "sale arb"),
     ("note", "status", "deduction", "location", "purchase", "requested", "adjust", "date")),
    ("sale_arb_notes", "Arbitration notes", False, ("arbitration notes", "sale arbitration notes", "sale arb notes"),
     ("purchase",)),
    ("sale_arb_status", "ARB status", False, ("arb status", "arbitration status", "sale arb status"), ("purchase",)),
    ("sale_arb_deduction", "Arbitration deduction", False, ("arbitration deduction", "arb deduction"), ("purchase",)),
    ("sale_arb_location", "ARB location notes", False, ("arb location notes", "arbitration location notes"), ("purchase",)),
    # Purchase and floor plan card (carmoney.py, Marc Dec 21): Owners and Billing only, never on the Purchase info card
    ("date_we_paid", "Date we paid", False, ("date we paid", "date paid", "paid date"), ("sold", "sale", "vendor")),
    ("floored_date", "Floored date", False, ("floored date", "date floored", "floor date", "flooring date",
                                             "floorplan date", "floor plan date"), ("due", "paid", "payoff")),
    ("purchase_kind", "Cash or floorplan", False, ("cash or floorplan", "cash or floor plan", "payment type",
                                                   "payment method", "purchase method", "funding", "purchase type"),
     ("date", "fee", "interest", "principal", "balance", "status", "note")),
    ("int_fees", "Int & Fees", False, ("int fees", "interest fees", "interest and fees", "int and fees",
                                       "floor plan fees", "floorplan fees"), ("rate", "date")),
    ("buyers_order", "Buyer's order", True, ("buyers order", "buyer s order", "buyer order", "bill of sale",
                                             "purchase invoice", "purchase receipt"), ()),
    ("title_copy", "Title", True, ("title copy", "copy of title", "title scan", "title photo", "title"),
     ("status", "clerk", "app")),
    # Titles page (titles.py, Marc Dec 21): shown only there
    ("title_status", "Title status", False, ("title status",), ("date",)),
    ("title_turned_in", "Title turned in", False, ("title turned in",), ("by",)),
    ("title_follow_up", "Title follow up", False, ("title follow up", "title followup"), ("note",)),
    ("pa_title_number", "PA title number", False, ("pa title number", "title number"), ("date",)),
    ("title_notes_bobbi", "Title notes (Bobbi)", False, ("title notes bobbi", "title notes"), ("sold", "diane")),
    ("title_notes_diane", "Sold/title notes (Diane)", False, ("sold title notes diane", "sold title notes"), ("bobbi",)),
    ("sold_on", "Sold date", False, ("sold date", "date sold"), ()),
    ("net_sold", "Net sold for", False, ("net sold for",), ("date",)),
    ("sold_price", "Sold price", False, ("sold price", "sold amount"), ("net", "date")),  # carstatus.py fills it in
    ("etf_check", "ETF or check", False, ("etf or check",), ("date",)),
    ("floor_payoff", "Floorplan payoff", False, ("floorplan payoff", "floor plan payoff"), ("date",)),
    ("unapplied", "Unapplied funds", False, ("unapplied funds",), ("date",)),
]
MONEY_KEYS = ("date_we_paid", "floored_date", "purchase_kind", "int_fees", "buyers_order", "title_copy")
TITLE_KEYS = ("title_status", "title_turned_in", "title_follow_up", "pa_title_number", "title_notes_bobbi",
              "title_notes_diane", "sold_on", "net_sold", "etf_check", "floor_payoff", "unapplied", "date_we_paid",
              "floored_date", "purchase_kind")  # what the Titles page reads for a car that has sold
KEYS = [k for k, *_ in ITEMS]
LABEL = {k: lbl for k, lbl, *_ in ITEMS}
IS_FILE = {k: f for k, _, f, *_ in ITEMS}
LAYOUT = {"SUBTABLE", "REFERENCE_TABLE", "GROUP", "LABEL", "SPACER", "HR", "__ID__", "__REVISION__", "CATEGORY",
          "STATUS_ASSIGNEE"}


def norm(s: str) -> str:
    """'Pre-Existing Conditions' -> 'preexisting conditions'; 'Check In Notes' -> 'checkin notes'."""
    s = re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("_", " ")).strip()
    s = re.sub(r"\bpre (existing)\b", r"pre\1", s)
    s = re.sub(r"\bcheck (in)\b", r"check\1", s)
    s = re.sub(r"\bestimated\b", "est", s) if "processing" in s else s
    return s


def find_codes(fields: dict[str, str], labels: dict[str, str], picks: dict[str, str] | None = None) -> dict[str, str]:
    """Item -> Kintone field code. fields: code -> field type (from the form or one record).
    The owner's pick wins; otherwise the field whose name matches best. One field is used once."""
    picks = picks or {}
    out: dict[str, str] = {}
    taken = {c for c in picks.values() if c}
    for key, _lbl, is_file, phrases, avoid in ITEMS:
        if picks.get(key):
            out[key] = picks[key]
            continue
        best: tuple[int, int, str] | None = None
        for code, typ in fields.items():
            if code in taken or code.startswith("$") or typ in LAYOUT:
                continue
            if (typ == "FILE") != is_file:
                continue
            for name in {norm(labels.get(code) or ""), norm(code)} - {""}:
                if any(a in name.split() or a in name for a in avoid):
                    continue
                for i, ph in enumerate(phrases):
                    score = i if name == ph else 100 + i if re.search(rf"\b{re.escape(ph)}\b", name) else None
                    if score is not None:
                        cand = (score, len(name), code)
                        if best is None or cand < best:
                            best = cand
                        break
        if best:
            out[key] = best[2]
            taken.add(best[2])
    return out


def _value(f: dict) -> Any:
    v = f.get("value")
    if f.get("type") == "FILE":
        return [{"name": str(x.get("name", "file")), "size": int(x.get("size") or 0),
                 "type": str(x.get("contentType", "")), "key": str(x.get("fileKey", ""))}
                for x in (v or []) if isinstance(x, dict) and x.get("fileKey")]
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            return ", ".join(str(x.get("name") or x.get("code") or "") for x in v)
        return ", ".join(str(x) for x in v)
    return "" if v in (None,) else str(v)[:4000]


def extract(rec: dict, codes: dict[str, str]) -> dict[str, Any]:
    """The purchase items on one Kintone record. Blank items are left out."""
    out: dict[str, Any] = {}
    for key, code in codes.items():
        f = rec.get(code)
        if not isinstance(f, dict):
            continue
        v = _value(f)
        if v not in ("", [], None):
            out[key] = v
    return out


# ---- showing it ------------------------------------------------------------------------------
CSS = """.pi h3{margin:12px 0 4px;font-size:14px;color:#555;text-transform:uppercase;letter-spacing:.03em}
.pi h3:first-child{margin-top:0}.pi .kv{font-size:14px}.pi .lt{display:inline-block;border-radius:12px;padding:3px 12px;
font-weight:700;font-size:14px}.pi .lt.g{background:#e8f5e9;color:#2e7d32}.pi .lt.r{background:#fdecea;color:#c62828}
.pi .lt.y{background:#fff4e5;color:#a15c00}.pi .lt.n{background:#eef1f4;color:#333}.pi .cr{font-size:22px;font-weight:700}
.pi ul.pre{margin:4px 0 0;padding-left:18px;font-size:14px}.pi ul.pre li{margin:2px 0}.pi ul.pre b{font-weight:600}
.pi .file{display:inline-block;margin:2px 0;padding:6px 10px;border:1px solid #ccd;border-radius:8px;background:#fff;
font-size:14px;text-decoration:none;word-break:break-all}.pi .pics{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}
.pi .pics img{height:84px;border-radius:6px}.pi table.oldsteps{border-collapse:collapse;font-size:13px}
.pi table.oldsteps td,.pi table.oldsteps th{padding:3px 6px;border-bottom:1px solid #e3e6ea;text-align:left;vertical-align:top}.pi .muted{color:#777;font-size:13px}.pi .pnote{white-space:pre-wrap}"""


def visible(viewer: Any) -> bool:
    """Vendors never see purchase info; the team, managers, owners and Kintone link holders do."""
    return not (viewer is not None and getattr(viewer, "kind", "") == "vendor")


def _size(n: int) -> str:
    if not n:
        return ""
    return f" ({n / 1048576:.1f} MB)" if n >= 1048576 else f" ({max(1, round(n / 1024))} KB)"


def _date(v: str) -> str:
    try:
        d = date.fromisoformat(v[:10])
    except ValueError:
        return v
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def light_badge(v: str) -> str:
    low = v.lower()
    cls = "g" if "green" in low else "r" if "red" in low else "y" if "yellow" in low else "n"
    return f"<span class='lt {cls}'>{escape(v)}</span>"


def pre_list(v: str) -> str:
    """Pre-Existing Conditions: one condition per line, 'Part<tab>Problem' -> **Part** Problem."""
    items = []
    for line in v.splitlines():
        line = line.strip()
        if not line:
            continue
        bits = re.split(r"\t+|\s{2,}", line, maxsplit=1)
        if len(bits) == 2 and bits[1].strip():
            items.append(f"<li><b>{escape(bits[0].strip())}</b> · {escape(bits[1].strip())}</li>")
        else:
            items.append(f"<li>{escape(line)}</li>")
    return f"<ul class=pre>{''.join(items)}</ul>" if items else ""


def files_html(car: "Car", key: str, base: str) -> str:
    fs = (car.purchase or {}).get(key) or []
    if not fs:
        return ""
    if key == "checkin_photos":
        imgs = []
        for i, f in enumerate(fs):
            url = f"{base}/kfile/{key}/{i}"
            if f.get("type", "").startswith("image/") or re.search(r"\.(jpe?g|png|gif|webp|heic)$", f["name"], re.I):
                imgs.append(f"<a href='{url}' target=_blank><img src='{url}' alt='{escape(f['name'])}' loading=lazy></a>")
            else:
                imgs.append(f"<a class=file href='{url}' target=_blank>{escape(f['name'])}</a>")
        return f"<div class=pics>{''.join(imgs)}</div>"
    return "<br>".join(f"<a class=file href='{base}/kfile/{key}/{i}' target=_blank>📄 {escape(f['name'])}</a>"
                       f"<span class=muted>{_size(f.get('size', 0))}</span>" for i, f in enumerate(fs))


def _kv(rows: list[tuple[str, str]]) -> str:
    rows = [(k, v) for k, v in rows if v]
    return f"<div class=kv>{''.join(f'<b>{escape(k)}</b><span>{v}</span>' for k, v in rows)}</div>" if rows else ""


def _t(car: "Car", key: str) -> str:
    v = (car.purchase or {}).get(key)
    return escape(v) if isinstance(v, str) else ""


def section(car: "Car", base: str, compact: bool = False) -> str:
    """The grouped purchase info. compact = inside an inspection form (photos and files still tappable)."""
    from . import carreports
    p = car.purchase or {}
    out = [w] if (w := carreports.box(car)) else []
    light = p.get("light", "")
    head = _kv([("Light", light_badge(light) + ("" if "light" not in (p.get("from_reports") or []) else
                          " <span class=muted>(read from the report)</span>") if light else ""), ("Light notes", _t(car, "light_notes"))])
    if head:
        out.append(f"<h3>Red / Green Light</h3>{head}")
    old, rep = set(p.get("from_old") or []), set(p.get("from_reports") or [])

    def o(key: str) -> str:  # filled from the imported old Kintone record (checkinimport.USE_KEYS)
        # or read from the PDF in Google Drive (carreports.py)
        return (" <span class=muted>(old Kintone)</span>" if key in old else
                " <span class=muted>(read from the report)</span>" if key in rep else "")
    cr = _kv([("Incoming CR", f"<span class=cr>{_t(car, 'cr_score')}</span>{o('cr_score')}" if p.get("cr_score") else ""),
              ("CR date", escape(_date(p["cr_date"])) + o("cr_date") if p.get("cr_date") else ""),
              ("CR report", files_html(car, "cr_report", base))])
    if cr:
        out.append(f"<h3>Condition report</h3>{cr}")
    fax = _kv([("Carfax", files_html(car, "carfax", base)),
               ("Carfax notes", _t(car, "carfax_notes") + o("carfax_notes") if p.get("carfax_notes") else ""),
               ("Last service", escape(_date(p["last_service"])) + o("last_service") if p.get("last_service") else ""),
               ("Factory warranty remaining", _t(car, "warranty"))])
    if fax:
        out.append(f"<h3>Carfax and service</h3>{fax}")
    chk = _kv([("Check-in date", escape(_date(p["checkin_date"])) if p.get("checkin_date") else ""),
               ("Est processing time", _t(car, "est_processing")),
               ("Check-in notes", f"<span class=pnote>{_t(car, 'checkin_notes')}</span>" if p.get("checkin_notes") else ""),
               ("Inventory review notes",
                f"<span class=pnote>{_t(car, 'review_notes')}</span>" if p.get("review_notes") else ""),
               ("Location in Kintone", _t(car, "kintone_location"))])
    pre = pre_list(p.get("pre_existing", "")) if isinstance(p.get("pre_existing"), str) else ""
    pics = files_html(car, "checkin_photos", base)
    if chk or pre or pics:
        out.append("<h3>Check-in</h3>" + chk
                   + (f"<div style='margin-top:6px'><b style='font-size:14px;color:#555'>Pre-existing conditions "
                      f"({pre.count('<li>')})</b>{o('pre_existing')}{pre}</div>" if pre else "")
                   + (f"<div style='margin-top:6px'><b style='font-size:14px;color:#555'>Check-in photos</b>{pics}</div>"
                      if pics else ""))
    # Purchase ARB Requested / Notes / Requested Adjustment show only with arbitration (Marc, Dec 17):
    # the car's Arbitration card and Office > Purchase ARB (arbitration.kintone_kv).
    if not out:
        return "" if compact else "<p class=muted>Nothing in the Purchase Type fields in Kintone for this car yet.</p>"
    return "".join(out)


def car_card(car: "Car", base: str, viewer: Any) -> str:
    """Purchase info card on the car page (open), right under the car's status."""
    if not visible(viewer):
        return ""
    from . import checkinimport
    return (f"<h2 id=purchase>Purchase info</h2><div class='card pi'>{section(car, base)}"
            f"{checkinimport.history_html(car)}</div>")


def form_box(car: "Car", base: str) -> str:
    """Purchase info at the top of a check-in or final inspection form, so the inspector sees
    the CR, Carfax and pre-existing conditions while inspecting."""
    body = section(car, base, compact=True)
    if not body:
        return ("<div class='pi note' style='margin:6px 0'>No purchase info (CR, Carfax, pre-existing conditions) "
                "in Kintone for this car.</div>")
    n = (car.purchase or {}).get("pre_existing", "")
    n = len([x for x in n.splitlines() if x.strip()]) if isinstance(n, str) else 0
    return (f"<details class=pi open style='background:#f6f8fa;border-radius:8px;padding:8px;margin:6px 0 10px'>"
            f"<summary style='cursor:pointer;font-weight:600'>Purchase and check-in info: light, CR, Carfax"
            f"{f', {n} pre-existing conditions' if n else ''}</summary><div style='margin-top:8px'>{body}</div></details>")


# ---- files through Jimmy -------------------------------------------------------------------
def file_for(j: "Jimmy", car: "Car", key: str, idx: int) -> tuple[bytes, str, str] | None:
    """(bytes, content type, file name) of one purchase file, downloaded from Kintone with
    Jimmy's API token. None when there is no such file or Kintone can't be read."""
    if key not in IS_FILE or not IS_FILE[key]:
        return None
    fs = (car.purchase or {}).get(key) or []
    if not (0 <= idx < len(fs)):
        return None
    f = fs[idx]
    if str(f["key"]).startswith("report:"):  # from the Google Drive folders, kept in Jimmy (carreports.py)
        from . import carreports
        kept = carreports.file_bytes(j, f["key"])
        if kept is None:
            return None
        j.db.log("purchase_file_opened", car_id=car.id, item=key, name=f["name"])
        return kept[0], kept[1], f["name"]
    raw = getattr(j, "kintone_raw", None)
    if raw is None or not hasattr(raw, "download"):
        return None
    got = raw.download(f["key"])
    if got is None:
        return None
    data, ctype = got
    j.db.log("purchase_file_opened", car_id=car.id, item=key, name=f["name"])
    return data, (f.get("type") or ctype or "application/octet-stream"), f["name"]


def response(got: tuple[bytes, str, str] | None) -> Any:
    from fastapi import HTTPException
    from fastapi.responses import Response
    if got is None:
        raise HTTPException(404, "That file isn't in Kintone any more, or Kintone can't be read just now.")
    data, ctype, name = got
    safe = re.sub(r'[^A-Za-z0-9._ -]+', "_", name)[:120] or "file"
    return Response(data, media_type=ctype, headers={"Content-Disposition": f'inline; filename="{safe}"',
                                                     "Cache-Control": "private, max-age=300"})
