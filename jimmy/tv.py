"""TV recon board (Marc, Dec 16: "a public recon board view for a large TV that the owners have.
Whatever is the most important. It could be sharable without a login." Then: "Put that in settings").

One full-screen page for the TV in the owners' area: https://<jimmy>/tv/<secret>.
  * No sign-in: the secret in the link is the key. Owners turn the link on, make a new one
    (the old one stops working at once) or turn it off, on Settings > TV recon board.
  * Off until an owner turns it on.
  * Readable from across the room: big type sized to the screen, dark background, fits one
    1080p or 4K screen with no scrolling. Every list shows its top few and "+N more".
  * Refreshes itself every minute without a flash. If Jimmy can't be reached it keeps the last
    numbers and says how old they are. If the link is turned off the screen says so.
  * Shows: the headline numbers (cars in recon, off track, the next sale's run, not at the auction yet, cars that need a CR, vendors waiting on us,
    days in stock, days purchase to sale), then four boxes: off track, this Friday's run,
    vendors waiting on us, top priorities right now.

Because anyone with the link can see it, the TV shows no dollar amounts unless an owner turns
"Show dollar totals" on (then only totals: holding cost and cost per day, never a car's price,
MMR or an estimate). No VINs, phone numbers, emails, prices, MMRs or customer names, ever, and no links into
Jimmy: nothing on it can be clicked or changed. Search engines are told not to index it.
"""
from __future__ import annotations

import hmac
import re
import secrets
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING

from .models import IN_STOCK, PENDING, Car, Snapshot

if TYPE_CHECKING:
    from .engine import Jimmy

TOKEN = "setting:tv_token"
MONEY = "setting:tv_money"
REFRESH_SECONDS = 60
ROWS = 8  # most rows per box; the page hides the ones that don't fit the screen and counts them in "+N more"
MONEY_RE = re.compile(r"\s*\(?-?\$\s?[\d,]+(?:\.\d+)?(?:\s?[kK])?\)?")


# ---- the secret link -------------------------------------------------------------------------
def token(j: "Jimmy") -> str:
    return (j.db.get(TOKEN) or "").strip()


def is_on(j: "Jimmy") -> bool:
    return bool(token(j))


def money_on(j: "Jimmy") -> bool:
    return (j.db.get(MONEY) or "") == "1"


def link(j: "Jimmy") -> str:
    t = token(j)
    return f"{j.cfg.public_base_url.rstrip('/')}/tv/{t}" if t else ""


def matches(j: "Jimmy", given: str) -> bool:
    t = token(j)
    return bool(t) and hmac.compare_digest(t.encode(), (given or "").encode())


def new_link(j: "Jimmy", who: str) -> str:
    """Turn the TV link on, or replace it (the old link stops working at once)."""
    was = is_on(j)
    j.db.put(TOKEN, secrets.token_urlsafe(18))
    j.db.log("tv_link_new" if was else "tv_link_on", person=who, actor=who)
    return ("New TV link made. The old one stopped working: open the new one on the TV." if was
            else "The TV board is on. Open the link below on the TV.")


def turn_off(j: "Jimmy", who: str) -> str:
    j.db.put(TOKEN, "")
    j.db.log("tv_link_off", person=who, actor=who)
    return "The TV board is off. Its link no longer works."


def set_money(j: "Jimmy", on: bool, who: str) -> str:
    j.db.put(MONEY, "1" if on else "0")
    j.db.log("tv_money", person=who, actor=who, on=on)
    return "The TV now shows dollar totals." if on else "The TV no longer shows any dollar amounts."


# ---- what the TV shows -----------------------------------------------------------------------
def _car(c: Car) -> str:
    what = " ".join(x for x in (c.year, c.make, c.model) if x)
    return f"<b>{escape(c.stock)}</b> <span class=dim>{escape(what)}</span>"


def _more(n: int) -> str:
    return f"<p class=more data-n={max(n, 0)}>{f'+{n} more' if n > 0 else ''}</p>"


def _box(title: str, count: str, body: str, tone: str = "") -> str:
    return (f"<section class='box {tone}'><h2>{escape(title)}<span class=cnt>{count}</span></h2>{body}</section>")


def _tile(n: str, label: str, sub: str = "", tone: str = "") -> str:
    return f"<div class='tile {tone}'><b>{n}</b><span>{label}</span><small>{sub}</small></div>"


def _empty(words: str) -> str:
    return f"<p class=ok>&#10003; {escape(words)}</p>"


def _no_money(s: str) -> str:
    return re.sub(r"\s{2,}", " ", MONEY_RE.sub("", s)).strip(" ·:-")


def _plain(title: str, car: Car | None) -> str:
    """A task's title for the TV: the car is in its own column, and no VIN ever shows."""
    t = re.sub(r",?\s*VIN\s*\.*\s*\w+", "", title)
    if car is not None and car.stock:
        t = re.sub(rf",?\s*stock\s*{re.escape(car.stock)}\b", "", t)
        if car.year:  # shorter line: the year is on the other boxes
            t = t.replace(f"{car.year} {car.make}", car.make or "")
    return re.sub(r"\s{2,}", " ", t).strip(" ,")


def data(j: "Jimmy", snap: Snapshot) -> dict:
    """Everything the TV shows, as plain numbers and rows (also used by the tests)."""
    from . import auction, crtrack, jobstatus, notthere, owner, priority
    today = j.today()
    live = [c for c in snap.cars if c.status in (IN_STOCK, PENDING)]
    recon = [c for c in live if c.status == IN_STOCK]
    off = sorted([c for c in recon if c.off_track == "Yes"], key=lambda c: (-(c.days_behind or 0), c.stock))
    sale = auction.sale_for(j)
    run = auction.cars_for(snap, sale)
    waiting = jobstatus.waiting_on_us(j, snap)
    try:
        # one line per job: the person covering for someone shows the same item, so it's left out here
        prios = [(w, t) for w, t in priority.everyone(j, snap, limit=ROWS * 4) if not t.group.startswith("Covering for")]
    except Exception:  # noqa: BLE001  (the TV never goes blank over one list)
        prios = []
    try:
        gone = owner.gone_cars(j, snap)
        d30 = owner.days_to_sale(gone, today - timedelta(days=30), today)
    except Exception:  # noqa: BLE001
        d30 = None
    goal = owner.GOAL_DAYS
    for r in owner.goals(j):
        g = owner._g(r, "goal").lower()
        if "sale" in g and "day" in g:
            try:
                goal = float(str(owner._g(r, "target")).split()[0])
            except ValueError:
                pass
    ages = [(today - c.purchase_date).days for c in recon if c.purchase_date]
    hold = owner.holding(j, live)
    from . import boardcols
    risk = sum(1 for c in recon if c.off_track != "Yes" and boardcols.status(j, c)[0] != boardcols.ON)
    return {"recon": recon, "risk": risk, "pending": len(live) - len(recon), "off": off,
            "no_date": sum(1 for c in recon if not c.target_sale),
            "sale": sale, "cutoff": j.cutoff_for(sale), "run": run,
            "ready": [c for c in run if auction.ready(c)], "not_ready": [c for c in run if not auction.ready(c)],
            "at": notthere.split(j, snap, sale),  # due at the auction, and not there yet (Marc, Dec 22)
            "cr": crtrack.for_sale(j, snap, sale),  # on this sale's run and still need a CR (Marc, Dec 22)
            "waiting": waiting, "prios": prios[:ROWS], "n_prios": len(prios), "d30": d30, "goal": goal,
            "avg_age": (sum(ages) / len(ages)) if ages else None,
            "hold_total": sum(x[2] for x in hold), "per_day": len(live) * owner.day_cost(j)}


def body(j: "Jimmy", snap: Snapshot) -> str:
    """The part of the page that refreshes every minute."""
    from . import approvalwait, owner, priority, salecal, todo
    d = data(j, snap)
    money = money_on(j)
    sale, run, ready = d["sale"], d["run"], d["ready"]
    n_off, n_wait = len(d["off"]), len(d["waiting"])
    longest = d["waiting"][0][3] if d["waiting"] else 0.0
    nudge = j.cfg.manager_nudge_hours
    n_due, n_away, day = len(d["at"]["due"]), len(d["at"]["away"]), salecal.short(sale, j)  # the date only (Marc, Dec 22)
    tiles = [
        _tile(str(len(d["recon"])), "cars in recon", f"{d['pending']} pending sale" if d["pending"] else "&nbsp;"),
        _tile(str(n_off), "off track", f"{d['risk']} more at risk" if d["risk"] else
              (f"{d['no_date']} with no run date" if d["no_date"] else "none at risk"),
              "bad" if n_off else ("warn" if d["risk"] else "good")),
        _tile(f"{len(ready)}<i>/{len(run)}</i>", f"ready {day}",
              f"done by {d['cutoff']:%a} 6 PM" if run else "no cars set for this sale",
              "good" if run and len(ready) == len(run) else ("warn" if run else "")),
        _tile(str(n_away), "not at auction yet", f"{n_due} due for {day}" if n_due else "no cars due",
              ("warn" if n_away else "good") if n_due else ""),
        _tile(str(d["cr"]["todo"]), "need a CR", f"for {day}" if d["cr"]["on"] else "no cars due",
              ("warn" if d["cr"]["todo"] else "good") if d["cr"]["on"] else ""),
        _tile(str(n_wait), "waiting on us",
              f"longest {approvalwait.fmt_hours(longest)}" if n_wait else "no vendor waiting",
              "bad" if n_wait and longest >= nudge else ("warn" if n_wait else "good")),
        _tile(f"{d['avg_age']:.0f}" if d["avg_age"] is not None else "-", "days in stock", "average in recon"),
        _tile(f"{d['d30']:.1f}" if d["d30"] is not None else "-", "days to sale (30d)",
              f"goal {d['goal']:g} days",
              ("good" if d["d30"] <= d["goal"] else "warn") if d["d30"] is not None else ""),
    ]
    if money:
        tiles.append(_tile(owner._money(d["per_day"]), "cost per day",
                           f"{owner._money(d['hold_total'])} held so far"))

    # off track
    from . import boardcols as B

    def sitting(c: Car) -> str:  # days in step / days in stock pills (Marc, Dec 16)
        ds, dk = B.days_in_step(j, c), B.days_in_stock(j, c)
        tone = {"red": " bad", "yel": " amb"}
        return (f"<td class='n{tone.get(B.step_tone(j, c), '')}'>{'' if ds is None else f'{ds}<small>d</small>'}</td>"
                f"<td class='n{tone.get(B.stock_tone(dk), '')}'>{'' if dk is None else f'{dk}<small>d</small>'}</td>")
    rows = "".join(f"<tr><td>{_car(c)}</td><td class='n bad'>{c.days_behind or ''}<small>{'d' if c.days_behind else ''}</small></td>"
                   f"<td class=why>{escape(_no_money(c.off_track_reason or '') if not money else c.off_track_reason or '')}</td>"
                   f"{sitting(c)}</tr>"
                   for c in d["off"][:ROWS])
    off_box = _box("Off track", str(n_off),
                   (f"<table><col style='width:32%'><col style='width:10%'><col><col style='width:10%'><col style='width:10%'>"
                    f"<tr><th>Car</th><th class=n>Late</th><th>Why</th><th class=n>Step</th><th class=n>Stock</th></tr>"
                    f"{rows}</table>{_more(n_off - ROWS)}"
                    if rows else _empty("Every car is on track")), "red" if n_off else "")

    # this Friday's run
    pct = round(100 * len(ready) / len(run)) if run else 0
    nr = d["not_ready"]
    nr_rows = "".join(f"<tr><td>{_car(c)}</td><td class=why>{escape(owner.stage(c))}</td></tr>" for c in nr[:ROWS])
    run_box = _box(f"{day} auction", f"{len(ready)}/{len(run)} ready",
                   f"<div class=bar><i style='width:{pct}%'></i></div>"
                   + (f"<table><col style='width:56%'><col><tr><th>Not ready yet</th><th>Still to do</th></tr>{nr_rows}</table>"
                      f"{_more(len(nr) - ROWS)}"
                      if nr_rows else (_empty("Every car for this sale is ready") if run else
                                       "<p class=dim>No cars set for this sale yet.</p>")))

    # vendors waiting on us
    w_rows = "".join(
        f"<tr><td>{_car(c)}</td><td>{escape(s.vendor)}: <span class=dim>{escape(_no_money(st.note or '') if not money else st.note or '') or escape(s.type)}</span></td>"
        f"<td class='n{' bad' if h >= nudge else ''}'>{approvalwait.fmt_hours(h)}</td></tr>"
        for c, s, st, h in d["waiting"][:ROWS])
    wait_box = _box("Vendors waiting on us", str(n_wait),
                    (f"<table><col style='width:34%'><col><col style='width:15%'><tr><th>Car</th><th>Vendor: waiting for</th>"
                     f"<th class=n>Work hrs</th></tr>{w_rows}</table>"
                     f"{_more(n_wait - ROWS)}" if w_rows else _empty("No vendor is waiting on Glenside")),
                    "red" if n_wait and longest >= nudge else "")

    # top priorities
    p_rows = []
    for i, (who, t) in enumerate(d["prios"], 1):
        car = todo._task_car(j, snap, t)
        what = _plain(priority.action_line(t), car)
        what = what if money else _no_money(what)
        p_rows.append(f"<tr><td class=n>{i}</td><td><b>{escape(who.split()[0] if who else '')}</b></td>"
                      f"<td>{escape(what)}</td><td>{('<b>' + escape(car.stock) + '</b>') if car is not None else ''}</td></tr>")
    prio_box = _box("Top priorities right now", "",
                    (f"<table><col style='width:5%'><col style='width:13%'><col><col style='width:10%'><tr><th class=n>#</th>"
                     f"<th>Who</th><th>What</th><th>Car</th></tr>{''.join(p_rows)}</table>{_more(d['n_prios'] - ROWS)}"
                     if p_rows else _empty("Nothing urgent on anyone's list")))

    from .util import fmt_time
    return (f"<div class='tiles n{len(tiles)}'>{''.join(tiles)}</div><div class=grid>{off_box}{run_box}{wait_box}{prio_box}</div>"
            f"<p class=foot>Updated {fmt_time(j.cfg, j.now(), '%-I:%M %p')} · refreshes every minute · "
            f"Jimmy · Glenside Auto Sales · Since 1949!</p>")


CSS = """*{box-sizing:border-box}html{font-size:1.05vw;font-size:clamp(9px,min(1.05vw,1.87vh),48px);background:#16181c}
body{margin:0;font-family:-apple-system,'Segoe UI',system-ui,sans-serif;color:#f1f2f4;background:#16181c;
height:100vh;overflow:hidden;cursor:none;padding:1.4rem 1.8rem 1rem;display:flex;flex-direction:column}
main{flex:1;min-height:0;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:1.2rem;margin-bottom:1.1rem}
header img{width:3.6rem;height:3.6rem;border-radius:50%;object-fit:cover;border:.15rem solid #c62828}
header h1{margin:0;font-size:2.3rem;letter-spacing:.01em}header .sub{color:#9aa1ab;font-size:1.2rem}
header .clock{margin-left:auto;text-align:right;font-size:2.3rem;font-weight:700;font-variant-numeric:tabular-nums}
header .clock small{display:block;font-size:1.1rem;color:#9aa1ab;font-weight:500}
.stale{display:none;background:#5c1a1a;color:#fff;border-radius:.6rem;padding:.4rem .9rem;font-size:1.1rem;margin-left:1rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));gap:.9rem;margin-bottom:1rem;flex:none}
.tiles.n6{grid-template-columns:repeat(6,minmax(0,1fr))}.tiles.n7{grid-template-columns:repeat(7,minmax(0,1fr))}
.tiles.n8{grid-template-columns:repeat(8,minmax(0,1fr));gap:.7rem}
.n7 .tile,.n8 .tile{padding:.9rem .8rem}.n7 .tile span{font-size:1.15rem}.n8 .tile span{font-size:1.02rem}.n8 .tile small{font-size:.92rem}
.tiles.n9{grid-template-columns:repeat(9,minmax(0,1fr));gap:.6rem}.n9 .tile{padding:.9rem .6rem}.n9 .tile span{font-size:.95rem}.n9 .tile small{font-size:.85rem}
.tile{background:#24272d;border-radius:1rem;padding:.9rem 1.2rem;border-top:.35rem solid #3a3f47;min-width:0;overflow:hidden}
.tile b{display:block;font-size:3.6rem;line-height:3.8rem;height:3.8rem;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden}
.box,.grid{min-width:0}header{flex:none}.foot{flex:none}.tile b i{font-style:normal;color:#9aa1ab;font-size:2.4rem}
.tile span{display:block;font-size:1.3rem;font-weight:600;margin-top:.2rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile small{display:block;color:#9aa1ab;font-size:1.05rem;margin-top:.2rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile.bad{border-top-color:#e53935}.tile.bad b{color:#ff6b66}.tile.warn{border-top-color:#f5a623}.tile.good{border-top-color:#43a047}
.grid{flex:1;min-height:0;display:grid;grid-template-columns:1fr 1fr;grid-template-rows:1fr 1fr;gap:1rem}
.box{background:#24272d;border-radius:1rem;padding:.9rem 1.2rem;overflow:hidden;min-height:0}
.box.red{box-shadow:inset .35rem 0 0 #e53935}
.box h2{margin:0 0 .5rem;font-size:1.55rem;display:flex;align-items:baseline;gap:.8rem}
.box h2 .cnt{margin-left:auto;font-size:1.55rem;color:#c9cdd3;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:1.3rem;table-layout:fixed}th{text-align:left;color:#9aa1ab;font-weight:600;font-size:.9rem;overflow:hidden;text-overflow:clip;
text-transform:uppercase;letter-spacing:.05em;padding:.2rem .4rem}td{padding:.38rem .4rem;border-top:1px solid #33373e;vertical-align:top;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}td small{font-size:.8em;color:#9aa1ab}
.amb{color:#ffcf66;font-weight:700}
.dim{color:#9aa1ab}.why{color:#d5d8dd}.bad{color:#ff6b66;font-weight:700}
.ok{color:#81c784;font-size:1.5rem;font-weight:600;margin:1.2rem 0}.more{color:#9aa1ab;margin:.15rem .4rem 0;font-size:1.05rem;line-height:1.2}
.bar{height:.75rem;background:#3a3f47;border-radius:.4rem;margin:.1rem 0 .6rem}.bar i{display:block;height:100%;border-radius:.4rem;background:#43a047}
.foot{color:#6b717b;font-size:1rem;margin:.7rem 0 0;text-align:right}
#fs{position:fixed;right:1rem;bottom:1rem;background:#c62828;color:#fff;border:0;border-radius:.6rem;padding:.6rem 1rem;
font-size:1.1rem;cursor:pointer}body.idle #fs{display:none}
.off{display:flex;flex-direction:column;align-items:center;justify-content:center;height:80vh;text-align:center}
.off h1{font-size:3rem;margin:0 0 1rem}.off p{font-size:1.5rem;color:#9aa1ab}
@media (max-aspect-ratio:4/3){body{height:auto;overflow:auto;cursor:auto}.grid{grid-template-columns:1fr;grid-template-rows:none}
.tiles.n6,.tiles.n7,.tiles.n8,.tiles.n9{grid-template-columns:repeat(auto-fit,minmax(9rem,1fr))}}"""

JS = """<script>(function(){
var tz=document.body.dataset.tz,last=Date.now();
function tick(){var d=new Date(),o={timeZone:tz};
document.getElementById('clk').firstChild.nodeValue=d.toLocaleTimeString('en-US',Object.assign({hour:'numeric',minute:'2-digit'},o));
document.getElementById('day').textContent=d.toLocaleDateString('en-US',Object.assign({weekday:'long',month:'long',day:'numeric'},o));
var m=Math.round((Date.now()-last)/60000),s=document.getElementById('stale');
if(m>=3){s.style.display='inline-block';s.textContent='Not updated for '+m+' min: checking again'}else s.style.display='none'}
// fit (Marc's TV, Dec 16: tiles overlapped): 1) shrink the whole page until the header, numbers and
// footer fit the screen, 2) shrink any big number that's wider than its tile, 3) hide rows that don't
// fit their box and count them in "+N more". Works on any TV or browser size.
var H=document.documentElement,tall=matchMedia('(max-aspect-ratio:4/3)');
function fitPage(){H.style.fontSize='';if(tall.matches)return;var f=parseFloat(getComputedStyle(H).fontSize),i=0,
g=document.querySelector('.grid'),ft=document.querySelector('.foot');
function over(){return !g||!ft||ft.getBoundingClientRect().bottom>innerHeight-2||g.getBoundingClientRect().height<innerHeight*.32||
H.scrollWidth>innerWidth+1}
while(i++<30&&over()&&f>7){f*=.95;H.style.fontSize=f+'px'}}
function fitNums(){document.querySelectorAll('.tile b').forEach(function(b){b.style.fontSize='';var s=parseFloat(getComputedStyle(b).fontSize),i=0;
while(i++<30&&b.scrollWidth>b.clientWidth+1&&s>8){s*=.92;b.style.fontSize=s+'px'}})}
function fit(){fitPage();fitNums();fitRows()}
function fitRows(){document.querySelectorAll('.box').forEach(function(b){var m=b.querySelector('.more');if(!m)return;
var rows=[].slice.call(b.querySelectorAll('tr')).slice(1),n=+m.dataset.n||0;rows.forEach(function(r){r.style.display=''});
m.textContent=n?'+'+n+' more':'+0';var lim=b.getBoundingClientRect().bottom-8,i=rows.length-1;
while(i>0&&m.getBoundingClientRect().bottom>lim){rows[i].style.display='none';n++;i--;m.textContent='+'+n+' more'}
if(!n)m.textContent=''})}
function load(){fetch(location.pathname+'?part=1',{cache:'no-store'}).then(function(r){
if(r.status===404){document.getElementById('tv').innerHTML="<div class=off><h1>This TV link was turned off</h1><p>An owner can make a new one in Jimmy: Settings, TV recon board.</p></div>";return}
if(!r.ok)throw 0;return r.text().then(function(t){if(t.indexOf("class='tiles")<0)throw 0;document.getElementById('tv').innerHTML=t;last=Date.now();fit();tick()})
}).catch(function(){tick()})}
tick();fit();addEventListener('load',fit);addEventListener('resize',fit);setInterval(tick,15000);setInterval(load,REFRESH*1000);
setTimeout(function(){location.reload()},6*3600*1000);
var t;function wake(){document.body.classList.remove('idle');document.body.style.cursor='auto';clearTimeout(t);
t=setTimeout(function(){document.body.classList.add('idle');document.body.style.cursor='none'},4000)}
document.addEventListener('mousemove',wake);wake();
var b=document.getElementById('fs');if(!document.documentElement.requestFullscreen)b.remove();else b.onclick=function(){document.documentElement.requestFullscreen()};
})();</script>"""


def page(j: "Jimmy", snap: Snapshot) -> str:
    from .util import AVATAR_PATH
    tz = getattr(j.cfg.tz, "key", "America/New_York")
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=robots content='noindex,nofollow'><meta name=referrer content=no-referrer>"
            f"<meta http-equiv=refresh content='{REFRESH_SECONDS * 15}'>"  # backup if the page's script stops
            f"<title>Jimmy: recon board</title><style>{CSS}</style></head>"
            f"<body data-tz='{escape(tz, quote=True)}'><header><img src='{AVATAR_PATH}' alt=''><div><h1>Recon board</h1>"
            f"<div class=sub>Glenside Auto Sales<span id=stale class=stale></span></div></div>"
            f"<div class=clock id=clk> <small id=day></small></div></header>"
            f"<main id=tv>{body(j, snap)}</main><button id=fs type=button>Full screen</button>"
            + JS.replace("REFRESH", str(REFRESH_SECONDS)) + "</body></html>")


# ---- Settings > TV recon board (owners) ------------------------------------------------------
def settings_card(j: "Jimmy") -> str:
    url = link(j)
    form = "<form method=post action='/dashboard/owner' style='display:inline-block;margin:4px 8px 4px 0'{w}>" \
           "<input type=hidden name=action value={a}><button class={c}>{t}</button></form>"
    if url:
        shown = escape(url, quote=True).replace("://", ":&#47;&#47;", 1).replace("/", "&#47;")  # adapt() leaves it whole
        state = (f"<p><b style='color:#1b5e20'>On.</b> Anyone with this link sees the board, no sign-in. Open it on the TV's "
                 f"browser and press Full screen.</p><p><code style='word-break:break-all'>{shown}</code></p>"
                 f"<p><a href='{shown}' target=_blank rel=noopener style='display:inline-block;background:#c62828;color:#fff;"
                 f"border-radius:8px;padding:6px 12px;font-weight:600;text-decoration:none;margin-right:8px'>View</a>"
                 f"<button type=button class=sec data-url='{shown}' onclick=\"navigator.clipboard.writeText(this.dataset.url)"
                 f".then(()=>{{this.textContent='Copied'}})\">Copy</button></p>"
                 + form.format(w=" onsubmit=\"return confirm('Make a new TV link? The old one stops working right away, "
                               "so the TV needs the new one.')\"", a="tv_new", c="sec", t="New link")
                 + form.format(w=" onsubmit=\"return confirm('Turn the TV board off? Its link stops working right away.')\"",
                               a="tv_off", c="sec", t="Turn off"))
    else:
        state = ("<p><b>Off.</b> No TV link works right now.</p>"
                 + form.format(w="", a="tv_on", c="btn", t="Turn on and make a link"))
    m = money_on(j)
    money = (f"<form method=post action='/dashboard/owner' style='margin-top:12px'><input type=hidden name=action value=tv_money>"
             f"<label style='display:flex;gap:8px;align-items:flex-start'><input type=checkbox name=on value=1{' checked' if m else ''} "
             f"onchange='this.form.submit()' style='width:auto;margin-top:3px'><span><b>Show dollar totals</b><br><small class=muted>"
             f"Off: no dollar amount anywhere on the TV. On: adds the cost per day of cars waiting and holding cost so far "
             f"(totals only; never a car's price, MMR or an estimate).</small></span></label>"
             f"<noscript><button class=sec>Save</button></noscript></form>")
    return (f"<div class=card id=tv><h3 style='margin-top:0'>TV recon board</h3><p class=muted>A full-screen board for the TV "
            f"in the owners' area: off-track cars, this Friday's auction, vendors waiting on us, top priorities and the "
            f"headline numbers. It updates itself every minute. Nothing on it can be clicked or changed, and it never "
            f"shows VINs, phone numbers, prices or MMRs. If the link gets out, press New link.</p>{state}{money}</div>")


def save(j: "Jimmy", action: str, form: dict, who: str) -> str:
    if action in ("tv_on", "tv_new"):
        return new_link(j, who)
    if action == "tv_off":
        return turn_off(j, who)
    if action == "tv_money":
        return set_money(j, form.get("on") == "1", who)
    return ""
