"""The first-time walkthrough (Marc, Dec 16: "in the platform, I want this to be self-explained to everybody on
onboarding ... so everybody knows how this works").

The first time a person opens Jimmy, a short tour for their role opens over the page: a few cards on what Jimmy does for
them and how to use it, ending with the training video and "What Jimmy does" (overview.py).
* Staff: on their to-do page (/t/<code>).
* Vendors: on their work page (/t/<code>). No dollars, no other vendors, no pay pitch.
* Owners and managers: on the dashboard, whichever page they land on first after signing in.

It pops up by itself only once per person: it's marked seen as soon as it's shown (saved in Jimmy's database, so it
follows them to any phone). It reopens any time from "Show me around" on the to-do page, the Help box and the dashboard Help page (#tour).
Wording rules (Marc): say VIN, no phone numbers, texting is essential, every setting lives in Settings."""
from __future__ import annotations

import re
from html import escape
from typing import TYPE_CHECKING, Any

from fastapi import Request

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

KEY = "tour_done:{kind}:{name}"
START, END = "<!--tour-->", "<!--/tour-->"

# (title, text). The first card says what Jimmy is; the last one is where to get help.
STEPS: dict[str, list[tuple[str, str]]] = {
    "team": [
        ("Welcome to Jimmy", "Jimmy is Glenside's inventory and process manager. He keeps every car moving from purchase "
         "to the Manheim sale, and gives you one short list to work from each day. People decide; Jimmy reminds, records "
         "and ranks."),
        ("This page is your list", "It's yours alone, at a link that never changes. No sign-in, no password: bookmark it or "
         "add it to your home screen. Jimmy texts you this link every morning."),
        ("Number one is always next", "Your list is already in order. Teammates who need you come first, then anything "
         "someone is waiting on. What lands here comes from your roles and locations, like Parts at Salem. Finished? Tap "
         "Done: it disappears and the next one moves up."),
        ("Texting is essential", "Jimmy's texts and your replies keep car locations, dates and jobs up to date. Just reply "
         "in plain words, like done or picked it up. A text about one car opens that car."),
        ("Cars, photos and notes", "The stock number is always the last 6 of the VIN. Search any car at the top of this page. "
         "Take photos straight from your phone, and use the mic button to talk instead of type. Need a teammate? "
         "Ask them at the bottom of your list."),
        ("Need help?", "Open Need help at the bottom of your list, or text Jimmy the word Help and your question. "
         "You can open this tour again from Show me around."),
    ],
    "vendors": [
        ("Welcome to Jimmy", "Jimmy is Glenside Auto Sales' assistant for recon work. He keeps track of every Glenside car "
         "with you or coming your way, tells you what we need next, and passes your answers to the right person."),
        ("This page is your work page", "It shows only the Glenside cars that are yours, the job we need most on top. "
         "No sign-in: keep this link, and please don't share it. Jimmy texts it to you each morning."),
        ("Estimate and before photos first", "When a car reaches you, tap Send estimate: the total, the work and a few "
         "BEFORE photos. No work until Glenside approves it. Found more work? Send it the same way and wait for approval."),
        ("Tap your status", "Car here when it arrives, Working on it once approved, Waiting on something for parts or "
         "anything you need from Glenside. Finished? Add completed photos and tap Done, then send your final invoice."),
        ("Texting is essential", "Jimmy's texts and your replies keep car locations and jobs up to date. Reply in plain "
         "words with the stock number, the last 6 of the VIN: yes, done, or a new date and the reason."),
        ("Questions?", "Ask your Glenside contact. You can open this tour again from Show me around at the bottom of "
         "your page."),
    ],
    "dashboard": [
        ("Welcome to the Jimmy dashboard", "Jimmy keeps every car moving from purchase to the Manheim sale: he chases "
         "vendors, departments and drivers by text, keeps Kintone current, and gives everyone one short list a day. "
         "People decide; Jimmy reminds, records and ranks."),
        ("Cars", "The Recon board shows every off-track car and what's waiting. Cars also has Inventory (every car in one list, sorted your way), the Map and Fix locations. "
         "Pick a location on the board to see only its cars. Find any car with the search box at the top, by stock, "
         "VIN or plain words."),
        ("Office", "Office has the Thursday Auction list, the Register run list for the auction, Not at auction yet, Underwater, Purchase ARB, Sales ARB, CR tracker, CR drops, Carfax & CRs, Invoices, Inbox "
         "and Costs (small costs and receipts). Owners also have Titles."),
        ("Your list and approvals", "Team > My list is your own to-do list, in order. Estimates you approve come in "
         "rounds at 10, 1 and end of day: tap Approve on your list or reply to the text. Team asks shows every open "
         "@ask."),
        ("Reports", "Vendor scorecard, Where the days go, Locations (our locations side by side), and (if you have permission) Ask Jimmy and the Report builder "
         "for questions in plain English."),
        ("Settings", "Every setting lives in Settings: People and their roles by location (each role says what it can and can't do), vendors, Kintone, texting and consent, test mode "
         "and the pilot list, estimate approvals and more. Each card shows whether it's set up."),
        ("Help is always here", "Help answers how-to questions for your role. Help > What Jimmy does lists every feature "
         "in plain words, and you can open this tour again from the Help page."),
    ],
}

CSS = """.tour{position:fixed;inset:0;background:rgba(20,22,26,.62);z-index:9999;display:none;align-items:center;
justify-content:center;padding:16px}.tour.open{display:flex}.tour .tc{background:#fff;color:#1f2328;border-radius:14px;
max-width:460px;width:100%;box-shadow:0 10px 40px rgba(0,0,0,.35);overflow:hidden;font-family:-apple-system,system-ui,
Segoe UI,Roboto,sans-serif}.tour .th{background:#33373d;color:#fff;padding:12px 16px;border-bottom:3px solid #c62828;
display:flex;justify-content:space-between;align-items:center;font-size:13px}.tour .th b{font-size:15px}
.tour .tb{padding:18px 18px 8px}.tour h2{margin:0 0 8px;font-size:20px;text-transform:none;letter-spacing:normal;color:#1f2328;font-weight:700}.tour p{margin:0 0 10px;font-size:16px;
line-height:1.5}.tour .dots{display:flex;gap:6px;justify-content:center;margin:8px 0 4px}.tour .dots i{width:8px;
height:8px;border-radius:50%;background:#d5d8dd}.tour .dots i.on{background:#c62828}.tour .tf{display:flex;gap:8px;
padding:10px 18px 16px;align-items:center}.tour .tf button{min-height:44px;border-radius:8px;font-size:16px;
font-weight:600;padding:0 16px;cursor:pointer;width:auto;margin:0}.tour .nx{background:#c62828;color:#fff;border:0;
margin-left:auto!important}.tour .bk{background:#fff;color:#2b2f36;border:1px solid #c9cdd3}.tour .sk{background:none;
border:0;color:#5b616b;font-weight:500!important;padding:0 4px!important}.tour .links a{display:block;margin:6px 0;
color:#c62828;font-weight:600}.tour .step{display:none}.tour .step.on{display:block}"""

JS = """<script>(function(){var t=document.getElementById('tour');if(!t)return;var s=t.querySelectorAll('.step'),
d=t.querySelectorAll('.dots i'),i=0,sent=false;function show(n){i=Math.max(0,Math.min(s.length-1,n));
s.forEach(function(e,k){e.classList.toggle('on',k===i)});d.forEach(function(e,k){e.classList.toggle('on',k===i)});
t.querySelector('.bk').style.visibility=i?'visible':'hidden';t.querySelector('.nx').textContent=i===s.length-1?'Got it':'Next';
t.querySelector('.cnt').textContent=(i+1)+' of '+s.length}function open(){show(0);t.classList.add('open')}
function close(){t.classList.remove('open');if(!sent&&t.dataset.done){sent=true;try{fetch(t.dataset.done,{method:'POST',
credentials:'same-origin'})}catch(e){}}if(location.hash==='#tour')history.replaceState(null,'',location.pathname+location.search)}
t.querySelector('.nx').onclick=function(){i===s.length-1?close():show(i+1)};t.querySelector('.bk').onclick=function(){show(i-1)};
t.querySelector('.sk').onclick=close;t.addEventListener('click',function(e){if(e.target===t)close()});document.addEventListener('keydown',function(e){if(e.key==='Escape'&&t.classList.contains('open'))close()});
window.addEventListener('hashchange',function(){if(location.hash==='#tour')open()});
if(t.dataset.auto||location.hash==='#tour')open()})();</script>"""


# Vendors who use email instead of texts (Marc, Dec 18): same tour, with email in place of texts.
VENDOR_EMAIL_STEPS: list[tuple[str, str]] = [
    ("Welcome to Jimmy", "Jimmy is Glenside Auto Sales' assistant for recon work. He keeps track of every Glenside car "
     "with you or coming your way, tells you what we need next, and passes your answers to the right person."),
    ("This page is your work page", "It shows only the Glenside cars that are yours, the job we need most on top. "
     "No sign-in: keep this link, and please don't share it. Jimmy emails it to you each morning."),
    ("Estimate and before photos first", "When a car reaches you, tap Send estimate: the total, the work and a few "
     "BEFORE photos. No work until Glenside approves it. Found more work? Send it the same way and wait for approval."),
    ("Tap your status", "Car here when it arrives, Working on it once approved, Waiting on something for parts or "
     "anything you need from Glenside. Finished? Add completed photos and tap Done, then send your final invoice."),
    ("You're set up for email", "Jimmy emails you instead of texting. Check your email during the day and reply in plain "
     "words with the stock number, the last 6 of the VIN: yes, done, or a new date and the reason. Texting is still "
     "recommended: it's faster. Ask your Glenside contact to switch you."),
    ("Questions?", "Ask your Glenside contact. You can open this tour again from Show me around at the bottom of "
     "your page."),
]


def kind_for(p: "Person") -> str:
    return "vendors" if getattr(p, "kind", "") == "vendor" else "team"


def done(j: "Jimmy", kind: str, name: str) -> bool:
    return bool(j.db.get(KEY.format(kind=kind, name=name)))


def mark_done(j: "Jimmy", kind: str, name: str) -> None:
    if not done(j, kind, name):
        j.db.put(KEY.format(kind=kind, name=name), j.now().isoformat())
        j.db.log("tour_done", person=name, actor=name, tour=kind)


def html(j: "Jimmy", kind: str, name: str, done_url: str, mark: bool = True, email: bool = False) -> str:
    """The tour, ready to drop before </body>. It opens by itself until the person has finished or skipped it.
    mark=False (a "View as vendor" preview): never opens by itself and nothing is marked seen."""
    steps = VENDOR_EMAIL_STEPS if (email and kind == "vendors") else STEPS[kind]
    about = "/about/vendors" if kind == "vendors" else ("/dashboard/about" if kind == "dashboard" else "/about")
    video = {"vendors": "/training/vendors-email" if email else "/training/vendors", "team": "/training/team",
             "dashboard": "/training"}[kind]
    last = (f"<div class=links><a href='{video}' target=_blank rel=noopener>&#9654; Watch the short training video</a>"
            f"<a href='{about}'{'' if kind == 'dashboard' else ' target=_blank rel=noopener'}>What Jimmy does: every "
            f"feature in plain words</a></div>")
    cards = "".join(f"<div class='step{' on' if n == 0 else ''}'><h2>{escape(t)}</h2><p>{escape(x)}</p>"
                    + (last if n == len(steps) - 1 else "") + "</div>" for n, (t, x) in enumerate(steps))
    dots = "".join(f"<i{' class=on' if n == 0 else ''}></i>" for n in range(len(steps)))
    # Pops up by itself once per person: it's marked seen the moment it's shown, so moving to another page, closing
    # the tab or tapping outside never brings it back (Marc, Dec 16: it was popping up on every screen).
    auto = ""
    if mark and not done(j, kind, name):
        auto = " data-auto=1"
        mark_done(j, kind, name)
    return (f"{START}<style>{CSS}</style><div id=tour class=tour role=dialog aria-modal=true aria-label='How Jimmy works'"
            f" data-done='{escape(done_url)}'{auto}><div class=tc><div class=th><b>How Jimmy works</b><span class=cnt>"
            f"1 of {len(steps)}</span></div><div class=tb>{cards}<div class=dots>{dots}</div></div><div class=tf>"
            f"<button type=button class=bk style='visibility:hidden'>Back</button><button type=button class=sk>Skip</button>"
            f"<button type=button class=nx>Next</button></div></div></div>{JS}{END}")


def strip(page: str) -> str:
    """Take a to-do page's tour out (the dashboard shows its own)."""
    return re.sub(re.escape(START) + r".*?" + re.escape(END), "", page, flags=re.S)


def again_link(style: str = "text-align:center;font-size:14px") -> str:
    return f"<p style='{style}'><a href='#tour'>Show me around: how Jimmy works</a></p>"


def register(app: Any, j: "Jimmy", who: Any) -> None:
    """POST /t/<code>/tour: the person finished or skipped their tour. who(c) -> Person (404s for a bad link)."""
    from fastapi.responses import Response

    @app.post("/t/{c}/tour", include_in_schema=False)
    def tour_done(c: str) -> Response:
        p = who(c)
        mark_done(j, kind_for(p), p.name)
        return Response(status_code=204)


def register_dashboard(app: Any, j: "Jimmy", need: Any) -> None:
    """POST /dashboard/tour: an owner or manager finished or skipped the dashboard tour."""
    from fastapi.responses import Response

    @app.post("/dashboard/tour", include_in_schema=False)
    def dash_tour_done(req: Request) -> Response:
        _, u = need(req)
        mark_done(j, "dashboard", u.name)
        return Response(status_code=204)
