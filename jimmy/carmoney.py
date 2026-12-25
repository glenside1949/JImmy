"""Purchase and floor plan money on each car, plus the buyer's order and a copy of the title (Marc, Dec 21:
"I need a way to show the purchase price, purchase type (Cash or Floorplan), Date we paid, date floored,
Principal, Int & Fees. I would also like a space for the buyers order (invoice) and a copy of the title").

Car page card "Purchase and floor plan" (id=money), right under Purchase info.

Each number or date comes from the best place Jimmy has, and the card says where:
1. typed in Jimmy (by whom, when): always wins, so a wrong or missing Kintone value can be fixed here;
2. the newest NextGear Exportable Inventory report (statements.py): principal, interest + fees, flooring date;
3. Kintone: Purchase Price, Date We Paid and Floored Date (Grok's fields, found by name like the Purchase info
   fields; an owner can re-pick them on Owner settings > Inventory fields > Purchase info), and the Principal
   field picked for the auction sheet.
Cash or Floorplan: typed in Jimmy, else a Kintone field that says Cash or Floorplan, else worked out (on a
NextGear report or has a floored date = Floorplan; paid and never floored = Cash). A worked-out answer says so.

Buyer's order (invoice) and title: photos or PDFs uploaded on the card (more than one is fine, such as the
title's front and back). A Kintone file field with that name shows there too. Removing one needs a reason and
keeps it in the history. Kept in Jimmy's own database and photo store, so it works in read-only mode, and
Jimmy never writes any of it to Kintone.

Who: see can_see. Nobody else sees the card, its files, or the values in the car's history (which only says
what was changed, never the amounts).
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import Column, DateTime, Integer, String, Table, Text, insert, select, update

from .db import _row, metadata

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car

CASH, FLOOR = "Cash", "Floorplan"
# key, label, kind (money / date / type)
FIELDS: list[tuple[str, str, str]] = [
    ("purchase_price", "Purchase price", "money"),
    ("purchase_type", "Purchase type", "type"),
    ("date_paid", "Date we paid", "date"),
    ("date_floored", "Date floored", "date"),
    ("principal", "Principal", "money"),
    ("int_fees", "Int & Fees", "money"),
]
LABEL = {k: lbl for k, lbl, _ in FIELDS}
KIND = {k: t for k, _, t in FIELDS}
FLOOR_ONLY = ("date_floored", "principal", "int_fees")
DOCS = [("buyers_order", "Buyer's order (invoice)"), ("title", "Title")]
DOC_LABEL = dict(DOCS)
KINTONE_FILE = {"buyers_order": "buyers_order", "title": "title_copy"}  # purchase.ITEMS keys
MAX_BYTES = 25 * 1024 * 1024

car_money = Table(
    "car_money", metadata,
    Column("id", Integer, primary_key=True),
    Column("car_id", String(64), index=True),
    Column("field", String(32)),
    Column("value", String(40)),  # "" = cleared (back to Kintone / NextGear)
    Column("by", String(120)),
    Column("ts", DateTime(timezone=True)),
)

car_docs = Table(
    "car_docs", metadata,
    Column("id", Integer, primary_key=True),
    Column("car_id", String(64), index=True),
    Column("kind", String(32)),
    Column("storage_key", String(400)),
    Column("content_type", String(64)),
    Column("filename", String(200)),
    Column("by", String(120)),
    Column("ts", DateTime(timezone=True)),
    Column("status", String(12), default="active"),  # active / removed
    Column("removed_by", String(120)),
    Column("why", Text),
)


# ---- who -------------------------------------------------------------------------------------------
def can_see(j: "Jimmy", p: Any) -> bool:
    """Owners, Admins and Billing see and fill in the card (the people who pay for cars and handle titles).
    Managers, other staff, Kintone link holders and vendors never see it."""
    if p is None or getattr(p, "kind", "") != "team" or getattr(p, "contact_status", "") == "Inactive":
        return False
    from . import roles
    return any(roles.has(j, p, r) for r in ("Owner", "Admin", "Billing"))


can_edit = can_see


# ---- reading -----------------------------------------------------------------------------------------
def typed(j: "Jimmy", car_id: str) -> dict[str, dict]:
    """field -> newest row typed in Jimmy (value "" = cleared)."""
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(select(car_money).where(car_money.c.car_id == car_id)
                                           .order_by(car_money.c.id))]
    out: dict[str, dict] = {}
    for r in rows:
        out[r["field"]] = r
    return {k: v for k, v in out.items() if v["value"]}


def docs(j: "Jimmy", car_id: str, kind: str | None = None, all_: bool = False) -> list[dict]:
    q = select(car_docs).where(car_docs.c.car_id == car_id).order_by(car_docs.c.id.desc())
    if kind:
        q = q.where(car_docs.c.kind == kind)
    if not all_:
        q = q.where(car_docs.c.status == "active")
    with j.db.engine.begin() as c:
        return [_row(r) for r in c.execute(q)]


def doc(j: "Jimmy", doc_id: int) -> dict | None:
    with j.db.engine.begin() as c:
        r = c.execute(select(car_docs).where(car_docs.c.id == doc_id)).first()
    return _row(r) if r else None


def _num(v: Any) -> float | None:
    s = re.sub(r"[$,\s]", "", str(v if v is not None else ""))
    if not s:
        return None
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _day(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", s)
        if m:
            y = int(m.group(3))
            try:
                return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2)))
            except ValueError:
                return None
    return None


def kind_of(v: Any) -> str:
    """'Floor Plan', 'NextGear', 'floored' -> Floorplan; 'Cash', 'Paid cash' -> Cash; anything else -> ''."""
    s = re.sub(r"[^a-z]", "", str(v or "").lower())
    if not s:
        return ""
    if "floor" in s or "nextgear" in s or s in ("fp", "ng"):
        return FLOOR
    if "cash" in s or s in ("check", "wire", "ach"):
        return CASH
    return ""


def _ng(j: "Jimmy", car: "Car") -> dict | None:
    from . import statements
    us = statements.current_units(j, car_id=car.id)
    return us[0] if us else None


def _kintone_principal(j: "Jimmy", car: "Car") -> float | None:
    try:
        from . import auctionsheet
        code = auctionsheet.field_codes(j, j.k.snapshot()).get("principal", "")
    except Exception:  # noqa: BLE001 - Kintone can't be read just now: no Kintone principal
        return None
    return _num((car.details or {}).get(code)) if code else None


def all_values(j: "Jimmy", cars: list["Car"]) -> dict[str, dict[str, tuple[Any, str]]]:
    """car id -> values(), for a whole list with one read of each table (inventory.py)."""
    from . import auctionsheet, statements
    with j.db.engine.begin() as c:
        rows = [_row(r) for r in c.execute(select(car_money).order_by(car_money.c.id))]
    t: dict[str, dict[str, dict]] = {}
    for r in rows:
        t.setdefault(r["car_id"], {})[r["field"]] = r
    ng: dict[str, dict] = {}
    for x in statements.current_units(j):
        ng.setdefault(str(x["car_id"]), x)
    try:
        code = auctionsheet.field_codes(j, j.k.snapshot()).get("principal", "")
    except Exception:  # noqa: BLE001 - as in _kintone_principal
        code = ""
    return {c.id: values(j, c, ({k: v for k, v in t.get(c.id, {}).items() if v["value"]}, ng.get(c.id),
                                _num((c.details or {}).get(code)) if code else None)) for c in cars}


def values(j: "Jimmy", car: "Car", known: tuple | None = None) -> dict[str, tuple[Any, str]]:
    """field -> (value, where it came from). value is None when nobody has it. Money is a float, dates a date,
    the purchase type Cash / Floorplan. known = (typed, NextGear unit, Kintone principal) already read by all_values."""
    p = car.purchase or {}
    t, ng, kp = known if known else (typed(j, car.id), _ng(j, car), _kintone_principal(j, car))
    out: dict[str, tuple[Any, str]] = {}

    def jimmy(k: str) -> tuple[Any, str] | None:
        r = t.get(k)
        if not r:
            return None
        v = r["value"]
        v = _num(v) if KIND[k] == "money" else _day(v) if KIND[k] == "date" else v
        when = r["ts"]
        return v, f"typed in Jimmy by {r['by']}" + (f" on {when.month}/{when.day}" if when else "")

    ng_from = f"NextGear report {ng['report_run']}" if ng else ""
    out["purchase_price"] = jimmy("purchase_price") or (
        (car.purchase_price, "Kintone") if car.purchase_price is not None else (None, ""))
    out["date_paid"] = jimmy("date_paid") or (
        (_day(p.get("date_we_paid")), "Kintone") if _day(p.get("date_we_paid")) else (None, ""))
    kfloor = _day(p.get("floored_date"))
    ngfloor = _day(ng.get("flooring_date")) if ng else None
    out["date_floored"] = jimmy("date_floored") or ((kfloor, "Kintone") if kfloor else
                                                    (ngfloor, ng_from) if ngfloor else (None, ""))
    out["principal"] = jimmy("principal") or (
        (ng["principal"], ng_from) if ng and ng.get("principal") is not None else
        (kp, "Kintone") if kp is not None else (None, ""))
    ngif = None
    if ng and (ng.get("interest") is not None or ng.get("fee") is not None):
        ngif = round((ng.get("interest") or 0) + (ng.get("fee") or 0), 2)
    kif = _num(p.get("int_fees"))
    out["int_fees"] = jimmy("int_fees") or ((ngif, ng_from + " (interest + fees)") if ngif is not None else
                                            (kif, "Kintone") if kif is not None else (None, ""))
    typ = jimmy("purchase_type")
    if not typ and kind_of(p.get("purchase_kind")):
        typ = (kind_of(p.get("purchase_kind")), "Kintone")
    if not typ:
        if ng:
            typ = (FLOOR, f"worked out: on the {ng_from}")
        elif out["date_floored"][0]:
            typ = (FLOOR, "worked out: has a floored date")
        elif out["date_paid"][0]:
            typ = (CASH, "worked out: paid, never floored")
        else:
            typ = (None, "")
    out["purchase_type"] = typ
    return out


# ---- saving --------------------------------------------------------------------------------------------
def _clean(k: str, raw: str) -> tuple[str | None, str]:
    """(stored value, error). '' clears."""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    kind = KIND[k]
    if kind == "money":
        v = _num(raw)
        if v is None or v < 0:
            return None, f"{LABEL[k]} must be a dollar amount, like 12,500 or 12500.00."
        return f"{v:.2f}", ""
    if kind == "date":
        d = _day(raw)
        if d is None:
            return None, f"{LABEL[k]} must be a date, like 12/18/2026."
        return d.isoformat(), ""
    v = kind_of(raw)
    if not v:
        return None, "Purchase type must be Cash or Floorplan."
    return v, ""


def save(j: "Jimmy", car: "Car", by: str, form: dict[str, str]) -> str:
    """Save what was typed on the card. Only changed boxes are saved; a cleared box goes back to Kintone /
    NextGear. Logged on the car (names of what changed, never the amounts)."""
    t = {k: r["value"] for k, r in typed(j, car.id).items()}
    changes: dict[str, str] = {}
    errs: list[str] = []
    for k in LABEL:
        if k not in form:
            continue
        v, err = _clean(k, form.get(k, ""))
        if err:
            errs.append(err)
            continue
        if v != t.get(k, ""):
            changes[k] = v or ""
    if errs:
        return "Not saved: " + " ".join(errs)
    if not changes:
        return "Nothing changed."
    now = j.now()
    with j.db.engine.begin() as c:
        for k, v in changes.items():
            c.execute(insert(car_money).values(car_id=car.id, field=k, value=v, by=by, ts=now))
    j.db.log("purchase_money_saved", car_id=car.id, actor=by, fields=list(changes))
    return "Saved " + ", ".join(LABEL[k] + (" (cleared)" if not v else "") for k, v in changes.items()) + "."


def store(j: "Jimmy", blob: bytes, ctype: str) -> str:
    sha = hashlib.sha256(blob).hexdigest()
    ext = {"image/png": "png", "image/heic": "heic", "image/gif": "gif", "application/pdf": "pdf",
           "image/webp": "webp"}.get(ctype, "jpg")
    key = f"cardocs/{j.now():%Y-%m}/{sha[:24]}.{ext}"
    j.photo_store.put(key, blob, ctype)
    return key


def add_doc(j: "Jimmy", car: "Car", by: str, kind: str, blob: bytes, ctype: str, filename: str = "") -> str:
    if kind not in DOC_LABEL:
        return "Pick Buyer's order or Title."
    if not blob:
        return "Pick a photo or PDF first."
    if len(blob) > MAX_BYTES:
        return "That file is over 25 MB."
    if not (ctype.startswith("image/") or ctype == "application/pdf"):
        return "Only photos and PDFs."
    key = store(j, blob, ctype)
    if any(d["storage_key"] == key for d in docs(j, car.id, kind)):
        return f"That file is already on this car's {DOC_LABEL[kind].lower()}."
    with j.db.engine.begin() as c:
        c.execute(insert(car_docs).values(car_id=car.id, kind=kind, storage_key=key, content_type=ctype,
                                          filename=(filename or "")[:200], by=by, ts=j.now(), status="active"))
    j.db.log("purchase_doc_added", car_id=car.id, actor=by, doc=kind)
    return f"Added the {DOC_LABEL[kind].lower()}."


def remove_doc(j: "Jimmy", car: "Car", by: str, doc_id: int, why: str) -> str:
    d = doc(j, doc_id)
    if d is None or d["car_id"] != car.id or d["status"] != "active":
        return "That file isn't on this car."
    why = (why or "").strip()
    if not why:
        return "Say why you're removing it (wrong car, a better copy, ...)."
    with j.db.engine.begin() as c:
        c.execute(update(car_docs).where(car_docs.c.id == doc_id).values(status="removed", removed_by=by, why=why[:500]))
    j.db.log("purchase_doc_removed", car_id=car.id, actor=by, doc=d["kind"], why=why[:200])
    return f"Removed that {DOC_LABEL.get(d['kind'], 'file').lower()}. It's kept in the history."


def act(j: "Jimmy", car: "Car", p: Any, form: dict[str, str], file: tuple[bytes, str, str] | None = None) -> str:
    if not can_edit(j, p):
        return "Only Owners and Billing can change purchase and floor plan details."
    a = form.get("action", "")
    if a == "save":
        return save(j, car, p.name, form)
    if a == "upload":
        if file is None:
            return "Pick a photo or PDF first."
        return add_doc(j, car, p.name, form.get("kind", ""), *file)
    if a == "remove":
        try:
            did = int(form.get("doc", ""))
        except ValueError:
            return "That file isn't on this car."
        return remove_doc(j, car, p.name, did, form.get("why", ""))
    return "Unknown action."


# ---- showing it ------------------------------------------------------------------------------------------
CSS = """.mny .kv{font-size:15px}.mny .src{color:#777;font-size:12px;margin-left:6px}.mny .big{font-weight:700}
.mny .tp{display:inline-block;border-radius:12px;padding:2px 10px;font-weight:700;font-size:13px}
.mny .tp.f{background:#e8eefc;color:#1a3d8f}.mny .tp.c{background:#e8f5e9;color:#2e7d32}
.mny h3{margin:14px 0 4px;font-size:14px;color:#555;text-transform:uppercase;letter-spacing:.03em}
.mny .docs{display:grid;grid-template-columns:1fr 1fr;gap:10px}@media(max-width:560px){.mny .docs{grid-template-columns:1fr}}
.mny .doc{border:1px solid #e3e6ea;border-radius:8px;padding:8px;background:#fafbfc}
.mny .doc b{display:block;margin-bottom:4px}.mny .doc img{max-height:120px;max-width:100%;border-radius:6px;display:block}
.mny .doc .f{display:inline-block;margin:2px 0;padding:5px 9px;border:1px solid #ccd;border-radius:8px;background:#fff;
font-size:14px;text-decoration:none;word-break:break-all}.mny .doc .it{margin:4px 0 8px}.mny .muted{color:#777;font-size:13px}
.mny form.ed{display:grid;grid-template-columns:1fr 1fr;gap:6px 10px;margin-top:8px}
.mny form.ed label{font-size:13px;color:#555}.mny form.ed input,.mny form.ed select{width:100%;box-sizing:border-box}
.mny .rm summary{font-size:12px;color:#a00;cursor:pointer}.mny .rm input[type=text]{width:100%}"""


def _money(v: float | None) -> str:
    return f"${v:,.2f}" if v is not None else ""


def _show(k: str, v: Any) -> str:
    if v is None:
        return ""
    if KIND[k] == "money":
        return f"<span class=big>{_money(v)}</span>"
    if KIND[k] == "date":
        return f"{v.strftime('%a')} {v.month}/{v.day}/{v.year}"
    return f"<span class='tp {'f' if v == FLOOR else 'c'}'>{escape(v)}</span>"


def _box_value(k: str, v: Any) -> str:
    if v is None:
        return ""
    if KIND[k] == "money":
        return f"{v:.2f}"
    if KIND[k] == "date":
        return v.isoformat()
    return str(v)


def _doc_html(j: "Jimmy", car: "Car", kind: str, base: str, suffix: str, hidden: str, edit: bool) -> str:
    items = []
    for d in docs(j, car.id, kind):
        url = f"{base}/money/doc/{d['id']}{suffix}"
        when = d["ts"]
        meta = f"<span class=muted>{escape(d['by'] or '')}{f', {when.month}/{when.day}' if when else ''}</span>"
        if (d["content_type"] or "").startswith("image/"):
            link = f"<a href='{url}' target=_blank><img src='{url}' alt='{escape(DOC_LABEL[kind])}' loading=lazy></a>"
        else:
            link = f"<a class=f href='{url}' target=_blank>📄 {escape(d['filename'] or 'PDF')}</a>"
        rm = (f"<details class=rm><summary>Remove</summary><form method=post action='{base}/money'>{hidden}"
              f"<input type=hidden name=action value=remove><input type=hidden name=doc value={d['id']}>"
              "<input type=text name=why placeholder='Why? (wrong car, better copy...)' required> "
              "<button>Remove</button></form></details>") if edit else ""
        items.append(f"<div class=it>{link}{meta}{rm}</div>")
    kf = (car.purchase or {}).get(KINTONE_FILE[kind]) or []
    for i, f in enumerate(kf):
        items.append(f"<div class=it><a class=f href='{base}/kfile/{KINTONE_FILE[kind]}/{i}{suffix}' target=_blank>"
                     f"📄 {escape(f.get('name', 'file'))}</a> <span class=muted>Kintone</span></div>")
    if not items:
        items.append("<p class=muted style='margin:0'>None yet.</p>")
    up = (f"<form method=post enctype=multipart/form-data action='{base}/money'>{hidden}"
          f"<input type=hidden name=action value=upload><input type=hidden name=kind value={kind}>"
          "<input type=file name=file accept='image/*,application/pdf' required> <button>Upload</button></form>"
          ) if edit else ""
    return f"<div class=doc><b>{escape(DOC_LABEL[kind])}</b>{''.join(items)}{up}</div>"


def car_section(j: "Jimmy", car: "Car", base: str, viewer: Any, me: str, flash: str = "") -> str:
    """The car page card. Empty for anyone who can't see it."""
    if not can_see(j, viewer):
        return ""
    from . import automail
    edit = can_edit(j, viewer)
    vals = values(j, car)
    cash = vals["purchase_type"][0] == CASH
    rows = []
    for k, lbl, _ in FIELDS:
        v, src = vals[k]
        if cash and k in FLOOR_ONLY and v is None:
            shown = "<span class=muted>cash car</span>"
        elif v is None:
            shown = "<span class=muted>not known yet</span>"
        else:
            shown = _show(k, v) + (f"<span class=src>{escape(src)}</span>" if src else "")
        rows.append(f"<b>{escape(lbl)}</b><span>{shown}</span>")
    suffix = f"?me={escape(me)}" if me else ""
    hidden = f"<input type=hidden name=me value='{escape(me)}'>"
    fl = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    form = ""
    if edit:
        t = typed(j, car.id)
        boxes = []
        for k, lbl, kind in FIELDS:
            cur = t[k]["value"] if k in t else ""
            ph = _box_value(k, vals[k][0]) if k not in t else ""
            if kind == "type":
                opts = "".join(f"<option{' selected' if cur == o else ''} value='{o}'>"
                               f"{o or ('Use ' + (vals[k][0] or 'Kintone / NextGear')) }</option>"
                               for o in ("", CASH, FLOOR))
                box = f"<select name={k}>{opts}</select>"
            elif kind == "date":
                box = f"<input type=date name={k} value='{escape(cur)}'>"
            else:
                box = (f"<input type=text inputmode=decimal name={k} value='{escape(cur)}' "
                       f"placeholder='{escape(ph)}'>")
            boxes.append(f"<div><label>{escape(lbl)}</label>{box}</div>")
        form = (f"<details style='margin-top:8px'><summary><b>Fix or fill in</b> (blank = use Kintone / NextGear)"
                f"</summary><form class=ed method=post action='{base}/money'>{hidden}"
                f"<input type=hidden name=action value=save>{''.join(boxes)}"
                "<div style='grid-column:span 2'><button>Save</button></div></form></details>")
    docs_html = "".join(_doc_html(j, car, k, base, suffix, hidden, edit) for k, _ in DOCS)
    return (f"<h2 id=money>Purchase and floor plan</h2><div class='card mny'><style>{CSS}</style>{fl}"
            "<p class=muted style='margin:0 0 6px'>Owners and Billing only. <a href='/training/carmoney' target=_blank "
            "rel=noopener style='color:#c62828;font-weight:600'>&#9654; Watch how this card works</a> (1½ min video)</p>"
            f"<div class=kv>{''.join(rows)}</div>{automail.car_rows(j, car.vin or "")}{form}<h3>Paperwork</h3><div class=docs>{docs_html}</div></div>")


# ---- routes ------------------------------------------------------------------------------------------------
async def _form_file(req: Request) -> tuple[dict[str, str], tuple[bytes, str, str] | None]:
    from . import imagefix
    data = await req.form()
    fields: dict[str, str] = {}
    got: tuple[bytes, str, str] | None = None
    for k, v in data.multi_items():
        if hasattr(v, "read"):
            if k == "file" and got is None:
                fx = await imagefix.read_upload(v, "file")  # HEIC -> JPEG, paper kept readable
                if fx:
                    got = (fx[0], fx[1], getattr(v, "filename", "") or "")
        else:
            fields[k] = str(v)
    return fields, got


def file_response(j: "Jimmy", car: "Car", doc_id: int) -> Any:
    from fastapi import HTTPException
    from fastapi.responses import Response
    d = doc(j, doc_id)
    if d is None or d["car_id"] != car.id:
        raise HTTPException(404)
    j.db.log("purchase_doc_opened", car_id=car.id, doc=d["kind"], doc_id=doc_id)
    safe = re.sub(r'[^A-Za-z0-9._ -]+', "_", d["filename"] or d["kind"])[:120] or "file"
    return Response(j.photo_store.get(d["storage_key"]), media_type=d["content_type"] or "image/jpeg",
                    headers={"Content-Disposition": f'inline; filename="{safe}"', "Cache-Control": "private, max-age=300"})


def register_staff(app: Any, j: "Jimmy", car_of: Any, viewer_of: Any, any_car: Any) -> None:
    """/car/<code>/<VIN>/money from a person's own list (me=<their code>)."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import RedirectResponse, Response

    @app.post("/car/{c}/{vin}/money")
    async def car_money_post(c: str, vin: str, req: Request) -> Response:
        snap, car = car_of(c, vin)
        form, file = await _form_file(req)
        me = form.get("me", "")
        p = viewer_of(snap, me)
        if p is None or not can_edit(j, p):
            raise HTTPException(403)
        msg = act(j, car, p, form, file)
        return RedirectResponse(f"/car/{c}/{vin}?me={quote(me)}&msg={quote(('Purchase: ' + msg)[:600])}#money",
                                status_code=303)

    @app.get("/car/{c}/{vin}/money/doc/{doc_id}")
    def car_money_doc(c: str, vin: str, doc_id: int, me: str = "") -> Response:
        snap, car = any_car(c, vin, me)
        if not can_see(j, viewer_of(snap, me)):
            raise HTTPException(404)
        return file_response(j, car, doc_id)


def register(app: Any, j: "Jimmy", need: Any, car_of: Any, edited: Any, any_car: Any) -> None:
    """The same from the dashboard (signed in)."""
    from urllib.parse import quote

    from fastapi import HTTPException
    from fastapi.responses import RedirectResponse, Response

    @app.post("/dashboard/car/{c}/{vin}/money")
    async def dash_money_post(req: Request, c: str, vin: str) -> Response:
        snap, u = need(req)
        car = car_of(snap, c, vin)
        if not can_edit(j, u.person):
            raise HTTPException(403)
        form, file = await _form_file(req)
        edited(u, "car", {"action": "money_" + form.get("action", ""), "car": car.stock,
                          "fields": [k for k in LABEL if k in form]}, req)
        msg = act(j, car, u.person, form, file)
        return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(('Purchase: ' + msg)[:600])}#money",
                                status_code=303)

    @app.get("/dashboard/car/{c}/{vin}/money/doc/{doc_id}")
    def dash_money_doc(req: Request, c: str, vin: str, doc_id: int) -> Response:
        snap, u = need(req)
        car = any_car(snap, c, vin)
        if not can_see(j, u.person):
            raise HTTPException(404)
        return file_response(j, car, doc_id)
