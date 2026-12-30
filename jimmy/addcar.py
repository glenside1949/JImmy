"""Cars are entered and changed in Jimmy (Marc, Dec 30: "get rid of Kintone ... We will need to be able to enter a vehicle
directly in Jimmy").

Cars > Add a car (PATH). The VIN fills in year, make and model from the government's free VIN decoder (NHTSA vPIC) when it
answers, and the last 6 of it is the stock number unless someone types another. The new car is a normal car record: in
Kintone until the switch, in Jimmy after it (carbook.py), so this page works the same on both sides.
* A VIN that's in stock or pending already, or a stock number that was ever used, is refused. A car we sold and bought
  again is fine; it gets its own record, as it did in Kintone.
* A VIN with a typo (its check digit doesn't work out) is refused until someone ticks "The VIN is right".

Edit vehicle fields (car page > All vehicle details): every field on the record a person can type in, in the order of
Kintone's form. Only what was changed is saved, and a field somebody else changed meanwhile isn't written over. Left out,
because each has its own place on the car page: status, Target Run Date, location, recon steps, files, and the recon cost
boxes. Fields that work themselves out can't be typed in.

Who (my call): Owners and Managers add and edit; Billing adds. Money fields show only to Owners and Billing, as everywhere,
and their amounts aren't kept in the car's history, only that they changed.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from html import escape
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException, Request

from .models import IN_STOCK, PENDING, Car
from .util import fmt_date

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Snapshot

PATH = "/dashboard/inventory/add"
TYPES = {"SINGLE_LINE_TEXT", "MULTI_LINE_TEXT", "RICH_TEXT", "NUMBER", "DATE", "DATETIME", "TIME", "DROP_DOWN", "RADIO_BUTTON",
         "CHECK_BOX", "MULTI_SELECT", "LINK"}
MANY = {"CHECK_BOX", "MULTI_SELECT"}
MAIN = ("vin", "stock", "year", "make", "model", "color", "miles", "source", "buyer", "purchase_date", "purchase_price")
NAMES = {"vin": "VIN", "stock": "Stock number", "year": "Year", "make": "Make", "model": "Model", "color": "Color", "miles": "Miles",
         "source": "Bought from", "buyer": "Buyer", "purchase_date": "In stock date", "purchase_price": "Purchase price"}
OWN_PLACE = ("status", "target_sale", "current_location", "location_type", "location_since", "location_source", "next_destination",
             "gps_lat", "gps_lng", "gps_at", "gps_by", "off_track", "off_track_reason", "days_behind", "est_ready_date", "friday_slips",
             "total_recon_cost", "unbilled_recon", "jimmy_page", "checkin_inspection", "final_inspection", "walkaround_video")
DECODER = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/"


# ---- who, and the store ---------------------------------------------------------------------------------------
def may_edit(j: "Jimmy", p: Any) -> bool:
    from . import search
    return p is not None and getattr(p, "kind", "") == "team" and search.can_edit(j, p)


def may_add(j: "Jimmy", p: Any) -> bool:
    from . import carmoney
    return may_edit(j, p) or carmoney.can_see(j, p)


def _store(j: "Jimmy") -> Any:
    """The part of the store that holds the car records, under Jimmy's wrappers."""
    k = j.k
    while k is not None and not hasattr(type(k), "write_fields"):
        k = vars(k).get("inner") or vars(k).get("cars")
    return k


# ---- the VIN ----------------------------------------------------------------------------------------------------
_VAL = dict(zip("0123456789ABCDEFGHJKLMNPRSTUVWXYZ", [*range(10), *range(1, 9), *range(1, 6), 7, 9, *range(2, 10)]))
_WEIGHT = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)


def vin_problem(vin: str) -> str:
    """Why this can't be a car's VIN, or ""."""
    if len(vin) != 17:
        return f"A VIN has 17 letters and numbers. This one has {len(vin)}."
    if any(ch not in _VAL for ch in vin):
        return "A VIN never has the letters I, O or Q, or any punctuation."
    n = sum(_VAL[ch] * w for ch, w in zip(vin, _WEIGHT)) % 11
    return "" if vin[8] == ("X" if n == 10 else str(n)) else "One letter or number in this VIN looks wrong. Check it against the car."


def decode(j: "Jimmy", vin: str) -> dict[str, str]:
    """Year, make and model from the VIN. Nothing when the decoder doesn't answer: the person types them."""
    if getattr(j, "kintone_raw", None) is None:  # practice mode stays off the internet
        return {}
    try:
        r = httpx.get(DECODER + vin, params={"format": "json"}, timeout=5)
        r.raise_for_status()
        got = r.json()["Results"][0]
        out = {"year": got.get("ModelYear"), "make": got.get("Make"),
               "model": " ".join(x for x in (got.get("Model"), got.get("Trim")) if x)}
        return {k: str(v)[:80] for k, v in out.items() if v}
    except Exception as e:  # noqa: BLE001
        j.db.log("vin_decode_failed", error=f"{e.__class__.__name__}: {e}"[:200])
        return {}


def _same(j: "Jimmy", snap: "Snapshot", name: str, value: str) -> Car | None:
    """The car that has this VIN or stock number, in stock first, else any record."""
    c = next((c for c in snap.cars if getattr(c, name).strip().upper() == value), None)
    return c or _store(j).one_car(**{name: value})


# ---- the fields ---------------------------------------------------------------------------------------------------
def _codes(j: "Jimmy") -> dict[str, str]:
    """Jimmy's name for a detail -> its field code, for the ones the form has."""
    k = _store(j)
    form = k.form_fields()
    return {n: c for n in MAIN if (c := k.code_of(n)) in form}


def sections(j: "Jimmy", snap: "Snapshot", p: Any) -> list[tuple[str, list[dict]]]:
    """The fields this person can type in, under the form's own headings."""
    from . import carbook, carmoney, inventory, kintonecosts
    k = _store(j)
    form = k.form_fields()
    skip = {k.code_of(n) for n in OWN_PLACE}
    try:
        skip |= set(kintonecosts.field_codes(j, snap)[0].values()) | set(kintonecosts.vendor_codes(j, snap).values())
    except Exception:  # noqa: BLE001  (no car read yet)
        pass
    money = inventory.money_test(j, snap)
    secret = carmoney.can_see(j, p)
    ok = {}
    for c, f in form.items():
        if f.get("type") not in TYPES or f.get("expression") or c in skip:
            continue
        m = money(c, str(f.get("label") or c))
        if secret or not m:
            ok[c] = {**f, "code": c, "label": str(f.get("label") or c), "money": m}
    out: list[tuple[str, list[dict]]] = [("The car", [])]

    def walk(rows: list[dict]) -> None:
        for row in rows:
            if row.get("type") == "GROUP":
                out.append((str((form.get(row.get("code")) or {}).get("label") or row.get("code")), []))
                walk(row.get("layout") or [])
                out.append(("More", []))
                continue
            for x in row.get("fields") or []:
                text = re.sub(r"<[^>]+>|&nbsp;", " ", str(x.get("label") or "")).strip() if x.get("type") == "LABEL" else ""
                if text and len(text) < 50:
                    out.append((text, []))
                elif x.get("code") in ok:
                    out[-1][1].append(ok.pop(x["code"]))
    walk(json.loads(j.db.get(carbook.LAYOUT) or "[]"))
    if ok:
        rest = sorted(ok.values(), key=lambda f: f["label"].lower())
        out.append(("Other fields" if any(fs for _, fs in out) else "Fields", rest))
    return [(t, fs) for t, fs in out if fs]


def _zone(j: "Jimmy") -> ZoneInfo:
    return j.cfg.tz


def _options(f: dict) -> list[str]:
    o = f.get("options") or {}
    return sorted(o, key=lambda x: int((o[x] or {}).get("index") or 0))


def _shown(j: "Jimmy", f: dict, v: Any) -> Any:
    """A value as the page's box has it."""
    if f["type"] in MANY:
        return [str(x) for x in v or []]
    v = str(v if v is not None else "")
    if f["type"] == "DATETIME" and v:
        return f"{datetime.fromisoformat(v.replace('Z', '+00:00')).astimezone(_zone(j)):%Y-%m-%dT%H:%M}"
    return v.replace("\r\n", "\n")


def _typed(j: "Jimmy", f: dict, v: Any) -> Any:
    """What was typed, as the record keeps it. ValueError says what's wrong."""
    t, name = f["type"], f["label"]
    if t in MANY:
        bad = [x for x in v if x not in _options(f)]
        if bad:
            raise ValueError(f"{name} has no choice {bad[0]}.")
        return list(v)
    v = str(v or "").replace("\r\n", "\n").strip()
    if not v:
        return ""
    if t in ("DROP_DOWN", "RADIO_BUTTON") and v not in _options(f):
        raise ValueError(f"{name} has no choice {v}.")
    if t == "NUMBER":
        n = re.sub(r"[$,\s]", "", v)
        if not re.fullmatch(r"-?\d+(\.\d+)?", n):
            raise ValueError(f"{name} has to be a number.")
        return n
    try:
        if t == "DATE":
            return date.fromisoformat(v).isoformat()
        if t == "DATETIME":
            return f"{datetime.fromisoformat(v).replace(tzinfo=_zone(j)).astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    except ValueError as e:
        raise ValueError(f"{name} has to be a date.") from e
    return v


def _box(f: dict, v: Any, list_id: str = "") -> str:
    """One field: its label and its box. v is what _shown gives."""
    n, t, q = f"f:{f['code']}", f["type"], lambda s: escape(str(s), quote=True)
    star = " <span class=req>*</span>" if f.get("required") else ""
    if t in MANY:
        opts = _options(f) + [x for x in v if x not in _options(f)]
        return (f"<fieldset class='fld wide'><legend>{escape(f['label'])}{star}</legend>" + "".join(
            f"<label class=tick><input type=checkbox name='{q(n)}' value='{q(o)}'{' checked' if o in v else ''}> {escape(o)}</label>"
            for o in opts) + "</fieldset>")
    if t in ("MULTI_LINE_TEXT", "RICH_TEXT"):
        box = f"<textarea name='{q(n)}' rows=3>{escape(v)}</textarea>"
    elif t in ("DROP_DOWN", "RADIO_BUTTON"):
        opts = [""] + _options(f) + ([v] if v and v not in _options(f) else [])
        box = f"<select name='{q(n)}'>" + "".join(
            f"<option value='{q(o)}'{' selected' if o == v else ''}>{escape(o) or '-'}</option>" for o in opts) + "</select>"
    else:
        kind = {"DATE": "date", "DATETIME": "datetime-local", "TIME": "time"}.get(t, "text")
        more = " inputmode=decimal" if t == "NUMBER" else ""
        more += f" list={list_id}" if list_id else ""
        box = f"<input type={kind} name='{q(n)}' value='{q(v)}' autocomplete=off{more}>"
    return f"<label class='fld{' wide' if t in ('MULTI_LINE_TEXT', 'RICH_TEXT') else ''}'><span>{escape(f['label'])}{star}</span>{box}</label>"


CSS = """<style>.ac{max-width:820px;margin:auto}.ac .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px 16px}
.ac .fld{display:block;border:0;padding:0;margin:0;min-width:0}.ac .fld>span,.ac legend{display:block;font-weight:600;font-size:14px;margin-bottom:4px;padding:0}
.ac .wide{grid-column:1/-1}.ac input:not([type=checkbox]),.ac select,.ac textarea{width:100%;box-sizing:border-box;font-size:16px;padding:9px;
border:1px solid #bbb;border-radius:8px;background:#fff}.ac .tick{display:inline-block;margin:4px 16px 4px 0;font-weight:400}
.ac .tick input{width:18px;height:18px;vertical-align:-3px}.ac .req{color:#c62828}.ac h2{font-size:17px;margin:20px 0 8px}
.ac .save{position:sticky;bottom:0;background:#fff;border-top:1px solid #ddd;padding:12px 0;margin-top:16px}
.ac button.go{font-size:16px;padding:11px 22px}.ac #vinmsg{font-size:14px;margin:8px 0 0;min-height:20px}.ac details{margin-top:16px}
.ac summary{cursor:pointer;font-weight:600}
@media(max-width:800px){.ac .save{position:static;background:none;border:0}.ac .save button{width:100%}}</style>"""


# ---- Add a car ----------------------------------------------------------------------------------------------------------
JS = """<script>(function(){
var f=document.getElementById('acf'),v=f.querySelector('[data-n=vin] input'),m=document.getElementById('vinmsg'),last='';
function box(n){return f.querySelector('[data-n='+n+'] input,[data-n='+n+'] select')}
function put(n,x){var b=box(n);if(!b||!x||(b.value&&!b.dataset.auto))return;
 if(b.tagName=='SELECT'){var o=[].find.call(b.options,function(o){return o.value.toLowerCase()==x.toLowerCase()});if(!o)return;x=o.value}
 b.value=x;b.dataset.auto=1}
f.addEventListener('input',function(e){delete e.target.dataset.auto});
function look(){var s=v.value.toUpperCase().replace(/[^A-Z0-9]/g,'');
 if(s.length!=17){m.textContent=s?s.length+' of 17':'';last='';return}
 if(s==last)return;last=s;put('stock',s.slice(-6));m.textContent='Looking up the VIN...';
 fetch('%s/vin?vin='+s).then(function(r){return r.json()}).then(function(d){if(s!=last)return;m.textContent=d.say;
  ['year','make','model'].forEach(function(n){put(n,d[n])})}).catch(function(){m.textContent=''})}
v.addEventListener('input',look);if(v.value)look();
})()</script>""" % PATH


def _suggest(snap: "Snapshot", name: str) -> str:
    seen = sorted({getattr(c, name).strip() for c in snap.cars if getattr(c, name, "")}, key=str.lower)[:200]
    return f"<datalist id=ac-{name}>" + "".join(f"<option>{escape(x)}</option>" for x in seen) + "</datalist>"


def add_body(j: "Jimmy", snap: "Snapshot", u: Any, typed: Any = None, msg: str = "", ask_vin: bool = False) -> str:
    """typed: the form that was sent, to show it again with what's wrong."""
    from . import carmap, carmoney
    codes, secret = _codes(j), carmoney.can_see(j, u.person)
    secs = sections(j, snap, u.person)
    by_code = {f["code"]: f for _, fs in secs for f in fs}
    form = _store(j).form_fields()

    def val(f: dict) -> Any:
        n = f"f:{f['code']}"
        if typed is not None:
            return typed.getlist(n) if f["type"] in MANY else str(typed.get(n) or "")
        d = f.get("defaultValue")
        if f["code"] == codes.get("purchase_date"):
            return j.today().isoformat()
        if f["type"] == "DATE" and f.get("defaultNowValue"):
            return j.today().isoformat()
        return list(d or []) if f["type"] in MANY else str(d) if isinstance(d, str) and f["type"] != "DATETIME" else ""
    main = []
    for n in MAIN:
        c = codes.get(n)
        if not c or (n == "purchase_price" and not secret) or form[c].get("type") not in TYPES:
            continue
        f = {**form[c], "code": c, "label": NAMES[n], "required": n in ("vin", "stock") or form[c].get("required")}
        by_code.pop(c, None)
        main.append(f"<div data-n={n}>{_box(f, val(f), f'ac-{n}' if n in ('source', 'buyer') else '')}</div>")
    must = [f for f in by_code.values() if f.get("required")]
    h = [CSS, "<div class=ac>"]
    if msg:
        h.append(f"<p class='flash err'>{escape(msg)}</p>")
    h.append(f"<form method=post id=acf action='{PATH}'><div class=card><p class=muted style='margin-top:0'>Type or paste the VIN. Jimmy fills in "
             f"what he can.</p><div class=grid>{main[0]}</div><div id=vinmsg role=status></div>")
    if ask_vin:
        h.append("<label class=tick><input type=checkbox name=vin_ok value=1> The VIN is right, add it anyway</label>")
    h.append(f"<div class=grid style='margin-top:12px'>{''.join(main[1:])}{''.join(_box(f, val(f)) for f in must)}")
    if may_edit(j, u.person):
        t = (lambda n: escape(str(typed.get(n) or ""), quote=True)) if typed is not None else (lambda n: "")
        names = [x["name"] for x in carmap.locations(j) if x.get("name")]
        names += [] if j.cfg.auction_location in names else [j.cfg.auction_location]
        h.append(f"<label class=fld><span>Target Run Date</span><input type=date name=target_sale value='{t('target_sale')}'></label>"
                 "<label class=fld><span>Where it is now</span><select name=location><option value=''>-</option>" + "".join(
                     f"<option{' selected' if typed is not None and typed.get('location') == x else ''}>{escape(x)}</option>" for x in names)
                 + "</select></label>")
    h.append("</div></div>")
    rest = [(t, [f for f in fs if f["code"] in by_code and not f.get("required")]) for t, fs in secs]
    rest = [(t, fs) for t, fs in rest if fs]
    if rest:
        h.append(f"<details class=card{' open' if typed is not None and typed.get('more') else ''}><summary>More fields "
                 f"({sum(len(fs) for _, fs in rest)})</summary><p class=muted>All optional. They can be filled in later on the car's page.</p>" + "".join(
                     f"<h2>{escape(t)}</h2><div class=grid>{''.join(_box(f, val(f)) for f in fs)}</div>" for t, fs in rest) + "</details>")
    h.append(f"<div class=save><button class=go>Add this car</button></div></form>{_suggest(snap, 'source')}{_suggest(snap, 'buyer')}{JS}</div>")
    return "".join(h)


class Problem(ValueError):
    def __init__(self, say: str, vin: bool = False):
        super().__init__(say)
        self.vin = vin


def add(j: "Jimmy", snap: "Snapshot", u: Any, form: Any) -> tuple[Car | None, str]:
    """Save the new car. Raises Problem with what to fix; nothing is saved then."""
    from . import search
    if not may_add(j, u.person):
        raise Problem("Only owners, managers and billing can add a car.")
    if j.cfg.read_only:
        raise Problem("Not added: Jimmy is in read-only mode.")
    k, codes = _store(j), _codes(j)
    if "vin" not in codes or "stock" not in codes:
        raise Problem("Not added: Jimmy can't read the car record's fields right now. Try again in a minute.")
    allowed = {f["code"]: f for _, fs in sections(j, snap, u.person) for f in fs}
    vin = re.sub(r"[\s-]", "", str(form.get(f"f:{codes['vin']}") or "")).upper()
    stock = str(form.get(f"f:{codes['stock']}") or "").strip().upper()
    if not vin:
        raise Problem("Type the VIN.")
    if (why := vin_problem(vin)) and not form.get("vin_ok"):
        raise Problem(why, vin=True)
    if not re.fullmatch(r"[A-Z0-9-]{1,40}", vin):
        raise Problem("A VIN only has letters and numbers.")
    stock = stock or vin[-6:]
    if not re.fullmatch(r"[A-Z0-9 ./_-]{1,40}", stock):
        raise Problem("A stock number only has letters, numbers and dashes.")
    try:
        before = _same(j, snap, "vin", vin)
        if before is not None and (before.status or IN_STOCK).upper() in (IN_STOCK, PENDING):
            raise Problem(f"This VIN is already here as stock {before.stock}.")
        other = _same(j, snap, "stock", stock)
        if other is not None:
            raise Problem(f"Stock number {stock} was already used, for a {' '.join(x for x in (other.year, other.make, other.model) if x)}. "
                          f"Pick another, like {stock}A.")
        vals: dict[str, Any] = {}
        for c, f in allowed.items():
            v = _typed(j, f, form.getlist(f"f:{c}") if f["type"] in MANY else form.get(f"f:{c}"))
            if v not in ("", []):
                vals[c] = v
            elif f.get("required") and c not in (codes["vin"], codes["stock"]):
                raise Problem(f"{f['label']} can't be blank.")
        vals[codes["vin"]], vals[codes["stock"]] = vin, stock
        status, prop = k.code_of("status"), k.form_fields().get(k.code_of("status")) or {}
        vals[status] = next((o for o in _options(prop) if o.upper() == IN_STOCK), IN_STOCK)
        cid = k.add_car(vals)
    except Problem:
        raise
    except ValueError as e:
        raise Problem(str(e)) from e
    except Exception as e:  # noqa: BLE001  (Kintone's own words; nothing was saved)
        j.db.log("car_add_failed", person=u.name, actor=u.name, vin=vin, stock=stock, error=str(e)[:400])
        raise Problem(f"Not added: {str(e)[:300]}") from e
    j.db.log("car_added", car_id=str(cid), person=u.name, actor=u.name, vin=vin, stock=stock)
    said = f"Stock {stock} is added."
    if before is not None:
        said += f" We had this car before, as stock {before.stock}{f', sold {fmt_date(before.sold_date)}' if before.sold_date else ''}."
    now = j.k.snapshot()
    car = now.car(str(cid))
    if car is not None and may_edit(j, u.person):
        more = {n: str(form.get(n) or "") for n in ("target_sale", "location") if form.get(n)}
        if more:
            said += " " + search.edit_car(j, now, u.person, car, more)
    return car, said


# ---- Edit vehicle fields ------------------------------------------------------------------------------------------------
def edit_body(j: "Jimmy", snap: "Snapshot", u: Any, car: Car, back: str, msg: str = "", typed: Any = None) -> str:
    vals = _store(j).raw_fields(car.id)
    secs = sections(j, snap, u.person)
    h = [CSS, f"<div class=ac><p><a href='{escape(back, quote=True)}'>&larr; Back to the car</a></p>"]
    if msg:
        h.append(f"<p class='flash{' err' if msg.startswith('Not') else ''}'>{escape(msg)}</p>")
    h.append(f"<form method=post action='{escape(back, quote=True)}/fields'><p class=muted>Status, Target Run Date, location, recon steps, costs and "
             "files are changed on the car's page. Fields that Jimmy works out aren't here.</p>")
    for t, fs in secs:
        boxes = []
        for f in fs:
            was = _shown(j, f, vals.get(f["code"]))
            n = f"f:{f['code']}"
            v = was if typed is None or f"o:{f['code']}" not in typed else typed.getlist(n) if f["type"] in MANY else str(typed.get(n) or "")
            boxes.append(_box(f, v) + f"<input type=hidden name='{escape('o:' + f['code'], quote=True)}' value='{escape(json.dumps(was), quote=True)}'>")
        h.append(f"<h2>{escape(t)}</h2><div class='card grid'>{''.join(boxes)}</div>")
    return "".join(h) + "<div class=save><button class=go>Save changes</button></div></form></div>"


def save_edit(j: "Jimmy", snap: "Snapshot", u: Any, car: Car, form: Any) -> str:
    """Save what the person changed. Raises Problem; nothing is saved then."""
    if j.cfg.read_only:
        raise Problem("Not saved: Jimmy is in read-only mode.")
    k, codes = _store(j), _codes(j)
    now = k.raw_fields(car.id)
    out: dict[str, Any] = {}
    names: list[dict] = []
    try:
        for _, fs in sections(j, snap, u.person):
            for f in fs:
                c = f["code"]
                if f"o:{c}" not in form:
                    continue
                was = json.loads(str(form[f"o:{c}"]))
                new = form.getlist(f"f:{c}") if f["type"] in MANY else str(form.get(f"f:{c}") or "").replace("\r\n", "\n")
                if (sorted(new) == sorted(was)) if f["type"] in MANY else new.strip() == was.strip():
                    continue
                if _shown(j, f, now.get(c)) != was:
                    raise Problem(f"Not saved: someone changed {f['label']} while you had this open. It's now "
                                  f"{_shown(j, f, now.get(c)) or 'blank'}. Open this page again.")
                v = _typed(j, f, new)
                if c in (codes.get("vin"), codes.get("stock")):
                    which = "vin" if c == codes.get("vin") else "stock"
                    v = re.sub(r"\s", "", v).upper() if which == "vin" else v.upper()
                    if not re.fullmatch(r"[A-Z0-9 ./_-]{1,40}", v):
                        raise Problem(f"Not saved: {f['label']} can't be blank, and only has letters, numbers and dashes.")
                    same = _same(j, snap, which, v)
                    if same is not None and same.id != car.id:
                        raise Problem(f"Not saved: {f['label']} {v} belongs to stock {same.stock}.")
                if f.get("required") and v in ("", []):
                    raise Problem(f"Not saved: {f['label']} can't be blank.")
                out[c] = v
                names.append({**f, "was": was})
        if not out:
            return "Nothing was changed."
        k.write_fields(car.id, out)
    except Problem:
        raise
    except ValueError as e:
        raise Problem(f"Not saved: {e}") from e
    except Exception as e:  # noqa: BLE001
        j.db.log("car_edit_failed", car_id=car.id, person=u.name, actor=u.name, error=str(e)[:400])
        raise Problem(f"Not saved: {str(e)[:300]}") from e
    for f in names:
        show = (lambda v: "(amount not shown)" if f["money"] else ", ".join(v) if isinstance(v, list) else str(v)[:300])  # noqa: B023
        j.db.log("field_change", car_id=car.id, actor=u.name, record="car", field=f["label"], old=show(f["was"]), new=show(out[f["code"]]),
                 reason="edited on Edit vehicle fields")
    return f"Saved: {', '.join(f['label'] for f in names)}."


def register(app: Any, j: "Jimmy", need: Any, go: Any, edited: Any) -> None:
    from fastapi.responses import HTMLResponse, Response

    from . import carpage, soldcar
    from .dashboard import adapt, page

    def adder(req: Request) -> tuple[Any, Any]:
        snap, u = need(req)
        if not may_add(j, u.person):
            raise HTTPException(404)
        return snap, u

    def show(snap: Any, u: Any, *a: Any) -> str:
        return adapt(j, page("Add a car", "Glenside Auto Sales · a car we just bought", add_body(j, snap, u, *a)), u, "/inventory/add")

    @app.get(PATH, response_class=HTMLResponse)
    def add_get(req: Request) -> str:
        return show(*adder(req))

    @app.get(PATH + "/vin")
    def add_vin(req: Request, vin: str = "") -> dict:
        snap, _u = adder(req)
        vin = vin.strip().upper()
        if why := vin_problem(vin):
            return {"say": why}
        try:
            had = _same(j, snap, "vin", vin)
        except Exception:  # noqa: BLE001  (checked again when the car is saved)
            had = None
        if had is not None and (had.status or IN_STOCK).upper() in (IN_STOCK, PENDING):
            return {"say": f"This VIN is already here as stock {had.stock}."}
        got = decode(j, vin)
        say = " ".join(got.get(x, "") for x in ("year", "make", "model")).strip() or "The VIN checks out. Type the year, make and model."
        return {**got, "say": say + (f" · We had it before, as stock {had.stock}." if had is not None else "")}

    @app.post(PATH)
    async def add_post(req: Request) -> Response:
        snap, u = adder(req)
        form = await req.form()
        edited(u, "add a car", {"action": "add"}, req)
        try:
            car, said = add(j, snap, u, form)
        except Problem as e:
            return HTMLResponse(show(snap, u, form, str(e), e.vin), status_code=422)
        return go("/dashboard" + carpage.path(j.cfg, car) if car is not None else "/dashboard/inventory", said)

    def the_car(req: Request, c: str, vin: str) -> tuple[Any, Any, Car]:
        snap, u = need(req)
        car = soldcar.get(j, snap, c, vin) if may_edit(j, u.person) else None
        if car is None:
            raise HTTPException(404)
        return snap, u, car

    def fields_page(snap: Any, u: Any, car: Car, *a: Any) -> str:
        name = " ".join(x for x in (f"Stock {car.stock}", car.year, car.make, car.model) if x)
        return adapt(j, page("Edit vehicle fields", escape(name), edit_body(j, snap, u, car, "/dashboard" + carpage.path(j.cfg, car), *a)), u, "/search")

    @app.get("/dashboard/car/{c}/{vin}/fields", response_class=HTMLResponse)
    def fields_get(req: Request, c: str, vin: str) -> str:
        return fields_page(*the_car(req, c, vin))

    @app.post("/dashboard/car/{c}/{vin}/fields")
    async def fields_post(req: Request, c: str, vin: str) -> Response:
        snap, u, car = the_car(req, c, vin)
        form = await req.form()
        edited(u, "edit vehicle fields", {"action": "save"}, req, car.id)
        try:
            said = save_edit(j, snap, u, car, form)
        except Problem as e:
            return HTMLResponse(fields_page(snap, u, car, str(e), form), status_code=422)
        new = _store(j).one_car(car_id=car.id) or car  # its address changes with its VIN
        return go("/dashboard" + carpage.path(j.cfg, new), said)
