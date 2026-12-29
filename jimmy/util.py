from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from .config import Config


def norm_phone(p: str | None) -> str:
    """Return +1XXXXXXXXXX for US numbers, '' if not a phone."""
    if not p:
        return ""
    digits = re.sub(r"\D", "", p)
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return ""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def local(cfg: Config, ts: datetime) -> datetime:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(cfg.tz)


def fmt_time(cfg: Config, ts: datetime | None, fmt: str = "%a %-m/%-d %-I:%M %p") -> str:
    """Any time shown to a person, in Glenside's time zone (Eastern). Jimmy stores UTC."""
    return local(cfg, ts).strftime(fmt) if ts else ""


def in_business_hours(cfg: Config, ts: datetime) -> bool:
    lt = local(cfg, ts)
    return lt.weekday() in cfg.work_days and cfg.hours_start <= lt.hour < cfg.hours_end(lt.weekday())


def is_business_day(cfg: Config, d: date) -> bool:
    return d.weekday() in cfg.work_days


def add_business_days(cfg: Config, d: date, n: int) -> date:
    step = 1 if n >= 0 else -1
    left = abs(n)
    while left:
        d = d + timedelta(days=step)
        if is_business_day(cfg, d):
            left -= 1
    return d


def business_days_between(cfg: Config, a: date, b: date) -> int:
    """Business days after a up to and including b (b > a). Negative if b < a."""
    if b == a:
        return 0
    sign = 1 if b > a else -1
    lo, hi = (a, b) if b > a else (b, a)
    n = 0
    d = lo
    while d < hi:
        d += timedelta(days=1)
        if is_business_day(cfg, d):
            n += 1
    return sign * n


def business_hours_between(cfg: Config, start: datetime, end: datetime) -> float:
    """Hours inside business hours between two instants (so a Friday evening
    text doesn't count over the weekend)."""
    if end <= start:
        return 0.0
    s, e = local(cfg, start), local(cfg, end)
    total = 0.0
    day = s.date()
    while day <= e.date():
        if is_business_day(cfg, day):
            open_ = datetime(day.year, day.month, day.day, cfg.hours_start, tzinfo=cfg.tz)
            close = datetime(day.year, day.month, day.day, cfg.hours_end(day.weekday()), tzinfo=cfg.tz)
            lo, hi = max(open_, s), min(close, e)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += timedelta(days=1)
    return total


def fmt_date(d: date | None) -> str:
    if not d:
        return "?"
    return f"{d.strftime('%a')} {d.month}/{d.day}"


def next_friday_on_or_after(d: date) -> date:
    return d + timedelta(days=(4 - d.weekday()) % 7)


# Jimmy's picture on every page header. One file, easy to swap: replace
# jimmy/static/jimmy.jpg (square works best) and redeploy.
AVATAR_PATH = "/jimmy.jpg"
AVATAR = (f"<img src='{AVATAR_PATH}' alt='Jimmy' style='width:42px;height:42px;border-radius:50%;object-fit:cover;"
          "float:left;margin:0 10px 0 0;border:2px solid #fff'>")


# Speech to text (Marc, Dec 10): a mic button beside every text box on Jimmy's
# pages. Tap it, talk, and the words go in the box. Uses the browser's own
# speech recognition (Chrome, Edge, Safari on iPhone/Mac); where a browser has
# none, no button is shown and the phone keyboard's mic key still works.
SPEECH_JS = """<style>.mic{border:1px solid #14365d;background:#fff;color:#14365d;border-radius:50%;width:38px;
height:38px;min-width:38px;padding:0;margin:3px 0 3px 6px;font-size:18px;line-height:36px;cursor:pointer}
.mic.on{background:#c62828;border-color:#c62828;color:#fff;animation:micp 1s infinite}
@keyframes micp{50%{opacity:.6}}.microw{display:flex;align-items:center}.microw>input,.microw>textarea{flex:1}</style>
<script>(function(){var SR=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SR)return;
var live=null;function add(el){if(el.dataset.mic||el.readOnly||el.disabled)return;el.dataset.mic=1;
var t=(el.getAttribute('type')||'text').toLowerCase();if(el.tagName=='INPUT'&&['text','search','number','tel','email','url'].indexOf(t)<0)return;
var num=t=='number'||['decimal','numeric'].indexOf(el.getAttribute('inputmode'))>=0;
var row=document.createElement('div');row.className='microw';el.parentNode.insertBefore(row,el);row.appendChild(el);
var b=document.createElement('button');b.type='button';b.className='mic';b.title='Speak';b.setAttribute('aria-label','Speak');
b.textContent='\\uD83C\\uDFA4';row.appendChild(b);
b.onclick=function(){if(live){live.stop();return}var r=new SR();r.lang='en-US';r.interimResults=false;r.maxAlternatives=1;
var before=el.value;r.onresult=function(e){var s=e.results[0][0].transcript.trim();
if(num){s=s.replace(/,/g,'').replace(/[^0-9.]/g,'');el.value=s}else{el.value=before?before+' '+s:s}
el.dispatchEvent(new Event('input',{bubbles:true}))};
r.onend=function(){b.classList.remove('on');live=null};r.onerror=r.onend;live=r;b.classList.add('on');r.start()}}
function scan(){document.querySelectorAll('input,textarea').forEach(add)}
if(document.readyState=='loading')document.addEventListener('DOMContentLoaded',scan);else scan();document.addEventListener('jimmy:added',scan)})();</script>"""


# Bottom of every page (Marc, Dec 10).
FOOTER = ("<footer style='text-align:center;color:#14365d;font-weight:600;font-size:14px;padding:18px 0 28px'>"
          "Glenside Auto Sales · Since 1949!</footer>")


# Marc, Dec 17: vendors see plain words, not Glenside's internal step names
STEP_WORDS = {"BodyShop": "Body work", "Body": "Body work", "Mech": "Mechanical", "PDR": "Dent repair",
              "Recon": "Reconditioning", "Transport": "Transport", "Detail": "Detail", "Glass": "Glass", "Wheels": "Wheels"}


def step_name(t: str) -> str:
    """'BodyShop' -> 'Body work'; any other CamelCase name is split ('SeatRepair' -> 'Seat repair')."""
    t = (t or "").strip()
    if t in STEP_WORDS:
        return STEP_WORDS[t]
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t).split()
    return " ".join([words[0]] + [w if w.isupper() else w.lower() for w in words[1:]]) if words else t
