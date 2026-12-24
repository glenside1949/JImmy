"""Find a car on the list you're looking at (Marc's inspector, Dec 22: "Finding cars on the list requires me to
either scroll through every task, or use the Chrome Find function").

* My list: the Find box at the top filters the person's own list as they type, and the little count buttons
  (Check-in inspection: 23) filter by kind of work. The same box still searches every car (Find).
* The run list (the auction list): the same box over its table.

Everything happens in the page: each card or row carries its searchable words in data-k, so typing asks the
server nothing and adds no database or Kintone reads. The Run list button stays pinned with the box.
"""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Jimmy
    from .models import Car, Snapshot


def words_for(car: "Car | None", text: str = "", team: bool = True) -> str:
    """The searchable words of one card, lower case. Vendors: only what their card and car already show."""
    from . import search
    bits = [text]
    if car is not None:
        bits += [car.stock, car.vin or "", car.year, car.make, car.model, car.color]
        make = (car.make or "").lower()
        bits += [short for short, full in search.ALIASES.items() if full in make]
        if car.color:
            bits += [w for w, fam in search.COLORS.items() if search._color_ok(car, {fam})]
        body = search.body_of(car)
        bits += [w for w, kind in search.BODIES.items() if kind == body]
        if team:
            bits += [car.current_location, car.source, car.buyer]
    raw = " ".join(str(b) for b in bits if b).lower()
    joined = [re.sub(r"[^a-z0-9]", "", w) for w in raw.split() if re.search(r"[a-z0-9][^a-z0-9]+[a-z0-9]", w)]  # f-150
    seen = dict.fromkeys(re.sub(r"[^a-z0-9]+", " ", raw).split() + joined)
    return " ".join(seen)


def attrs(car: "Car | None", text: str, team: bool = True, group: str = "") -> str:
    """data-k (and data-g, the kind of work) for one card or row."""
    return f" data-k='{escape(words_for(car, text, team), quote=True)}'" + (
        f" data-g='{escape(group, quote=True)}'" if group else "")


CSS = """
.lfbar{position:sticky;top:0;z-index:1500;background:#f4f5f7;padding:6px 0;margin:0 0 6px}.lfbar .srch{margin:0 0 6px}
.lfbar input[type=search]{min-width:0;width:100%}.lfrow{display:flex;gap:8px;align-items:center;justify-content:space-between;font-size:14px}
.lfrow .lfn{flex:1;min-width:0;color:#444}.lfrow .lfn a{font-weight:600;color:#14365d}
a.lfrun{flex:none;display:inline-flex;align-items:center;min-height:36px;padding:0 14px;border-radius:18px;background:#fff;
border:1px solid #14365d;color:#14365d !important;font-weight:600;text-decoration:none !important}
button.lfx{padding:4px 10px;font-size:13px;border-radius:14px;margin:0 0 0 6px;border:1px solid #b8c2cf;background:#fff;color:#333}
.counts button{background:#fff;border:1px solid #d5d9e0;border-radius:16px;padding:7px 12px;margin:0;font-size:13px;white-space:nowrap;color:#1d1d1f}
.counts button.u{background:#fdecea;color:#c62828;border-color:#f5c6c2}.counts button.on{background:#14365d;border-color:#14365d;color:#fff}
.lflist.on>:not([data-k]):not(details.more):not(table):not(.bundle),.lflist.on details.more>:not([data-k]):not(.bundle),
.lflist [data-k][hidden],.lflist .bundle[hidden],.lflist.on .bundle>:not(details),.lflist.on .bundle>details>summary{display:none !important}
@media screen and (max-width:760px){.dsub~main .lfbar{top:52px}}
@media print{.lfbar{display:none}}"""

# Opening a card or tapping its button keeps the filter for the way back (once, within the hour).
# Words match from their start ("red" isn't in "altered"); anything with a digit matches anywhere (part of a VIN).
JS = """<script>(function(){var L=document.querySelector('.lflist'),q=document.getElementById('lfq');if(!L||!q)return;
var N=document.querySelector('.lfn'),was=N?N.innerHTML:'',more=L.querySelector('details.more'),wasOpen=more&&more.open,g='',
items=[].slice.call(L.querySelectorAll('[data-k]')),
piles=[].slice.call(L.querySelectorAll('.bundle')),chips=[].slice.call(document.querySelectorAll('.counts button')),
KEY='lf:'+location.pathname,all=q.dataset.all||'',what=q.dataset.what||'on your list',
drop=/^(stock|number|no|vin|the|a|an|car|find|show|me|at|in|is|where|that|on|with|of|our|my|and|for|need|vehicle)$/;
function words(s){var out=[],run='';s.toLowerCase().replace(/[-.\\/]/g,'').replace(/[^a-z0-9]+/g,' ').split(' ').forEach(function(w){
if(!w)return;if(/^[0-9]$/.test(w)){run+=w;return}if(run){out.push(run);run=''}if(!drop.test(w))out.push(w)});if(run)out.push(run);return out}
function hit(k,w){return /[0-9]/.test(w)?k.indexOf(w)>=0:(' '+k).indexOf(' '+w)>=0}
function run(){var ws=words(q.value),on=ws.length>0||!!g,n=0;items.forEach(function(el){
var ok=(!g||(g=='!'?el.classList.contains('urgent'):el.dataset.g==g))&&ws.every(function(w){return hit(el.dataset.k,w)});
el.hidden=on&&!ok;if(ok)n++});
piles.forEach(function(b){var d=b.querySelector('details');b.hidden=on&&!b.querySelector('[data-k]:not([hidden])');
if(on){if(L.dataset.was!='on')b.dataset.o=d.open?1:'';d.open=true}else if(L.dataset.was=='on')d.open=!!b.dataset.o});L.classList.toggle('on',on);
if(more){if(on)more.open=true;else if(L.dataset.was=='on')more.open=wasOpen}L.dataset.was=on?'on':'';
chips.forEach(function(b){b.classList.toggle('on',b.dataset.g==g);b.setAttribute('aria-pressed',b.dataset.g==g)});
if(N){if(!on)N.innerHTML=was;else{N.textContent='';var b=document.createElement('b');b.textContent=n+' '+what;N.appendChild(b);
if(all&&ws.length){N.appendChild(document.createTextNode(' \\u00b7 '));var a=document.createElement('a');a.href=all+'?q='+encodeURIComponent(q.value.trim());
a.textContent='All cars';N.appendChild(a)}var x=document.createElement('button');x.type='button';x.className='lfx';x.textContent='Clear';
x.onclick=function(){q.value='';g='';run()};N.appendChild(x)}}
return n}
q.addEventListener('input',run);q.addEventListener('search',run);
q.addEventListener('keydown',function(e){if(e.key!='Enter')return;if(!q.form||run()>0&&words(q.value).length){e.preventDefault();q.blur()}});
chips.forEach(function(b){b.onclick=function(){g=g==b.dataset.g?'':b.dataset.g;run()}});
L.addEventListener('click',function(e){if((q.value||g)&&e.target.closest('a,button'))try{sessionStorage.setItem(KEY,JSON.stringify([q.value,g,Date.now()]))}catch(x){}});
try{var s=JSON.parse(sessionStorage.getItem(KEY)||'[]');sessionStorage.removeItem(KEY);
if(s[2]&&Date.now()-s[2]<36e5){q.value=s[0];g=s[1];if(!run()){q.value='';g=''}}}catch(e){}
addEventListener('pageshow',function(e){if(e.persisted)run()});
run()})();</script>"""


def run_label(j: "Jimmy", snap: "Snapshot") -> str:
    """'Run list (43)': how many cars are on the run the run list opens on."""
    from . import auction
    return f"Run list ({len(auction.cars_for(snap, auction.sale_for(j)))})"


def bar(j: "Jimmy", snap: "Snapshot", p: Any, base: str, n: int) -> str:
    """The pinned bar on My list: the Find box (filters this list, Find searches every car) and the Run list button.
    Vendors get only the filter, over their own jobs, whenever they have any (Marc, Dec 22: "every bodys list")."""
    from . import search
    if p.kind != "team":
        if not n:
            return ""
        return (f"<style>{search.BOX_CSS}{CSS}</style><div class=lfbar><div class=srch><input type=search id=lfq "
                "placeholder='Find a car on your list: stock, VIN, model' aria-label='Find a car on your list' "
                "autocomplete=off enterkeyhint=done></div><div class=lfrow><span class=lfn></span></div></div>")
    box = search.box(f"{base}/search").replace("<input type=search ", f"<input type=search id=lfq data-all='{escape(base)}/search' ", 1)
    return (f"<style>{search.BOX_CSS}{CSS}</style><div class=lfbar>{box}<div class=lfrow>"
            f"<span class=lfn>{'Type to filter your list' if n else ''}</span>"
            f"<a class=lfrun href='{escape(base)}/auction'>{escape(run_label(j, snap))}</a></div></div>")


def chips(tasks: list[Any], nu: int) -> str:
    """The counts at the top of the list, as buttons: tap one to see only that kind of work.
    nu: how many need attention, with a pile of the same work counted once (bundles.py)."""
    from collections import Counter
    return ("<div class=counts>" + (f"<button type=button class=u data-g='!'>{nu} need attention</button>" if nu else "")
            + "".join(f"<button type=button data-g='{escape(g, quote=True)}'>{escape(g)}: {n}</button>"
                      for g, n in Counter(t.group for t in tasks).items()) + "</div>")


def table_box(hint: str = "Find on this list: stock, VIN, model") -> str:
    """The filter over a table on its own page (the run list)."""
    from . import search
    return (f"<style>{search.BOX_CSS}{CSS}.lfbar{{position:static;background:none}}</style><div class='lfbar noprint'><div class=srch>"
            f"<input type=search id=lfq data-what='on this run' placeholder='{escape(hint)}' aria-label='{escape(hint)}' autocomplete=off "
            "enterkeyhint=done></div><div class=lfrow><span class=lfn></span></div></div>")
