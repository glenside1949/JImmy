"""Inventory map (Marc, Dec 10): where every car is. Tap a pin to list the cars there.

Only places with a car there now get a pin: vendors, Manheim Auto Auction and our
own lots all drop off the map when they're empty (Marc, Dec 22). The "Show all
vendors" button adds the active vendors that have no car.

Each car is placed by, in order:
1. its last phone GPS fix (taken when a driver or vendor tapped Picked up,
   Delivered or Done), if that's newer than its last location change;
2. the coordinates of its current location on the Locations tab (lots,
   auctions, vendor sites), matched by name or vendor;
3. otherwise it's listed under "No map position".

The page uses Leaflet with OpenStreetMap tiles, loaded by the viewer's browser.
If the map library can't load, it falls back to a plain plotted view.
Private link: the recon board's link + /map
"""
from __future__ import annotations

import difflib
import json
import re
from html import escape
from typing import TYPE_CHECKING, Any

from . import board, todo
from .models import PENDING, IN_STOCK, Snapshot
from .util import AVATAR, FOOTER, fmt_date, fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy


def link(j: "Jimmy") -> str:
    return board.link(j) + "/map"


def locations(j: "Jimmy") -> list[dict]:
    L = getattr(j.k, "lists", None)
    if L is not None:
        return L.locations
    return list(getattr(j.k, "locations", []) or [])


def _match(locs: list[dict], name: str) -> dict | None:
    n = (name or "").strip().lower()
    if not n:
        return None
    for x in locs:
        if x["name"].lower() == n or (x.get("vendor") or "").lower() == n:
            return x
    for x in locs:  # "In transit to Keystone Collision" and similar
        if x["name"].lower() in n:
            return None if n.startswith("in transit") else x
    return None


def close_name(text: str, names: list[str]) -> str:
    """The one known name that `text` is a near-identical spelling of ("South Hampton Collision" =
    Southampton Collision, "ONiel Nissan" = O'Neil Nissan), or ''. Strict on purpose: a different
    shop with a similar name ("Kelly Nissan", "Maaco Philly") never matches."""
    def squeeze(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())
    t = squeeze(text)
    if len(t) < 8:
        return ""
    got = {n for n in names if n and difflib.SequenceMatcher(None, t, squeeze(n)).ratio() >= 0.9}
    return got.pop() if len(got) == 1 else ""


def place_for(j: "Jimmy", locs: list[dict], name: str) -> dict | None:
    """_match, then the auction by Kintone's name for it ("MAA - At Sale to Run"), then our own
    lots by their other names ("Manheim lot" = the sheet's "Glenside lot")."""
    got = _match(locs, name)
    if got is not None:
        return got
    if (name or "").lower().split()[:1] == ["maa"]:
        return _match(locs, j.cfg.auction_location)
    from . import roles
    own = roles.match_location(j, name)
    if own:
        return own_lot(j, locs, own)
    near = close_name(name, [x["name"] for x in locs])
    return next((x for x in locs if x["name"] == near), None) if near else None


def own_lot(j: "Jimmy", locs: list[dict], own: str) -> dict | None:
    """The Locations tab row for one of our own locations: by name or other spelling, else the only
    Lot row that has its first word ("Wyandotte Road" = the sheet's "Wyandotte Storage")."""
    from . import roles
    got = next((x for x in locs if roles.match_location(j, x.get("name") or "") == own), None)
    if got is not None:
        return got
    word = own.lower().split()[0]
    rows = [x for x in locs if (x.get("type") or "").lower() == "lot" and word in x["name"].lower().split()]
    return rows[0] if len(rows) == 1 else None


def data(j: "Jimmy", snap: Snapshot) -> dict[str, Any]:
    locs = [x for x in locations(j) if x.get("lat") is not None]
    places: dict[str, dict] = {}
    for x in locs:
        places[x["name"]] = {"name": x["name"], "type": x.get("type") or "", "address": x.get("address", ""),
                             "lat": x["lat"], "lng": x["lng"], "cars": [],
                             "vendor": bool(x.get("vendor")) or (x.get("type", "").lower() == "vendor")}
    gps_cars, unplaced = [], []
    for c in snap.cars:
        if c.status not in (IN_STOCK, PENDING):
            continue
        step = next(iter(c.open_steps()), None)
        item = {"stock": c.stock, "car": f"{c.year} {c.make} {c.model}" + (f" · {c.color}" if c.color else ""), "status": c.status,
                "off": c.off_track == "Yes", "run": fmt_date(c.target_sale) if c.target_sale else "none",
                "loc": c.current_location or "Unknown", "ltype": c.location_type or "",
                "step": f"{step.type}{' at ' + step.vendor if step and step.vendor else ''}" if step else f"Ready, next: {j.cfg.auction_location}",
                "why": c.off_track_reason if c.off_track == "Yes" else ""}
        fresh_gps = c.gps_lat is not None and c.gps_at and (not c.location_since or c.gps_at > c.location_since)
        place = place_for(j, locs, c.current_location)
        if place and not fresh_gps:
            places[place["name"]]["cars"].append(item)
        elif c.gps_lat is not None:
            item.update(lat=c.gps_lat, lng=c.gps_lng, gps=f"GPS {c.gps_by}, {fmt_time(j.cfg, c.gps_at, '%m/%d %-I:%M %p')}"
                        if c.gps_at else "GPS")
            gps_cars.append(item)
        else:
            unplaced.append(item)
    # for the "Show all vendors" button: which empty vendor pins to add, and which vendors have no pin to add
    inactive = {v.name.lower() for v in snap.vendors if v.contact_status == "Inactive"}
    pinned = set()
    for x in locs:
        p = places[x["name"]]
        names = {x["name"].lower(), (x.get("vendor") or "").lower()} - {""}
        p["active"] = not names & inactive
        pinned |= names
    no_pin = sorted(v.name for v in snap.vendors if v.name.lower() not in inactive | pinned and not v.on_site)
    from . import roles
    no_lot = [own for own in roles.locations(j) if own_lot(j, locs, own) is None]
    return {"places": list(places.values()), "gps": gps_cars, "unplaced": unplaced, "no_pin": no_pin, "no_lot": no_lot}


CSS = """body{margin:0;font-family:-apple-system,system-ui,sans-serif;background:#f4f5f7}
header{background:#14365d;color:#fff;padding:10px 14px}h1{margin:0;font-size:18px}
.bar{display:flex;flex-wrap:wrap;gap:8px;padding:8px 12px;background:#fff;border-bottom:1px solid #ddd;font-size:14px}
.bar label{white-space:nowrap}#map{height:calc(100vh - 150px);min-height:420px}
#side{padding:8px 12px;font-size:13px}.pin{font-size:12px;font-weight:700;color:#fff;border-radius:16px;
padding:3px 8px;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,.4);white-space:nowrap}
.lot{background:#14365d}.vendor{background:#6a4c93}.auction{background:#2e7d32}.gpsdot{background:#ef6c00}
.allv{font:inherit;padding:4px 12px;border:1px solid #14365d;border-radius:16px;background:#fff;color:#14365d;cursor:pointer}
.allv[aria-pressed=true]{background:#14365d;color:#fff}
.off{outline:3px solid #c62828}.legend span{margin-right:10px}.popup b{display:block;margin-bottom:4px}
.popup li{margin:2px 0}.popup .o{color:#c62828}#fallback{position:relative;background:#e8ecef;width:100%;height:100%}
#fallback div{position:absolute;transform:translate(-50%,-50%)}"""

JS = """
var D=__DATA__;
function kind(p){var t=(p.type||'').toLowerCase();return p.vendor||t=='vendor'?'vendor':(t.indexOf('auction')>=0?'auction':'lot')}
function shown(c){var f=document.getElementById('f_off').checked,s=document.getElementById('f_status').value;
 if(f&&!c.off)return false;if(s&&c.status!=s)return false;return true}
function carLine(c){return '<li'+(c.off?' class=o':'')+'><b style="display:inline">'+c.stock+'</b> '+c.car+
 ' &middot; '+c.step+' &middot; run '+c.run+(c.off?' &middot; OFF TRACK':'')+(c.gps?'<br><small>'+c.gps+'</small>':'')+'</li>'}
function popup(p,cars){return '<div class=popup><b>'+p.name+'</b>'+(p.address?'<small>'+p.address+'</small>':'')+
 (cars.length?'<ul>'+cars.map(carLine).join('')+'</ul>':'<p>'+(p.cars&&p.cars.length?'No cars here match the filter.':'No cars here now.')+'</p>')+'</div>'}
function label(p,cars){var off=cars.some(function(c){return c.off});
 return '<div class="pin '+kind(p)+(off?' off':'')+'">'+p.name+': '+cars.length+'</div>'}
var layer=null,map=null,allv=false,pts=[];
function fit(){if(map&&pts.length)map.fitBounds(pts,{padding:[40,40],maxZoom:14})}
function setAll(on){allv=on;var b=document.getElementById('allv');b.setAttribute('aria-pressed',on);
 b.textContent=on?'Show only places with cars':'Show all vendors'}
function toggleAll(){setAll(!allv);if(allv)document.getElementById('f_vendor').checked=true;draw();fit()}
function draw(){
 var tv={lot:document.getElementById('f_lot').checked,vendor:document.getElementById('f_vendor').checked,
   auction:document.getElementById('f_auction').checked};
 var items=[],total=0;
 D.places.forEach(function(p){if(!tv[kind(p)])return;var cars=p.cars.filter(shown);total+=cars.length;
   if(!cars.length&&!(allv&&kind(p)=='vendor'&&p.active))return;  // empty places stay off the map
   items.push({lat:p.lat,lng:p.lng,html:label(p,cars),pop:popup(p,cars)})});
 D.gps.filter(shown).forEach(function(c){total++;items.push({lat:c.lat,lng:c.lng,
   html:'<div class="pin gpsdot'+(c.off?' off':'')+'">'+c.stock+'</div>',pop:popup({name:'Car '+c.stock+' (phone GPS)'},[c])})});
 var un=D.unplaced.filter(shown);
 document.getElementById('count').textContent=total+' cars on the map'+(un.length?', '+un.length+' without a position':'');
 document.getElementById('side').innerHTML=un.length?'<b>No map position</b><ul>'+un.map(carLine).join('')+'</ul>':'';
 if(D.no_lot.length){var nl=document.createElement('p');
   nl.textContent='Our locations that can\u2019t show on the map yet: '+D.no_lot.join(', ')+
     '. Add a row with Coordinates on the Locations tab of the Jimmy Lists sheet.';document.getElementById('side').prepend(nl)}
 if(allv&&D.no_pin.length){var np=document.createElement('p');
   np.textContent='Vendors with no address on the map yet: '+D.no_pin.join(', ');document.getElementById('side').appendChild(np)}
 pts=items.map(function(i){return[i.lat,i.lng]});
 if(window.L&&map){if(layer)layer.remove();layer=L.layerGroup().addTo(map);
   items.forEach(function(i){L.marker([i.lat,i.lng],{icon:L.divIcon({html:i.html,className:'',iconSize:null})})
     .bindPopup(i.pop).addTo(layer)});return}
 var fb=document.getElementById('fallback');fb.innerHTML='';if(!items.length)return;
 var la=items.map(function(i){return i.lat}),ln=items.map(function(i){return i.lng});
 var a=Math.min.apply(0,la),b=Math.max.apply(0,la),c=Math.min.apply(0,ln),d=Math.max.apply(0,ln);
 items.forEach(function(i){var el=document.createElement('div');
   el.style.left=(8+84*((i.lng-c)/((d-c)||1)))+'%';el.style.top=(8+84*(1-(i.lat-a)/((b-a)||1)))+'%';
   el.innerHTML=i.html;el.onclick=function(){document.getElementById('side').innerHTML=i.pop};fb.appendChild(el)});
}
window.addEventListener('load',function(){
 if(window.L){map=L.map('map');L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,
     attribution:'&copy; OpenStreetMap contributors'}).addTo(map);
   map.setView([40.1634,-76.3950],11)}
 else document.getElementById('map').innerHTML='<div id=fallback></div>';
 draw();fit()});
"""


def render(j: "Jimmy", snap: Snapshot) -> str:
    d = data(j, snap)
    j.db.log("map_opened")
    n_off = sum(1 for p in d["places"] for c in p["cars"] if c["off"]) + sum(1 for c in d["gps"] if c["off"])
    return (
        "<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>Jimmy: inventory map</title>"
        "<link rel=stylesheet href='https://unpkg.com/leaflet@1.9.4/dist/leaflet.css'>"
        "<script src='https://unpkg.com/leaflet@1.9.4/dist/leaflet.js'></script>"
        f"<style>{CSS}</style></head><body><header>{AVATAR}<h1>Inventory map</h1>"
        f"<div style='font-size:13px'>Glenside Auto Sales · {fmt_date(j.today())} · <span id=count></span> · "
        f"{n_off} off track · <a style='color:#fff' href='{escape(board.link(j))}'>recon board</a></div></header>"
        "<div class=bar><label><input type=checkbox id=f_lot checked onchange=draw()> Lots</label>"
        "<label><input type=checkbox id=f_vendor checked onchange=draw()> Vendors</label>"
        "<label><input type=checkbox id=f_auction checked onchange=draw()> Auctions</label>"
        "<button type=button id=allv class=allv aria-pressed=false onclick=toggleAll()>Show all vendors</button>"
        "<label><input type=checkbox id=f_off onchange=draw()> Off track only</label>"
        "<select id=f_status onchange=draw()><option value=''>All statuses</option>"
        f"<option>{IN_STOCK}</option><option>{PENDING}</option></select>"
        "<span class=legend><span class='pin lot'>Lot</span><span class='pin vendor'>Vendor</span>"
        "<span class='pin auction'>Auction</span><span class='pin gpsdot'>Phone GPS</span></span></div>"
        "<div id=map></div><div id=side></div>"
        f"<script>{JS.replace('__DATA__', json.dumps(d).replace('</', '<\\\\/'))}</script>{FOOTER}</body></html>")
