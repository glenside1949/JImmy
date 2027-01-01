"""Owner and manager web dashboard (Marc, Dec 11): one address to go to and
sign in, https://<jimmy>/dashboard, instead of only per-person secret links.

Sign in
* Type your email. If it belongs to an Owner or Manager on the Team tab
  (Active), or is listed in JIMMY_OWNER_EMAILS (Render), Jimmy emails a
  6-digit code through Postmark, plus a one-tap sign-in link. No passwords.
* The code works once, for 15 minutes, 5 tries. At most 5 codes per email
  per hour. The page says the same thing whether or not the email is allowed,
  so nobody can fish for who works here.
* The device stays signed in for 30 days (a signed cookie). Access is checked
  again on every page, so taking someone off the Team tab (or changing their
  role to Staff) locks them out at once. Owners can sign everyone out.
* Roles are managed in Jimmy on Settings > People (owners only). JIMMY_OWNER_EMAILS
  is only a fallback: an email there signs in as Owner before it's on People, or as
  break-glass when nobody on People is an Owner with an email.

What's in it
One nav bar tying together the pages that already exist: the recon board
(overview: off track, top priorities, overdue asks, who's covering), find a
car (car pages open with manager edit controls), the inventory map, the vendor
scorecard, people and roles, who's covering, the Thursday auction list, team
asks, and the signed-in person's own list when they're on the Team tab.
Owners also get Owner settings: who can sign in, everyone's page links (with
a "new link" button when one leaks), the sign-in and edit log, and "sign out
every device".

Every sign-in, code, sign-out, page view and edit is logged in the events
table (kinds starting with dash_), with the person, email, IP and browser.

The pages themselves are the same code as the private links; this module
signs the person in, renders each page as them, points its links at
/dashboard/... and adds the nav bar.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .models import Person, Snapshot
from .util import AVATAR, AVATAR_PATH, FOOTER, fmt_date, fmt_time, local

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool

if TYPE_CHECKING:
    from .engine import Jimmy

COOKIE = "jimmy_dash"
REMEMBER_DAYS = 30
CODE_MINUTES = 15
CODE_TRIES = 5
CODES_PER_HOUR = 5
ROLES = ("owner", "manager", "billing")  # who may sign in (jimmy/roles.py SIGN_IN)
# Billing (Marc, Dec 17): sees everything, edits only costs and notes. POSTs a Billing person may make:
BILLING_POSTS = ("/dashboard/login", "/dashboard/login/verify", "/dashboard/logout", "/dashboard/ask", "/dashboard/help",
                 "/dashboard/act", "/dashboard/asks", "/dashboard/locations/fix", "/dashboard/tofinish",
                 "/dashboard/inventory", "/dashboard/inventory/add",  # saved views (inventory.py), a new car (addcar.py)
                 "/dashboard/auction/missing")  # anyone may fix a car's location
BILLING_POST_PREFIXES = ("/dashboard/costs", "/dashboard/ask/", "/dashboard/bills", "/dashboard/statements",
                         "/dashboard/emails", "/dashboard/dealjacket", "/dashboard/manheim", "/dashboard/accrual", "/dashboard/titles", "/dashboard/pendingsold", "/dashboard/costreview")  # emails: check incoming non-invoice emails (inbox.py)  # bills: match lines, upload
BILLING_CAR_ACTIONS = ("comment", "answer_ask", "move_car")  # notes on the car page
BILLING_NO = "Billing can add costs and notes. Ask a manager to change anything else."

# The menu, in sections (Marc, Dec 13: "shorten the menu ... clean this up for growth"; then
# "find a car should be a small search box that expands in the top blue bar", People and History log
# under Settings).
# A new page = one line in the section it belongs to. Each page: (path under /dashboard, label, owners only).
# The bar shows only the section names; the open section's pages sit on a second row, and every
# section drops down on hover. A section with one page is a plain link. Empty sections are hidden.
MENU = [
    ("Home", [("/home", "Owner home", True)]),
    # Marc, Dec 21: Cars holds only the board, Map and Fix locations; the rest is under Office. Dec 22: Inventory too.
    ("Cars", [("", "Recon board", False), ("/inventory", "Inventory", False),  # sort by any field, saved views (inventory.py)
              ("/inventory/add", "Add a car", False),  # cars are entered here, not in Kintone (addcar.py, Marc Dec 30)
              ("/map", "Map", False), ("/locations/fix", "Fix locations", False),
              ("/tofinish", "Cars to update", False)]),  # what each car is still missing (tofinish.py, Dec 31)
    ("Office", [("/auction", "Auction list", False),
                ("/auction/register", "Register run list", False),  # Rob's list for the auction (registerlist.py, Dec 28)
                ("/auction/missing", "Not at auction yet", False),  # due at the auction, not there (notthere.py, Dec 21)
                ("/underwater", "Underwater", False), ("/arbitration", "Purchase ARB", False),
                ("/salearb", "Sales ARB", False),  # a buyer arbitrated a car we sold (salearb.py, Dec 21)
                ("/crs", "CR tracker", False),  # every car's CR status before the sale (crtrack.py, Dec 21)
                ("/crdrops", "CR drops", False),
                ("/carreports", "Carfax & CRs", False),  # PDFs from Google Drive, read into each car (carreports.py, Dec 22)
                ("/bills", "Invoices", False), ("/emails", "Inbox", False), ("/costs", "Costs", False),
                ("/costreview", "Cost review", False),  # the day before each sale (costreview.py, Dec 21); Owners + Billing
                ("/statements", "Auction & NextGear", False),
                ("/manheim", "Manheim payments", False),  # every payment and charge by day (mhsheet.py, Dec 26); Owners + Billing
                ("/titles", "Titles", False),  # Owners + the Titles role only (titles.py, Dec 21)
                ("/pendingsold", "Pending & sold", False),  # weekly follow-up until paid and titled (carstatus.py, Dec 22)
                ("/dealjacket", "Deal Jacket Closing", False)]),  # Owners + Billing only (statements.py, dealjacket.py)
    ("Reports", [("/auction-sheet", "Auction sheet", True),
                 ("/auction-results", "Auction results", True),  # what sold, Floor and profit (auctionresults.py, Dec 22)
                 ("/profit", "Profit recommendations", True),  # weekly, with follow-up (profitplan.py, Dec 25)
                 ("/days", "Where the days go", False),
                 ("/accrual", "Accrual inventory", False),  # month-end CSV of every car in stock or pending (accrual.py, Dec 28); Owners + Billing; moved from Office (Marc, Dec 28)
                 ("/locations", "Locations", False),
                 ("/pulled", "Pulled from run", False),  # every week's pulled cars; this week's are on the board (pulled.py)
                 ("/vendors", "Vendor scorecard", False),
                 ("/team-scorecard", "Team scorecard", True),  # our own team's work by day and week (teamscore.py, Dec 22)
                 ("/ask", "Ask Jimmy", False), ("/reports/builder", "Report builder", False),
                 ("/videos", "Training video views", True)]),  # who watched the training videos (watchstats.py)
    ("Team", [("/my", "My list", False), ("/asks", "Team asks", False), ("/cover", "Covering", False)]),
    ("Settings", [("/settings", "Settings home", False), ("/people", "People", False), ("/consent", "Text consent", False),
                  ("/agreement", "Vendor agreement", False),
                  ("/settings/roadmap", "Roadmap", True),  # drawn from docs/roadmap.md (roadmap.py, Dec 22)
                  ("/activity", "History log", True)]),  # Settings home: grouped cards (settingshome.py)
    ("Help", [("/help", "Help", False), ("/about", "What Jimmy does", False)]),  # "how do I ...?" for everyone (jimmy/help.py)
]
# Pages reached another way (Find a car = the search box in the blue bar): (section, name on the phone bar)
OFF_MENU = {"/search": ("Cars", "Find a car"), "/owner": ("Settings", "All owner settings")}
NAV = [item for _, items in MENU for item in items]  # flat list, same shape as before


# Purchase ARB / Sale ARB people (no Owner, Manager or Billing role) may open only these (Marc, Dec 21)
ARB_ALWAYS = ("/dashboard/login", "/dashboard/logout", "/dashboard/help", "/dashboard/about", "/dashboard/search")
ARB_POSTS = {"/arbitration": r"/dashboard/arbitration(/video/start|/import)?|/dashboard/car/[^/]+/[^/]+/arb(/video/start)?",
             "/salearb": r"/dashboard/salearb(/intel)?",
             "/titles": r"/dashboard/titles(/cell|/import)?",
             "/carreports": r"/dashboard/carreports", "/pendingsold": r"/dashboard/pendingsold"}


def arb_may(u: "User", method: str, path: str) -> bool:
    if path.startswith(ARB_ALWAYS):
        return True
    if method in ("GET", "HEAD"):
        return re.fullmatch(r"/dashboard/car/.+", path) is not None or any(
            path == "/dashboard" + pg or path.startswith(f"/dashboard{pg}/") for pg in u.arb_pages)
    return any(re.fullmatch(ARB_POSTS[pg], path) for pg in u.arb_pages)


# ---- who may sign in -----------------------------------------------------------------
@dataclass
class User:
    email: str
    person: Person
    role: str  # Owner or Manager
    on_sheet: bool  # has a Team tab row (so has a daily list)
    prompt: bool = False  # Prompt Permission: can use Ask Jimmy (jimmy/askjimmy.py)
    admin: bool = False  # Admin: an Owner who alone can change Owners and Admins (jimmy/teamedits.py)

    @property
    def name(self) -> str:
        return self.person.name

    @property
    def owner(self) -> bool:
        return self.role == "Owner"

    @property
    def billing(self) -> bool:
        """Billing only (no Manager or Owner role): view everything, edit costs and notes."""
        return self.role == "Billing"

    titles: bool = False  # may open Office > Titles: Owners and the Titles role (titles.py)
    arb_pages: tuple = ()  # Purchase ARB / Sale ARB only: the arbitration pages they may open (roles.ARB_PAGES)

    @property
    def role_name(self) -> str:
        """The role shown under their name. "ARB" also covers roles that have nothing to do with ARBs: say those by name."""
        return {("/titles",): "Titles", ("/carreports",): "Carfax & CRs", ("/pendingsold",): "Pending & Sold"}.get(self.arb_pages, self.role)

    @property
    def arb_only(self) -> bool:
        """Purchase ARB and/or Sale ARB, nothing that signs in otherwise (Marc, Dec 21): their page(s) only."""
        return self.role == "ARB"


def _norm(email: str) -> str:
    return (email or "").strip().lower()


def resolve(j: "Jimmy", snap: Snapshot, email: str) -> User | None:
    """The Owner or Manager this email belongs to, or None."""
    from . import askjimmy
    u = _resolve(j, snap, email)
    if u is not None:
        u.prompt = askjimmy.has_permission(j, u.person)
        from . import titles
        u.titles = titles.can_see(j, u.person)
    return u


def _resolve(j: "Jimmy", snap: Snapshot, email: str) -> User | None:
    """Roles live in Jimmy (Settings > People, over the Team tab). JIMMY_OWNER_EMAILS in
    Render is only a fallback (Marc, Dec 15): an email on it signs in as Owner when it isn't
    on People at all yet (first setup), or as break-glass when nobody on People is an
    active Owner with an email. Once someone is on People, their role there decides."""
    from . import teamedits
    e = _norm(email)
    if not e or "@" not in e:
        return None
    env = e in j.cfg.owner_emails and e not in teamedits.deleted_emails(j.db)  # deleted = out, Render or not
    if env:  # one time: Render owners whose row says otherwise are saved as Owner on People
        teamedits.adopt_env_owners(j.db, snap, j.cfg.owner_emails)
        teamedits.grant_admin_if_none(j.db, snap, e)  # break-glass: nobody is Admin, so this person is
    rows = [p for p in snap.team if _norm(p.email) == e]
    row = next((p for p in rows if p.contact_status != "Inactive"), None)
    if row is not None and row.role.lower() in ROLES:
        return User(e, row, row.role.strip().title(), True, admin=teamedits.is_admin(j.db, row))
    if row is not None:  # Purchase ARB / Sale ARB: their arbitration page(s) only (Marc, Dec 21)
        from . import roles
        pages = tuple(pg for r, pg in roles.ARB_PAGES.items() if roles.has(j, row, r))
        if pages:
            u = User(e, row, "ARB", True)
            u.arb_pages = pages
            return u
    if env and (not rows or not teamedits.owners(snap)):
        if row is not None:
            from dataclasses import replace
            return User(e, replace(row, role="Owner"), "Owner", True)
        name = e.split("@")[0].replace(".", " ").replace("_", " ").title()
        return User(e, Person(id=f"owner:{e}", name=name, kind="team", email=e, role="Owner"), "Owner", False)
    return None


def break_glass(j: "Jimmy", snap: Snapshot) -> bool:
    """True when the Render owner list is what's letting owners in (nobody on People can)."""
    from . import teamedits
    return bool(j.cfg.owner_emails) and not teamedits.owners(snap)


def allowed_list(j: "Jimmy", snap: Snapshot) -> list[dict]:
    """Everyone who can sign in, and Owners/Managers who can't yet (no email)."""
    from . import teamedits
    out = []
    for p in sorted(snap.team, key=lambda x: x.name.lower()):
        if p.role.lower() in ROLES and p.contact_status != "Inactive":
            out.append({"name": p.name, "role": teamedits.role_label(j.db, p).title(), "email": p.email,
                        "how": (teamedits.source(j.db, p, "email") if p.email else "no email yet: can't sign in (add it on People)")})
    on = {_norm(p.email) for p in snap.team if p.email}
    for e in j.cfg.owner_emails:
        if e not in on:
            out.append({"name": resolve(j, snap, e).name, "role": "Owner", "email": e,
                        "how": "Render JIMMY_OWNER_EMAILS only: add them on People to manage their role in Jimmy"})
        elif break_glass(j, snap):
            out.append({"name": resolve(j, snap, e).name, "role": "Owner", "email": e,
                        "how": "Render break-glass: nobody on People is an Owner with an email"})
    return out


# ---- codes -----------------------------------------------------------------------------
def _h(j: "Jimmy", s: str) -> str:
    return hmac.new(j.cfg.link_secret.encode(), s.encode(), hashlib.sha256).hexdigest()


def youtube_card(j: "Jimmy") -> str:
    from . import youtube
    return youtube.settings_card(j)


def _now(j: "Jimmy") -> datetime:
    n = j.now()
    return n if n.tzinfo else n.replace(tzinfo=timezone.utc)


def _mailer(j: "Jimmy"):
    """Sign-in codes go straight to the person (not through test mode, and even
    while JIMMY_FAKE=1), by Postmark when its token is set."""
    m = getattr(j, "_dash_mailer", None)
    if m is None:
        if j.cfg.postmark_token and j.cfg.email_from:
            from .channels import PostmarkEmail
            m = PostmarkEmail(j.cfg)
        else:
            m = j.out.email
        j._dash_mailer = m
    return m


def send_code(j: "Jimmy", email: str, ip: str = "", ua: str = "") -> None:
    """Email a code if this email may sign in. Says nothing either way."""
    e = _norm(email)
    snap = j.k.snapshot()
    u = resolve(j, snap, e)
    if u is None:
        j.db.log("dash_denied", actor="dashboard", email=e[:200], ip=ip, ua=ua[:200])
        return
    now = _now(j)
    recent = [t for t in json.loads(j.db.get(f"dash_sent:{e}", "[]") or "[]")
              if datetime.fromisoformat(t) > now - timedelta(hours=1)]
    if len(recent) >= CODES_PER_HOUR:
        j.db.log("dash_code_limited", person=u.name, actor="dashboard", email=e, ip=ip, ua=ua[:200])
        return
    code = f"{secrets.randbelow(10**6):06d}"
    j.db.put(f"dash_code:{e}", json.dumps({"h": _h(j, f"code:{e}:{code}"), "exp": (now + timedelta(minutes=CODE_MINUTES)).isoformat(),
                                            "tries": 0}))
    j.db.put(f"dash_sent:{e}", json.dumps(recent + [now.isoformat()]))
    link = f"{j.cfg.public_base_url.rstrip('/')}/dashboard/login/verify?e={quote(e)}&c={code}"
    first = u.name.split()[0]
    body = (f"Hi {first},\n\nYour code to sign in to Jimmy's dashboard is {code}\n\n"
            f"Or tap this link on the device you're signing in on:\n{link}\n\n"
            f"The code works once, for {CODE_MINUTES} minutes. That device stays signed in for {REMEMBER_DAYS} days.\n"
            f"If you didn't ask for this, ignore this email. Nobody can sign in without the code.\n\n"
            f"Jimmy\nGlenside Auto Sales · Since 1949!")
    try:
        _mailer(j).send(e, f"Jimmy sign-in code: {code}", body)
        j.db.log("dash_code_sent", person=u.name, actor="dashboard", email=e, ip=ip, ua=ua[:200])
    except Exception as ex:  # noqa: BLE001
        j.db.log("dash_code_failed", person=u.name, actor="dashboard", email=e, error=str(ex)[:300], ip=ip)


def check_code(j: "Jimmy", email: str, code: str, ip: str = "", ua: str = "") -> User | None:
    e = _norm(email)
    code = re.sub(r"\D", "", code or "")
    raw = j.db.get(f"dash_code:{e}")
    rec = json.loads(raw) if raw else None
    now = _now(j)
    why = ""
    if not rec or not rec.get("h"):
        why = "no code"
    elif datetime.fromisoformat(rec["exp"]) < now:
        why = "expired"
    elif rec["tries"] >= CODE_TRIES:
        why = "too many tries"
    elif not hmac.compare_digest(rec["h"], _h(j, f"code:{e}:{code}")):
        rec["tries"] += 1
        j.db.put(f"dash_code:{e}", json.dumps(rec))
        why = "wrong code"
    u = resolve(j, j.k.snapshot(), e) if not why else None
    if not why and u is None:
        why = "no longer allowed"
    if why:
        j.db.log("dash_code_rejected", actor="dashboard", email=e[:200], reason=why, ip=ip, ua=ua[:200])
        return None
    j.db.put(f"dash_code:{e}", json.dumps({"h": "", "exp": now.isoformat(), "tries": 0}))  # one use
    j.db.log("dash_signin", person=u.name, actor=u.name, email=e, role=u.role, ip=ip, ua=ua[:200])
    return u


# ---- the 30-day device cookie ----------------------------------------------------------
def _ver(j: "Jimmy", e: str) -> str:
    return f"{j.db.get('dash_ver_all', '0')}.{j.db.get(f'dash_ver:{e}', '0')}"


def cookie_for(j: "Jimmy", email: str) -> str:
    e = _norm(email)
    exp = int((_now(j) + timedelta(days=REMEMBER_DAYS)).timestamp())
    msg = f"{e}|{exp}|{_ver(j, e)}"
    return base64.urlsafe_b64encode(f"{msg}|{_h(j, 'cookie:' + msg)}".encode()).decode()


def user_from_cookie(j: "Jimmy", snap: Snapshot, value: str) -> User | None:
    try:
        e, exp, ver, sig = base64.urlsafe_b64decode((value or "").encode()).decode().split("|")
    except Exception:  # noqa: BLE001
        return None
    if not hmac.compare_digest(sig, _h(j, f"cookie:{e}|{exp}|{ver}")):
        return None
    if int(exp) < _now(j).timestamp() or ver != _ver(j, e):
        return None
    return resolve(j, snap, e)


def sign_out(j: "Jimmy", u: User, everywhere: bool = False) -> None:
    if everywhere:
        j.db.put("dash_ver_all", str(int(j.db.get("dash_ver_all", "0") or 0) + 1))
    else:
        j.db.put(f"dash_ver:{u.email}", str(int(j.db.get(f"dash_ver:{u.email}", "0") or 0) + 1))
    j.db.log("dash_signout_all" if everywhere else "dash_signout", person=u.name, actor=u.name, email=u.email)


# ---- turning a private-link page into a dashboard page ---------------------------------
# The narrow icon rail: always on tablets; on a computer when the person minimizes the sidebar
# (Marc, Dec 13: "on desktop shouldn't we be able to minimize the side menu"). Remembered per device.
# "R " is swapped for the selector prefix of each case.
RAIL = """
R body{padding-left:76px !important;--side:76px}
R .dnav{width:76px}R .dnav .brand{flex-direction:column;justify-content:center;padding:14px 0 10px}R .dnav .brand span{display:none}
R .dnav .secs{padding:8px 6px}
R .dnav .s{justify-content:center;padding:0;min-height:48px}R .dnav .s span{display:none}
R .dnav .s.on::before{left:-6px}
R .dnav .s[data-tip]:hover::after{content:attr(data-tip);position:absolute;left:100%;top:50%;transform:translateY(-50%);margin-left:10px;
 background:#111;color:#fff;font-size:13px;font-weight:600;padding:6px 10px;border-radius:8px;white-space:nowrap;z-index:2002;
 box-shadow:0 4px 14px rgba(0,0,0,.3)}
R .dnav .g.on .pg{display:none}
R .dnav .g:hover .pg,R .dnav .g:focus-within .pg{display:block !important;position:absolute;left:100%;top:var(--up,0);margin:0 0 0 6px;
 max-height:calc(100vh - 16px);max-height:calc(100dvh - 16px);box-sizing:border-box;overflow-y:auto;
 padding:8px;min-width:200px;background:#1f2226;border:1px solid #33373d;border-radius:12px;box-shadow:0 10px 28px rgba(0,0,0,.35);z-index:2001}
R .dnav .g .pg b{display:block;color:#8b9098;font-size:11.5px;text-transform:uppercase;letter-spacing:.08em;padding:4px 10px 6px}
R .dnav .me{flex-direction:column;padding:10px 4px}R .dnav .who{display:none}R .dnav button span{display:none}
R .dsub{display:flex}
"""

CSS = """
/* Menu (Marc, Dec 13: mobile-first, "like my other build"): computers get a sidebar with icons and a
   red marker on the open page; phones get a bottom tab bar with the same 5 sections. */
.dnav{position:fixed;left:0;top:0;bottom:0;width:232px;z-index:2000;background:#1f2226;display:flex;flex-direction:column;
 font-family:Inter,-apple-system,system-ui,sans-serif;border-right:1px solid #111}
.dnav a{text-decoration:none}
.dnav .brand{display:flex;align-items:center;gap:10px;padding:16px 18px 14px;color:#fff;font-weight:800;font-size:18px;
 letter-spacing:-.01em;border-bottom:1px solid #2c3036}
.dnav .brand a{display:flex}.dnav .brand img{width:34px;height:34px;border-radius:50%;object-fit:cover;border:2px solid #c62828}
.dnav .secs{padding:10px 10px;flex:1 1 auto;min-height:0;display:flex;flex-direction:column}
.dnav .brand,.dnav .me{flex:none}
.dnav .s{position:relative;display:flex;align-items:center;gap:12px;min-height:44px;padding:0 12px;margin:2px 0;border-radius:10px;
 color:#c9ccd1;font-weight:600;font-size:15px}
.dnav .s:hover{background:#2a2e34;color:#fff}
.dnav .s.on{background:#2f333a;color:#fff}
.dnav .s.on::before{content:"";position:absolute;left:-10px;top:8px;bottom:8px;width:4px;border-radius:0 4px 4px 0;background:#c62828}
.dnav .s.on .ic{color:#ff6b61}
/* Every section and Sign out stay on screen: when the open section's pages don't fit (iPad held sideways,
   small laptops), only that list of pages scrolls (Marc, Dec 27). */
.dnav .g{position:relative;flex:none}
.dnav .g.on{flex:0 1 auto;min-height:0;display:flex;flex-direction:column}.dnav .g.on .s{flex:none}
.dnav .g.on .pg{min-height:0;overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:#4a5059 transparent;
 background:linear-gradient(#1f2226 30%,transparent) 0 0/100% 34px no-repeat local,linear-gradient(transparent,#1f2226 70%) 0 100%/100% 34px no-repeat local,
 linear-gradient(#4a5059,transparent) 0 0/100% 12px no-repeat scroll,linear-gradient(transparent,#4a5059) 0 100%/100% 12px no-repeat scroll}
.dnav .pg{margin:2px 0 8px 22px;padding-left:12px;border-left:1px solid #3a3f46}
.dnav .pg b{display:none}
/* other sections: their pages pop out beside the sidebar on hover, one move away */
.dnav .g:not(.on) .pg{display:none;position:absolute;left:100%;top:var(--up,0);margin:0 0 0 6px;padding:8px;min-width:200px;
 max-height:calc(100vh - 16px);max-height:calc(100dvh - 16px);box-sizing:border-box;overflow-y:auto;overscroll-behavior:contain;
 background:#1f2226;border:1px solid #33373d;border-radius:12px;box-shadow:0 10px 28px rgba(0,0,0,.35);z-index:2001}
.dnav .g:not(.on):hover .pg,.dnav .g:not(.on):focus-within .pg{display:block}
.dnav .g:not(.on) .pg b{display:block;color:#8b9098;font-size:11.5px;text-transform:uppercase;letter-spacing:.08em;padding:4px 10px 6px}
.dnav .g:hover::after{content:"";position:absolute;left:100%;top:0;bottom:0;width:10px}
.dnav .pg a{display:flex;align-items:center;min-height:38px;padding:0 10px;border-radius:8px;color:#aeb3ba;font-size:14px;font-weight:500}
.dnav .pg a:hover{background:#2a2e34;color:#fff}
.dnav .pg a.on{color:#fff;background:#3a1a1a;font-weight:700;box-shadow:inset 3px 0 0 #c62828}
.dnav a.own{color:#ffcdd2}
.dnav .me{border-top:1px solid #2c3036;padding:12px 14px;display:flex;align-items:center;gap:8px}
.dnav .who{flex:1;color:#e6e6e6;font-size:14px;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dnav .who small{display:block;color:#8b9098;font-weight:500;font-size:12px}
.dnav form{margin:0}.dnav button{display:flex;align-items:center;gap:6px;min-height:40px;background:none;border:1px solid #444a52;
 color:#ddd;border-radius:10px;padding:0 10px;font-size:13px;cursor:pointer;font-family:inherit}
.dnav button:hover{background:#2a2e34}
.dsub{display:none}
.dtabs{display:none}
/* the phone's More sheet: never on a computer, only when the More tab opens it on a phone */
.dmore,.dmore:target{display:none}
@media screen and (min-width:761px){body{padding-left:232px !important;--side:232px}}
/* tablets and small laptops: a narrow icon rail; the open section's pages sit in a row under the header */
""" + "@media screen and (min-width:761px) and (max-width:1099px){" + RAIL.replace("R ", "") + "}" \
    + "@media screen and (min-width:1100px){" + RAIL.replace("R ", "html.dcol ") + "}" + """
.dnav .dcolt{margin-left:auto;display:flex;align-items:center;justify-content:center;width:32px;height:32px;min-height:0;padding:0;
 border:1px solid #3a3f46;border-radius:8px;background:none;color:#aeb3ba;cursor:pointer}
.dnav .dcolt:hover{background:#2a2e34;color:#fff}
@media screen and (max-width:1099px){.dnav .dcolt{display:none}}
html.dcol .dnav .dcolt{margin:8px auto 0}html.dcol .dnav .dcolt .ic{transform:rotate(180deg)}
.dsub{gap:6px;padding:8px 14px;background:#fff;border-bottom:1px solid #e3e6ea;overflow-x:auto;scrollbar-width:none;
 font-family:Inter,-apple-system,system-ui,sans-serif;-webkit-overflow-scrolling:touch}
.dsub::-webkit-scrollbar{display:none}
.dsub a,.dsub button{flex:0 0 auto;display:inline-flex;align-items:center;min-height:36px;padding:0 14px;border-radius:999px;
 background:#f1f2f4;color:#33373d;font-size:14px;font-weight:600;text-decoration:none;white-space:nowrap;border:0;
 font-family:inherit;cursor:pointer}
.dsub a.on{background:#33373d;color:#fff}.dsub a.own{color:#8e1c1c}.dsub a.own.on{color:#fff}
.dsub form{margin:0;display:inline-flex}.dsub .out{display:none}
/* Top bar is gray on every dashboard page, desktop and phone (Marc, Dec 13: was navy blue) */
@media screen{header{background:#33373d !important}}
/* Find a car: small box in the gray header that widens when tapped (Marc, Dec 13) */
header{position:relative}header.has-ds{padding-right:200px !important}
.dsearch{position:absolute;right:16px;top:50%;transform:translateY(-50%);margin:0;z-index:5}
.dsearch input{width:170px;box-sizing:border-box;border:1px solid rgba(255,255,255,.35);border-radius:20px;
 background:rgba(255,255,255,.14) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%23fff' stroke-width='2.5' stroke-linecap='round'%3E%3Ccircle cx='10.5' cy='10.5' r='7'/%3E%3Cpath d='M16 16l5 5'/%3E%3C/svg%3E") no-repeat 12px 50%;
 color:#fff;padding:8px 12px 8px 36px;font-size:14px;font-family:inherit;outline:none;transition:width .2s,background-color .2s;
 -webkit-appearance:none;appearance:none}
.dsearch input::placeholder{color:rgba(255,255,255,.8)}
.dsearch input:focus{width:min(420px,70vw);background-color:#fff;color:#111;border-color:#fff;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%23555' stroke-width='2.5' stroke-linecap='round'%3E%3Ccircle cx='10.5' cy='10.5' r='7'/%3E%3Cpath d='M16 16l5 5'/%3E%3C/svg%3E")}
.dsearch input:focus::placeholder{color:#888}
.dsearch button{display:none}
header.has-ds:has(.drun){padding-right:300px !important}
.drun{position:absolute;right:198px;top:50%;transform:translateY(-50%);z-index:4;display:inline-flex;align-items:center;min-height:34px;
 padding:0 14px;border-radius:20px;border:1px solid rgba(255,255,255,.35);color:#fff !important;font-size:14px;font-weight:600;
 text-decoration:none;white-space:nowrap}
.drun:hover{background:rgba(255,255,255,.14)}
@media print{.drun{display:none}}
@media print{.dsearch{display:none}}
@media print{.dnav,.dtabs,.dsub,.skel{display:none !important}body{padding:0 !important}}
/* Polish pass (Marc, Dec 13: "best in class"): one look on every dashboard page.
   Charcoal + the G49 red as the only accent; navy blue is swapped out in adapt(). */
@media screen{
 body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif !important;
  background:#f3f4f6 !important;color:#1f2328;-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
 header{box-shadow:inset 0 -1px 0 rgba(255,255,255,.06)}
 header h1{font-weight:700;letter-spacing:-.015em}
 header p,header>div{color:rgba(255,255,255,.78)}
 main h2,main h3{letter-spacing:-.01em;color:#1f2328}
 main a:not([class]){color:#1f2328;font-weight:600;text-decoration:underline;text-decoration-color:rgba(198,40,40,.45);
  text-decoration-thickness:2px;text-underline-offset:3px}
 main a:not([class]):hover{color:#b3261e;text-decoration-color:#c62828}
 .card,.tile,.k>div,.k>a>div{border-radius:14px !important;border:1px solid #e6e8ec;
  box-shadow:0 1px 2px rgba(16,24,40,.04),0 2px 6px rgba(16,24,40,.05) !important}
 .tile,.k>div,.k>a>div{transition:box-shadow .15s,transform .15s}
 a .tile:hover,.k>a>div:hover{transform:translateY(-1px);box-shadow:0 4px 14px rgba(16,24,40,.10) !important}
 .tile .n,.k b{letter-spacing:-.02em;font-variant-numeric:tabular-nums}
 .tile .l{color:#5b616b}.tile .s{color:#6b7280}
 table{font-variant-numeric:tabular-nums;border-radius:12px}
 td,th{border-bottom-color:#eceef1 !important}
 tr:first-child>th{background:#f7f8fa !important;color:#5b616b !important;font-size:12px;font-weight:600;
  text-transform:uppercase;letter-spacing:.05em;border-bottom:1px solid #e3e6ea !important}
 tbody tr:hover>td{background:#fafbfc}
 button,.btn,a.btn{border-radius:10px;transition:filter .15s,box-shadow .15s,background-color .15s}
 button:hover,.btn:hover,a.btn:hover{filter:brightness(.94)}
 button:active,.btn:active{filter:brightness(.88)}
 main input[type=text],main input[type=search],main input[type=email],main input[type=number],main input[type=date],
 main select,main textarea{border:1px solid #d5d9e0;border-radius:10px;background-color:#fff}
 main input:focus,main select:focus,main textarea:focus{outline:none;border-color:#9aa1ab;box-shadow:0 0 0 3px rgba(198,40,40,.14)}
 :focus-visible{outline:2px solid #c62828;outline-offset:2px}
 .tag,.badge{border-radius:999px;font-weight:600;letter-spacing:.01em}
 .tag.late,.bad.badge{background:#fdecea;color:#b3261e}
 .readonly{border:1px solid #f1e2a8}
 .flash{border:1px solid #cfe8d2}
 form+.k,.srch+.k{margin-top:14px}
 footer{opacity:.85}
}
""" + """
/* phones (Marc, Dec 12: "not a good mobile view") */
@media screen and (max-width:760px){
 .dnav{display:none}
 body{padding-bottom:calc(64px + env(safe-area-inset-bottom)) !important}
 .dsub{display:flex;position:sticky;top:0;z-index:1900;padding:4px 10px}
 .dsub a,.dsub button{min-height:44px}.dsub .out{display:inline-flex}
 .dtabs{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:2000;background:#fff;border-top:1px solid #e3e6ea;
  padding:0 0 env(safe-area-inset-bottom);box-shadow:0 -2px 10px rgba(16,24,40,.06);font-family:Inter,-apple-system,system-ui,sans-serif}
 .dtabs a{position:relative;flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
  min-height:60px;color:#6b7280;font-size:12px;font-weight:600;text-decoration:none;-webkit-tap-highlight-color:transparent}
 .dtabs a.on{color:#c62828}
 .dtabs a.on::before{content:"";position:absolute;top:0;left:28%;right:28%;height:3px;border-radius:0 0 3px 3px;background:#c62828}
 .dtabs a:active{background:#f5f6f8}
 .dmore{display:none}
 .dmore:target{display:block;position:fixed;inset:0;z-index:2100}
 .dmore .shade{position:absolute;inset:0;background:rgba(17,17,17,.45)}
 .dmore .sheet{position:absolute;left:0;right:0;bottom:0;max-height:82vh;overflow:auto;background:#fff;border-radius:18px 18px 0 0;
  padding:6px 14px calc(14px + env(safe-area-inset-bottom));font-family:Inter,-apple-system,system-ui,sans-serif;
  box-shadow:0 -8px 30px rgba(0,0,0,.25)}
 .dmore .grab{width:40px;height:5px;border-radius:3px;background:#d5d9e0;margin:4px auto 6px}
 .dmore .hd{display:flex;align-items:center;justify-content:space-between;padding:2px 2px 4px}
 .dmore .hd b{font-size:17px}.dmore .x{display:inline-flex;align-items:center;min-height:44px;padding:0 6px;color:#33373d;font-weight:600;text-decoration:none}
 .dmore h4{margin:10px 2px 6px;color:#6b7280;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.08em}
 .dmore .row{display:grid;grid-template-columns:1fr 1fr;gap:8px}
 .dmore .row a{display:flex;align-items:center;min-height:48px;padding:0 12px;border-radius:12px;background:#f3f4f6;color:#1f2328;
  font-size:15px;font-weight:600;text-decoration:none}
 .dmore .row a.on{background:#33373d;color:#fff}.dmore .row a.own{color:#8e1c1c}.dmore .row a.own.on{color:#fff}
 .dmore .ft{display:flex;align-items:center;justify-content:space-between;margin-top:14px;padding-top:12px;border-top:1px solid #eceef1;
  color:#5b616b;font-size:14px}
 .dmore .ft button{min-height:44px;padding:0 16px;border-radius:10px;border:1px solid #c9cdd3;background:#fff;color:#33373d;
  font-size:15px;font-weight:600;font-family:inherit}
 header.has-ds{padding-right:62px !important}
 .dsearch{right:10px;top:12px;transform:none}
 header.has-ds:has(.drun){padding-right:146px !important}
 .drun{right:60px;top:12px;transform:none;min-height:42px;padding:0 12px}
 .dsearch input{width:42px;height:42px;padding:0 0 0 40px;background-position:13px 50%;font-size:16px !important}
 .dsearch input::placeholder{color:transparent}
 .dsearch input:focus{width:calc(100vw - 20px);padding:0 14px 0 38px;box-shadow:0 4px 14px rgba(0,0,0,.35)}
 .dsearch input:focus::placeholder{color:#888}
 body{-webkit-text-size-adjust:100%}
 header{padding:10px 12px !important}header h1{font-size:18px !important;line-height:1.25}
 header img{width:36px !important;height:36px !important}
 header div,header p{font-size:12.5px !important;line-height:1.5}
 main{padding:10px !important;max-width:100% !important;box-sizing:border-box}
 img,video,iframe,svg,canvas{max-width:100%}
 td,th,li,p,div{overflow-wrap:break-word}
 input,select,textarea{font-size:16px !important;max-width:100%;box-sizing:border-box}
 .tw,.sec,.card{overflow-x:auto}
 .k{gap:8px !important}.k div{min-width:0 !important;flex:1 1 40%;padding:10px 12px !important}.k b{font-size:22px !important}
 .grid2{grid-template-columns:1fr !important}
 .tiles{grid-template-columns:1fr 1fr !important;gap:8px !important}.tile .n{font-size:22px !important}
 .bar{grid-template-columns:110px 1fr 28px !important;font-size:13px !important}
 .spark text{font-size:17px}
 /* wide tables become one card per row, each cell labelled */
 table.rt,table.rt tbody,table.rt tr,table.rt td{display:block;width:auto !important;box-sizing:border-box}
 table.rt{background:none !important;border:0 !important;box-shadow:none !important}
 table.rt tr.rh,table.rt thead{display:none}
 table.rt tr{background:#fff;border:1px solid #e3e6ea !important;border-radius:12px;margin:0 0 8px;padding:6px 12px;
  box-shadow:0 1px 2px rgba(0,0,0,.05)}
 table.rt td{border:0 !important;padding:3px 0 3px 36% !important;font-size:14px;position:relative;
  text-align:left !important;min-height:18px;background:none !important}
 table.rt td[data-label]::before{content:attr(data-label);float:left;width:52%;margin-left:-56.25%;padding-top:1px;
  color:#666;font-size:12.5px;font-weight:600;line-height:1.3;text-transform:none;letter-spacing:0}
 table.rt td::after{content:"";display:table;clear:both}
 table.rt td[data-label=""],table.rt td[data-label="#"]{padding-left:0 !important}
 table.rt td[data-label=""]::before,table.rt td[data-label="#"]::before{display:none}
 table.rt td:empty{display:none}
 table.rt td>*:not(br){max-width:100%}
}
"""


def visible(u: User) -> list[tuple[str, list[tuple[str, str, bool]], bool]]:
    """The menu sections and pages this person may open (owner-only pages stay owner-only)."""
    out = []
    if u.arb_only:  # Purchase ARB / Sale ARB: their page(s) and Help
        for name, items in MENU:
            keep = [x for x in items if x[0] in u.arb_pages or name == "Help"]
            if keep:
                out.append((name, keep, len(items) == 1))
        return out
    for name, items in MENU:
        if u.billing and name == "Settings":  # Billing: no People, consent or settings pages
            continue
        keep = [(path, label, own) for path, label, own in items
                if not (own and not u.owner) and not (path == "/my" and not u.on_sheet)
                and not (u.billing and path == "/cover")
                and not (path in ("/statements", "/dealjacket", "/costreview", "/manheim", "/accrual") and not (u.owner or u.billing))
                and not (path == "/titles" and not u.titles)
                and not (path in ("/ask", "/reports/builder") and not u.prompt)]
        if keep:
            out.append((name, keep, len(items) == 1))
    return out


# Minimize/expand the computer sidebar; the choice is kept on this device (localStorage). Runs before the
# page paints so a minimized menu doesn't flash open.
COLLAPSE_JS = """<script>(function(){var k='jimmy.side',d=document.documentElement;
try{if(localStorage.getItem(k)==='min')d.classList.add('dcol')}catch(e){}
function lbl(){var b=document.querySelector('.dnav .dcolt');if(!b)return;var t=d.classList.contains('dcol')?'Expand the menu':'Minimize the menu';
b.title=t;b.setAttribute('aria-label',t);b.setAttribute('aria-expanded',d.classList.contains('dcol')?'false':'true')}
window.jimmyCol=function(){d.classList.toggle('dcol');try{localStorage.setItem(k,d.classList.contains('dcol')?'min':'full')}catch(e){}lbl()};
document.addEventListener('DOMContentLoaded',lbl)})();</script>"""

# The menu on short screens: bring the open page's name into view in its list, and slide a section's
# pop-out list up so its last pages aren't below the bottom of the screen.
MENU_JS = """<script>(function(){var n=document.querySelector('.dnav');if(!n)return;
var a=n.querySelector('.g.on .pg a.on');if(a){var l=a.parentNode;
if(a.offsetTop+a.offsetHeight>l.scrollTop+l.clientHeight)l.scrollTop=a.offsetTop-(l.clientHeight-a.offsetHeight)/2}
function fit(e){var g=e.target.closest&&e.target.closest('.g'),p=g&&g.querySelector('.pg');
if(!p||getComputedStyle(p).position!=='absolute')return;
var t=g.getBoundingClientRect().top;g.style.setProperty('--up',Math.max(8-t,Math.min(0,innerHeight-8-t-p.offsetHeight))+'px')}
n.addEventListener('mouseover',fit);n.addEventListener('focusin',fit)})();</script>"""

SECTION_ICONS = {"Home": "home", "Cars": "car", "Office": "office", "Reports": "reports", "Team": "team", "Settings": "settings", "Help": "help"}
# Phone bottom bar, first 4 this person may open (owners: Home first; managers have no Home, so Map moves up).
PHONE_TABS = ["/home", "", "/my", "/asks", "/map", "/auction"]
PHONE_TAB_LOOK = {"/home": ("home", "Home"), "": ("car", "Board"), "/my": ("check", "My list"),
                  "/asks": ("team", "Asks"), "/map": ("pin", "Map"), "/auction": ("list", "Auction")}


def nav(u: User, active: str) -> str:
    """The menu: a sidebar with icons on a computer (red marker on the open page), a bottom tab bar
    on a phone, and the open section's pages as a row of chips under the header (phones and tablets)."""
    from . import shell

    def link(path: str, label: str, own: bool) -> str:
        on = " on" if path == active else ""
        cur = " aria-current=page" if on else ""
        return f"<a class='{('own' if own else '') + on}' href='/dashboard{path}'{cur}>{escape(label)}</a>"

    secs = visible(u)
    here = OFF_MENU.get(active, (None, ""))[0]
    for name, items, _one in secs:
        if any(path == active for path, _l, _o in items):
            here = name
    side, tabs, sub = [], [], ""
    out_form = ("<form method=post action='/dashboard/logout'><button title='Sign out'>"
                f"{shell.icon('signout', 18)}<span>Sign out</span></button></form>")
    for name, items, one in secs:
        on = " on" if name == here else ""
        first = items[0][0]
        ic = shell.icon(SECTION_ICONS.get(name, "list"))
        tip = f" data-tip='{escape(name)}'" if one else ""  # minimized: a one-page section's name shows on hover
        side.append(f"<div class='g{on}'><a class='s{on}' href='/dashboard{first}'{tip} aria-label='{escape(name)}'"
                    f"{' aria-current=true' if on else ''}>"
                    f"{ic}<span>{escape(name)}</span></a>"
                    + ("" if one else f"<div class=pg><b>{escape(name)}</b>{''.join(link(*it) for it in items)}</div>")
                    + "</div>")
        if on and (not one or name == "Settings"):
            sub = "".join(link(*it) for it in items)
            if name == "Settings":  # phones: sign out lives at the end of Settings
                sub += "<form class=out method=post action='/dashboard/logout'><button>Sign out</button></form>"
    # phone tab bar: the pages people open most, by role (Marc, Dec 13: "the icons at the bottom should be
    # for the most important things"); everything else is under More. Find a car is the search in the header.
    allowed = {path: (label, own) for _n, items, _o in secs for path, label, own in items}
    picks = [p_ for p_ in PHONE_TABS if p_ in allowed][:4]
    for path in picks:
        ic_name, short = PHONE_TAB_LOOK[path]
        tabs.append(f"<a class='{'on' if path == active else ''}' href='/dashboard{path}'"
                    f"{' aria-current=page' if path == active else ''}>{shell.icon(ic_name)}<span>{short}</span></a>")
    more_on = active not in picks
    tabs.append(f"<a class='{'on' if more_on else ''}' href='#more'>{shell.icon('menu')}<span>More</span></a>")
    sheet = "".join(f"<h4>{escape(name)}</h4><div class=row>{''.join(link(*it) for it in items)}</div>"
                    for name, items, _one in secs)
    more = (f"<div id=more class=dmore role=dialog aria-label='All pages'><a class=shade href='#' aria-label='Close'></a>"
            f"<div class=sheet><div class=grab></div><div class=hd><b>All pages</b><a href='#' class=x>Close</a></div>"
            f"{sheet}<div class=ft><span>{escape(u.name)} · {u.role_name}</span>"
            f"<form method=post action='/dashboard/logout'><button>Sign out</button></form></div></div></div>")
    return (f"<style>{CSS}{shell.SKELETON_CSS}{shell.TAP_CSS}</style>"
            f"{COLLAPSE_JS}<nav class=dnav aria-label='Jimmy dashboard'><div class=brand><a href='/dashboard'>"
            f"<img src='{AVATAR_PATH}' alt=''></a><span>Jimmy</span><button type=button class=dcolt "
            f"onclick='jimmyCol()' title='Minimize the menu' aria-label='Minimize the menu'>"
            f"{shell.icon('chevleft', 18)}</button></div><div class=secs>{''.join(side)}</div>"
            f"<div class=me><span class=who title='{u.role_name}'>{escape(u.name)}<small>{u.role_name}</small></span>{out_form}</div></nav>{MENU_JS}"
            + (f"<div class=dsub>{sub}</div>" if sub else "")
            + f"<nav class=dtabs aria-label='Jimmy'>{''.join(tabs)}</nav>{more}{shell.SKELETON}{shell.SKELETON_JS}")


# Old navy/blue tints on the shared pages, swapped for charcoal and neutral grays on the dashboard.
RECOLOR = {"#14365d": "#2b2f36", "#eef4ff": "#f1f2f4", "#e3ecf7": "#eceef1", "#f1f6fb": "#f5f6f8",
           "#e3f2fd": "#eceef1", "#0d47a1": "#2b2f36"}


# Pages whose training video card adapt() puts at the top of <main> (the rest add theirs where they render)
PAGE_VIDEOS = {"/auction-sheet": "auctionsheet", "/days": "days", "/locations": "locations", "/vendors": "scorecard",
               "/ask": "ask", "/reports/builder": "builder", "/asks": "teamasks", "/cover": "covering",
               "/activity": "history", "/help": "helppage", "/about": "about",
               "/pulled": "pulled", "/videos": "videostats", "/costreview": "costreview", "/accrual": "accrual",
               "/auction/missing": "notthere", "/tofinish": "tofinish", "/auction/register": "registerlist", "/inventory": "inventory", "/team-scorecard": "teamscore", "/auction-results": "auctionresults",
               "/settings/roadmap": "roadmap", "/profit": "profit"}


def adapt(j: "Jimmy", html: str, u: User, active: str) -> str:
    """Point a page's links at the dashboard and add the nav bar under its header."""
    from . import board, todo
    me = todo.code(j.cfg, u.name, j.db)
    bc = todo.code(j.cfg, board.BOARD, j.db)
    pub = j.cfg.public_base_url.rstrip("/")
    html = html.replace(pub + "/t/", "/t/").replace(pub + "/car/", "/car/")
    for c in (me, bc):
        html = re.sub(rf"\?me={re.escape(c)}(&amp;|&)", "?", html)
        html = re.sub(rf"(\?|&amp;|&)me={re.escape(c)}(?=['\"#])", "", html)
    html = html.replace(f"/t/{bc}/", "/dashboard/").replace(f"/t/{bc}", "/dashboard")
    html = html.replace(f"/t/{me}/board", "/dashboard").replace(f"/t/{me}/", "/dashboard/")
    html = html.replace(f"/t/{me}", "/dashboard/my")
    html = re.sub(r"(?<=['\"])/car/", "/dashboard/car/", html)
    html = cardify(html)
    if active in PAGE_VIDEOS and "class=vidlink" not in html:  # each page's own training video (Marc, Dec 21)
        html = _vid(html, PAGE_VIDEOS[active])
    for old, new in RECOLOR.items():  # navy blue pages -> the dashboard's charcoal + red look
        html = html.replace(old, new)
    from . import onboarding  # the dashboard's first-time walkthrough replaces a to-do page's (Dec 16)
    html = onboarding.strip(html)
    tour = "" if u.arb_only else onboarding.html(j, "dashboard", u.name, "/dashboard/tour")  # ARB-only: one page, no tour
    html = html.replace("</body>", tour + "</body>", 1) if "</body>" in html else html + tour
    from . import listout  # Export CSV and Print on every list (Marc, Dec 23)
    html = listout.add(html, u.name)
    bar = nav(u, active)
    if j.cfg.read_only:
        from .readonly import NOTICE
        bar += (f"<p class=readonly style='margin:8px 12px;padding:8px 12px;border-radius:8px;background:#fff8e1;"
                f"color:#6d4c00;font-size:14px'>{escape(NOTICE)}</p>")
    i = html.find("</header>")
    if i >= 0:
        box = ("<form class=dsearch action='/dashboard/search' role=search><input type=search name=q "
               "placeholder='Find a car' title='Stock, VIN, model, or plain words' aria-label='Find a car' enterkeyhint=search>"
               "<button>Find</button></form>")
        # the run list, one tap from every page (Marc's inspector, Dec 22); My list has its own button
        run = active not in ("/auction", "/my") and any(x[0] == "/auction" for _n, items, _o in visible(u) for x in items)
        if run:
            box = "<a class=drun href='/dashboard/auction'>Run list</a>" + box
        h = html.rfind("<header", 0, i)
        html = html[:h] + html[h:i].replace("<header", "<header class=has-ds", 1) + box + html[i:]
        i = html.find("</header>")
        return html[:i + 9] + bar + html[i + 9:]
    i = html.find("<body>")
    return html[:i + 6] + bar + html[i + 6:] if i >= 0 else bar + html


_TAG = re.compile(r"<[^>]+>")


def cardify(html: str, min_cols: int = 4) -> str:
    """Mark wide tables (class rt) and label each cell with its column name, so
    on a phone every row shows as a card (see CSS). Desktop looks the same."""
    def one(m: re.Match) -> str:
        t = m.group(0)
        rows = re.split(r"(?=<tr[\s>])", t)
        head_i = next((i for i, r in enumerate(rows) if r.startswith("<tr") and "<th" in r), None)
        if head_i is None:
            return t
        from html import unescape
        labels = [escape(unescape(_TAG.sub("", x)).strip(), quote=True)
                  for x in re.findall(r"<th[^>]*>(.*?)(?=<th[\s>]|</tr>|</thead>|$)", rows[head_i], re.S)]
        if len(labels) < min_cols:
            return t
        rows[head_i] = re.sub(r"^<tr", "<tr class=rh", rows[head_i], count=1) if "class=" not in rows[head_i][:20] \
            else rows[head_i]
        for i in range(head_i + 1, len(rows)):
            if not rows[i].startswith("<tr"):
                continue
            n = iter(range(10_000))
            rows[i] = re.sub(r"<td(?=[\s>])", lambda _m: f"<td data-label='{labels[k] if (k := next(n)) < len(labels) else ''}'",
                             rows[i])
        t = "".join(rows)
        if re.match(r"<table[^>]*class=", t):
            return re.sub(r"class=(['\"]?)", lambda mm: f"class={mm.group(1)}rt ", t, count=1)
        return t.replace("<table", "<table class=rt", 1)
    return re.sub(r"<table\b.*?</table>", one, html, flags=re.S)


# ---- pages that are only on the dashboard -----------------------------------------------
PAGE_CSS = """body{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;margin:0;background:#f3f4f6;color:#1f2328}
header{background:#33373d;color:#fff;padding:14px 16px;overflow:hidden}header h1{margin:0;font-size:20px}
header p{margin:4px 0 0;opacity:.85;font-size:13px}main{padding:12px;max-width:1100px;margin:auto}
.card{background:#fff;border-radius:12px;padding:16px;margin:12px 0;box-shadow:0 1px 2px rgba(0,0,0,.06)}
table{border-collapse:collapse;width:100%;background:#fff;font-size:14px}td,th{padding:8px;border-bottom:1px solid #eee;
text-align:left;vertical-align:top}th{background:#eef1f5}.tw{overflow-x:auto;border-radius:10px}
.flash{background:#e8f5e9;border-radius:8px;padding:10px 12px}.err{background:#ffebee}
input[type=email],input[type=text],input[inputmode=numeric]{font-size:18px;padding:12px;border:1px solid #ccd;border-radius:8px;
width:100%;box-sizing:border-box}button,.btn{background:#c62828;color:#fff;border:0;border-radius:8px;padding:12px 18px;
font-size:16px;font-weight:600;cursor:pointer}button.sec{background:#fff;color:#2b2f36;border:1px solid #c9cdd3;
font-size:13px;padding:6px 10px}small,.muted{color:#666}code{font-size:12px;word-break:break-all}
.login{max-width:420px;margin:28px auto}.login h2{margin-top:0}
.tag{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;background:#eef1f5}
.tag.late{background:#ffebee;color:#c62828}"""


def _vid(html: str, kind: str) -> str:
    """Put a page's training video card at the top of its <main> (Marc, Dec 21: every page gets a video)."""
    from . import training
    return html.replace("<main>", "<main>" + training.page_link(kind), 1)

def page(title: str, sub: str, body: str) -> str:
    return (f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=apple-mobile-web-app-capable content=yes><meta name=apple-mobile-web-app-title content='Jimmy'>"
            f"<title>Jimmy: {escape(title)}</title><style>{PAGE_CSS}</style></head><body>"
            f"<header>{AVATAR}<h1>{escape(title)}</h1><p>{sub}</p></header><main>{body}</main>{FOOTER}</body></html>")


# One press per form: on a slow connection a second press emailed a second code (which cancels the first)
# or used the code twice ("That code didn't work"). The button comes back after 20 seconds.
ONE_PRESS = """<script>
document.querySelectorAll('.login form').forEach(function(f){
 var b=f.querySelector('button'),was=b.textContent,on=false;
 function back(){on=false;b.textContent=was;b.style.opacity=''}
 f.addEventListener('submit',function(e){if(on){e.preventDefault();return}
  on=true;b.textContent='One moment...';b.style.opacity='.6';setTimeout(back,20000)});
 addEventListener('pageshow',back);
});
</script>"""


def login_page(step: str = "email", email: str = "", flash: str = "", nxt: str = "", err: bool = False) -> str:
    f = f"<p class='flash{' err' if err else ''}'>{escape(flash)}</p>" if flash else ""
    n = f"<input type=hidden name=next value='{escape(nxt)}'>"
    if step == "email":
        form = ("<h2>Sign in</h2><p class=muted>Owners and managers. Type your work email and Jimmy will email "
                "you a sign-in code. No password.</p>"
                f"<form method=post action='/dashboard/login'>{n}<input type=email name=email required autofocus "
                f"autocomplete=email placeholder='you@glensideauto.com' value='{escape(email)}'>"
                "<p><button>Email me a code</button></p></form>")
    else:
        form = (f"<h2>Check your email</h2><p class=muted>If <b>{escape(email)}</b> belongs to an owner or manager, "
                f"a 6-digit code is on its way. It works for {CODE_MINUTES} minutes.</p>"
                f"<form method=post action='/dashboard/login/verify'>{n}<input type=hidden name=email value='{escape(email)}'>"
                "<input name=code inputmode=numeric autocomplete=one-time-code maxlength=7 required autofocus "
                "placeholder='123456' style='letter-spacing:6px;text-align:center'>"
                f"<p><button>Sign in</button></p><p class=muted>This device stays signed in for {REMEMBER_DAYS} days.</p></form>"
                "<p><a href='/dashboard/login'>Use a different email</a></p>")
    return page("Jimmy dashboard", "Glenside Auto Sales · owners and managers",
                f"<div class='card login'>{f}{form}</div>" + ONE_PRESS)


def asks_page(j: "Jimmy", snap: Snapshot) -> str:
    from . import carpage, teamasks
    today = j.today()
    rows = []
    for a in sorted(teamasks.asks(j, status="open"), key=lambda a: (a["due_date"] or date.max, a["id"])):
        car = snap.car(a["car_id"]) if a["car_id"] else None
        where = (f"<a href='{escape(carpage.path(j.cfg, car))}'><b>{escape(car.stock)}</b></a><br><small>"
                 f"{escape(f'{car.year} {car.make} {car.model}')}</small>") if car else teamasks.gone_cell(j, a["car_id"])
        late = a["due_date"] and a["due_date"] < today
        due = (f"<span class='tag{' late' if late else ''}'>{fmt_date(a['due_date'])}"
               f"{' · ' + str((today - a['due_date']).days) + ' days over' if late else ''}</span>") if a["due_date"] else ""
        rows.append(f"<tr><td>{escape(a['to_person'])}</td><td>{escape(a['from_person'])}</td><td>{where}</td>"
                    f"<td>{escape(a['text'][:240])}</td><td>{due}</td></tr>")
    table = (f"<div class=tw><table><tr><th>Waiting on</th><th>Asked by</th><th>Car</th><th>Ask</th><th>Due</th></tr>"
             f"{''.join(rows)}</table></div>") if rows else "<p>No open asks.</p>"
    n_late = len(teamasks.overdue(j))
    return page("Team asks", f"Glenside Auto Sales · {fmt_date(today)} · {len(rows)} open · {n_late} overdue",
                f"<p class=muted>Every open @ask, soonest due first. People answer from their own list or the car page.</p>{table}")


def kintone_card(j: "Jimmy") -> str:
    """Kintone and messages: the read-only / live switch."""
    if j.cfg.read_only:
        return ("<div class=card id=kintone><h3 style='margin-top:0'>Kintone and messages: <span class=tag>Read-only</span></h3>"
                "<p>Jimmy reads the cars from Kintone and shows them here, but doesn't change anything in Kintone "
                "and doesn't send any texts or emails (sign-in codes still go out). Buttons that change things are off.</p>"
                "<form method=post action='/dashboard/owner' onsubmit=\"return confirm('Let Jimmy write to Kintone and "
                "start texting and emailing people?')\"><input type=hidden name=action value=read_only_off>"
                "<button>Go live: let Jimmy write and send</button></form></div>")
    return ("<div class=card id=kintone><h3 style='margin-top:0'>Kintone and messages: <span class='tag late'>Live</span></h3>"
            "<p>Jimmy writes to Kintone and sends texts and emails.</p>"
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=read_only_on>"
            "<button class=sec>Switch to read-only</button></form></div>")


def signin_card(j: "Jimmy", snap: Snapshot) -> str:
    """Who can sign in to the dashboard."""
    who = "".join(f"<tr><td>{escape(r['name'])}</td><td>{escape(r['role'])}</td><td>{escape(r['email'] or '-')}</td>"
                  f"<td><small>{escape(r['how'])}</small></td></tr>" for r in allowed_list(j, snap))
    return (f"<h3 id=signin>Who can sign in</h3><p class=muted>Owners and Managers on <a href='/dashboard/people'>People</a> with an email. "
            f"Roles are managed there (owners only) and apply on the person's next click. The Render list "
            f"JIMMY_OWNER_EMAILS is only a break-glass fallback.</p>"
            f"<div class=tw><table><tr><th>Name</th><th>Role</th><th>Email</th><th>From</th></tr>{who}</table></div>")


def signins_log(j: "Jimmy") -> str:
    """Dashboard sign-ins and edits, last 30 days."""
    evs = j.db.events(since=_now(j) - timedelta(days=30), kinds=["read_only_changed"], kind_prefix="dash_",
                      not_kinds=["dash_view"], last=150)
    erows = "".join(
        f"<tr><td><small>{local(j.cfg, e['ts']).strftime('%a %-m/%-d %-I:%M %p')}</small></td>"
        f"<td>{escape(e['person'] or (e['data'] or {}).get('email', ''))}</td><td>{escape(_what(e))}</td></tr>"
        for e in reversed(evs))
    return (f"<h3 id=signins>Sign-ins and edits (last 30 days)</h3><div class=tw><table><tr><th>When</th><th>Who</th><th>What</th></tr>"
            f"{erows or '<tr><td colspan=3>Nothing yet.</td></tr>'}</table></div>")


SIGNOUT_CARD = ("<div class=card id=signout><b>Lost phone or laptop?</b> Sign out every device. Everyone, you included, signs in again "
                "with a new code.<form method=post action='/dashboard/owner' style='margin-top:8px'>"
                "<input type=hidden name=action value=signout_all><button class=sec>Sign out every device</button></form></div>")


def links_card(j: "Jimmy", snap: Snapshot, vendors_only: bool = False) -> str:
    """Everyone's private page links, with New link (vendors_only: just the vendors, for Settings > Vendors)."""
    from . import board, carmap, todo
    links = [] if vendors_only else [("Recon board (shared)", board.BOARD, board.link(j)),
                                     ("Inventory map (shared)", "", carmap.link(j))]
    links += [] if vendors_only else [
        (p.name + (f" ({p.role})" if p.role else ""), p.name, todo.page_link(j.cfg, p.name, j.db))
        for p in sorted(snap.team, key=lambda x: x.name.lower()) if p.contact_status != "Inactive"]
    links += [(p.name + " (vendor)", p.name, todo.page_link(j.cfg, p.name, j.db))
              for p in sorted(snap.vendors, key=lambda x: x.name.lower()) if p.contact_status != "Inactive"]
    def full(url: str) -> str:
        # adapt() shortens this site's own links to dashboard paths; a &#47; keeps the real, shareable link intact
        # here (the browser reads it as "/"), so owners see, open and copy exactly what the person gets texted.
        return escape(url, quote=True).replace("://", ":&#47;&#47;", 1).replace("/", "&#47;")

    def row(label: str, name: str, url: str) -> str:
        u = full(url)
        view = (f"<a class=lnk-view href='{u}' target=_blank rel=noopener style='display:inline-block;background:#c62828;color:#fff;"
                f"border-radius:8px;padding:6px 12px;font-size:13px;font-weight:600;text-decoration:none'>View</a> "
                f"<button type=button class=sec data-url='{u}' onclick=\"navigator.clipboard.writeText(this.dataset.url)"
                f".then(()=>{{this.textContent='Copied'}})\">Copy</button>")
        who = "the shared recon board" if name == board.BOARD else name
        warn = (f"This resets {who}'s link. If they saved or bookmarked the old one, it will stop working. "
                "Jimmy sends the new link in the next morning text.")
        new = (f"<form method=post action='/dashboard/owner' data-warn='{escape(warn, quote=True)}' "
               f"onsubmit='return confirm(this.dataset.warn)'><input type=hidden name=action value=rotate>"
               f"<input type=hidden name=name value='{escape(name, quote=True)}'><button class=sec>New link</button></form>"
               if name else "")
        from . import vendorview
        vp = snap.person(name) if name else None
        if vp is not None and vp.kind == "vendor":  # View opens their real page (counts as them opening it)
            view += " " + vendorview.link(vp, "Preview")
        return (f"<tr><td>{escape(label)}</td><td><code>{u}</code></td>"
                f"<td class=lnk-acts style='white-space:nowrap'>{view}</td><td>{new}</td></tr>")
    lrows = "".join(row(*x) for x in links)
    head = "Vendors' private page links" if vendors_only else "Everyone's private page links"
    return (f"<h3 id=links>{head}</h3><p class=muted>View opens the person's page in a new tab; Copy puts "
            f"the link on your clipboard. For a vendor, Preview shows their page read-only (View counts as them "
            f"opening it). If a link leaks, tap New link: the old one stops working "
            f"and Jimmy uses the new one in the next morning text.</p>"
            f"<div class=tw><table><tr><th>Who</th><th>Link</th><th>Open</th><th>Reset</th></tr>{lrows}</table></div>")


def owner_page(j: "Jimmy", snap: Snapshot, flash: str = "", here: str = "") -> str:
    """Every owner setting on one long page (Settings > Advanced > All settings on one page).
    The grouped Settings home (settingshome.py) shows the same cards a few at a time."""
    from . import approvalrules, askpage, auctionsheet, consent, sheetsetup, walkaround
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    ro = ("<div class=card><a href='/dashboard/settings'>&larr; Settings</a> &nbsp;<b>On this page:</b> <a href='#kintone'>Kintone and messages</a> · <a href='#sheet'>Jimmy Lists sheet</a> · "
          "<a href='#fields'>Inventory fields (MMR at purchase, Purchase price, miles...)</a> · "
          "<a href='#approvals'>Estimate approvals</a> · <a href='#auction'>Auction sheet</a> · <a href='#ask'>Ask Jimmy and texting</a> · <a href='#consent'>Text consent</a> · <a href='#videos'>Walkaround videos</a> · <a href='#youtube'>YouTube</a> · "
          "<a href='#signin'>Who can sign in</a> · <a href='#links'>Private page links</a> · <a href='#tv'>TV recon board</a></div>"
          + kintone_card(j) + sheetsetup.settings_card(j) + _fields_card(j, snap)
          + approvalrules.settings_card(j, snap)
          + auctionsheet.settings_card(j, snap) + askpage.settings_card(j, here) + consent.settings_card(j)
          + walkaround.settings_card(j) + youtube_card(j))
    from . import tv
    body = f"{f}{ro}{signin_card(j, snap)}{signins_log(j)}{SIGNOUT_CARD}{links_card(j, snap)}{tv.settings_card(j)}"
    return page("All owner settings", "Glenside Auto Sales · owners only · every setting on one page", body)


FIELD_LABELS = {"stock": "Stock #", "vin": "VIN", "year": "Year", "make": "Make", "model": "Model & trim",
                "color": "Color", "miles": "Miles", "source": "Source (bought from)", "buyer": "Buyer",
                "purchase_price": "Purchase price", "mmr": "MMR at purchase"}


from .fields import field_list  # noqa: E402  (shared with the auction sheet)


def _fields_card(j: "Jimmy", snap: Snapshot) -> str:
    """Which Kintone Inventory field each car detail comes from, and which fields show in All
    vehicle details (Marc, Dec 13). Always pickable; one Apply saves and re-reads the cars."""
    raw = getattr(j, "kintone_raw", None)
    codes = field_list(j, snap)
    try:
        names = raw.labels() if raw is not None else {}
    except Exception:  # noqa: BLE001
        names = {}
    sample = dict(getattr(raw, "sample", {}) or {})
    for c in snap.cars:
        for k, v in (c.details or {}).items():
            sample.setdefault(k, str(v)[:30])

    def opt_text(c: str) -> str:
        nm = names.get(c, "")
        ex = sample.get(c, "")
        return (f"{nm} ({c})" if nm and nm != c else c) + (f": {ex}" if ex else "")
    import json as _json
    from datetime import datetime as _dt
    try:
        lr = _json.loads(j.db.get("setting:fields_last") or "{}")
        fresh_result = (j.now() - _dt.fromisoformat(lr["at"])).total_seconds() < 120
    except (ValueError, KeyError, TypeError):
        lr, fresh_result = {}, False
    last = lr.get("msg", "")
    last_html = f"<p class=flash>{escape(last)}</p>" if last else ""
    if not codes:
        why = []
        if raw is None:
            why.append("Jimmy isn't connected to Kintone (JIMMY_FAKE is on, or Kintone settings are missing in Render)")
        else:
            app_id = getattr(getattr(raw, "cfg", None), "kintone_car_app", "") or "blank"
            why.append(f"Inventory app id: {app_id}")
            why.append(f"open cars read just now: {len(snap.cars)}")
            if getattr(raw, "form_error", ""):
                why.append(f"field list: {raw.form_error}")
            if getattr(raw, "probe_error", ""):
                why.append(f"reading one record: {raw.probe_error}")
        return ("<div class=card id=fields><h3 style='margin-top:0'>Inventory fields</h3>" + last_html
                + "<p class=muted>Jimmy couldn't get the list of fields from your Inventory app. What Jimmy saw:</p><ul>"
                + "".join(f"<li>{escape(w)}</li>" for w in why) + "</ul><p class=muted style='font-size:13px'>Usually "
                "this means KINTONE_CAR_APP_ID in Render isn't the Inventory app, or the Jimmy API token can't view "
                "its records (Kintone: Inventory app &gt; App settings &gt; API Token, tick View records, Save, then "
                "Update App).</p><form method=post action='/dashboard/owner'><input type=hidden name=action "
                "value=apply_fields><button>Reload fields from Kintone</button></form></div>")
    used_map = getattr(raw, "used", {}) or {}
    order = sorted(codes, key=lambda c: (names.get(c) or c).lower())
    rows = []
    for name, label in FIELD_LABELS.items():
        used = used_map.get(name, "")
        vals = [str(getattr(c, name)) for c in snap.cars if getattr(c, name) not in (None, "")]
        ex = ", ".join(list(dict.fromkeys(vals))[:3])
        picked = j.cfg.field_picks.get(name, "")
        opts = "<option value=''>Let Jimmy find it</option>" + "".join(
            f"<option value='{escape(c, quote=True)}'{' selected' if c == picked else ''}>{escape(opt_text(c))}</option>"
            for c in order)
        state = (f"from <code>{escape(names.get(used) or used)}</code> · {len(vals)} of {len(snap.cars)} cars filled"
                 + (f" · e.g. {escape(ex)}" if ex else "")) if used else (
            f"picked <code>{escape(names.get(picked) or picked)}</code>, applies on the next read" if picked
            else "<span class='tag late'>not found</span>")
        rows.append(f"<tr><td><b>{label}</b></td><td>{state}</td><td><select name='{name}'>{opts}</select></td></tr>")
    prow = _purchase_rows(j, snap, raw, names, order, opt_text)
    hidden = j.cfg.hidden_fields
    boxes = "".join(
        f"<label style='display:block;margin:4px 0'><input type=checkbox name=show value='{escape(c, quote=True)}'"
        f"{'' if c in hidden else ' checked'}> {escape(opt_text(c))}</label>" for c in order)
    shown = sum(1 for c in codes if c not in hidden)
    form_n, rec_n = len(getattr(raw, "form_codes", []) or []), len(getattr(raw, "codes", []) or [])
    err = getattr(raw, "form_error", "") or ""
    src = (f"<p class=muted style='font-size:12px'>Field list: {form_n} from the Inventory app's form, {rec_n} seen on "
           f"cars, {len(codes)} in all."
           + (f" Couldn't read the form: {escape(err)}. Give the Jimmy API token permission to read the app "
              "(Kintone: App settings &gt; API Token)." if err else "") + "</p>")
    mmr_used = used_map.get("mmr") or j.cfg.field_picks.get("mmr", "")
    peek = f"MMR at purchase: {escape(names.get(mmr_used) or mmr_used) if mmr_used else 'not found'}"
    return (f"<details class=card id=fields{' open' if fresh_result else ''}><summary style='cursor:pointer'><b style='font-size:17px'>Inventory fields</b> "
            f"<span class=muted style='font-size:13px'>{len(codes)} fields · {peek} · tap to open</span></summary>"
            + last_html + "<p class=muted>Where Jimmy reads each "
            "detail in your Inventory app, and which fields show on car pages. Change anything, then tap Apply: Jimmy "
            "saves it and reads the cars again right away.</p>"
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=apply_fields>"
            f"<div class=tw><table><tr><th>Detail</th><th>Now</th><th>Field</th></tr>{''.join(rows)}</table></div>"
            "<h4 id=purchase-fields style='margin:16px 0 4px'>Purchase info (check-in, final inspection and car page)</h4>"
            "<p class=muted style='margin-top:0'>The Purchase Type section of your Inventory app. Jimmy finds each one by "
            "its name; pick a field if it found the wrong one. Read only: Jimmy never changes these. Vendors never see them.</p>"
            f"<div class=tw><table><tr><th>Detail</th><th>Now</th><th>Field</th></tr>{prow}</table></div>"
            "<details style='margin-top:14px'><summary style='cursor:pointer;font-weight:600'>Fields shown in All vehicle "
            f"details ({shown} of {len(codes)})</summary><p class=muted>Untick a field to remove it from the car "
            "page's All vehicle details and from search. This only hides it in Jimmy: nothing is deleted or "
            f"changed in your Inventory app, and you can tick it again any time.</p>{boxes}</details>"
            f"<p><button>Apply</button></p></form>{src}</details>")


def _purchase_rows(j: "Jimmy", snap: Snapshot, raw: Any, names: dict, order: list[str], opt_text: Any) -> str:
    """One row per Purchase Type item (purchase.py): where Jimmy reads it now, how many cars have it, a picker."""
    from . import purchase
    used = getattr(raw, "purchase_codes", {}) or {}
    files = sorted(set(getattr(raw, "file_codes", []) or []), key=lambda c: (names.get(c) or c).lower())
    rows = []
    for key, label, is_file, *_ in purchase.ITEMS:
        picked = j.cfg.purchase_picks.get(key, "")
        code = used.get(key, "") or picked
        n = sum(1 for c in snap.cars if (c.purchase or {}).get(key))
        state = (f"from <code>{escape(names.get(code) or code)}</code> · {n} of {len(snap.cars)} cars filled"
                 if code else "<span class='tag late'>not found</span>")
        choices = files if is_file else order
        if picked and picked not in choices:
            choices = [picked] + list(choices)
        opts = "<option value=''>Let Jimmy find it</option>" + "".join(
            f"<option value='{escape(c, quote=True)}'{' selected' if c == picked else ''}>{escape(opt_text(c))}</option>"
            for c in choices)
        rows.append(f"<tr><td><b>{escape(label)}</b>{' <small class=muted>(file)</small>' if is_file else ''}</td>"
                    f"<td>{state}</td><td><select name='p_{key}'>{opts}</select></td></tr>")
    return "".join(rows)


def _what(e: dict) -> str:
    d = e.get("data") or {}
    k = e["kind"]
    return {
        "dash_signin": f"signed in ({d.get('role', '')}) · {d.get('ip', '')}",
        "dash_code_sent": "asked for a sign-in code",
        "dash_code_rejected": f"code not accepted ({d.get('reason', '')}) · {d.get('email', '')}",
        "dash_code_limited": "too many codes asked for this hour",
        "dash_code_failed": f"code email failed: {d.get('error', '')}",
        "dash_denied": f"not an owner or manager email: {d.get('email', '')}",
        "dash_signout": "signed out",
        "dash_fields_picked": "picked fields for car details",
        "dash_fields_hidden": f"hid {len(d.get('hidden', []))} fields from All vehicle details",
        "read_only_changed": "switched Jimmy to " + ("read-only" if d.get("read_only") else "live"),
        "dash_signout_all": "signed out every device",
        "dash_edit": f"{d.get('page', '')}: {d.get('action', '') or 'saved'}"
                     + (f" · car {e['car_id']}" if e.get("car_id") else ""),
        "dash_link_rotated": f"new page link for {d.get('name', '')}",
        "vendor_preview": f"viewed as vendor: {d.get('vendor', '')} ({d.get('view', '')}"
                          + (", sample cars)" if d.get("sample") else ")"),
    }.get(k, k)


# ---- routes --------------------------------------------------------------------------------
def register(app: "FastAPI", j: "Jimmy") -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    from . import auction, board, carmap, carpage, cover, people, scorecard, search, speed, todo
    from . import roadmap as _roadmap
    from . import savedpages as _saved
    _roadmap.use(j.db)
    _saved.install(app, j)  # a save shows on the recon board right away
    speed.install(app)  # one database read per kind of question while a page is drawn

    def ip_ua(req: Request) -> tuple[str, str]:
        ip = (req.headers.get("x-forwarded-for", "").split(",")[0].strip()
              or (req.client.host if req.client else ""))
        return ip[:64], req.headers.get("user-agent", "")[:200]

    def current(req: Request):
        snap = j.k.snapshot()
        return snap, user_from_cookie(j, snap, req.cookies.get(COOKIE, ""))

    def roles_locations() -> list[str]:
        from . import roles
        return roles.locations(j)

    def need(req: Request, owner: bool = False):
        snap, u = current(req)
        if u is None:
            nxt = req.url.path + (f"?{req.url.query}" if req.url.query else "")
            raise HTTPException(303, headers={"Location": f"/dashboard/login?next={quote(nxt)}"})
        if owner and not u.owner:
            raise HTTPException(404)
        if req.method == "POST" and u.billing and not (
                req.url.path in BILLING_POSTS or req.url.path.startswith(BILLING_POST_PREFIXES)
                or re.fullmatch(r"/dashboard/car/[^/]+/[^/]+/(act|cost)", req.url.path)):
            m = re.match(r"/dashboard/car/[^/]+/[^/]+", req.url.path)
            raise HTTPException(303, headers={"Location": f"{m.group(0) if m else '/dashboard/search'}?msg={quote(BILLING_NO)}"})
        if u.arb_only and not arb_may(u, req.method, req.url.path):
            raise HTTPException(303, headers={"Location": "/dashboard" + u.arb_pages[0]})
        if req.method == "GET":
            j.db.log("dash_view", person=u.name, actor=u.name, path=req.url.path, email=u.email)
        return snap, u

    async def form_of(req: Request) -> dict[str, str]:
        return {k: str(v) for k, v in (await req.form()).items()}

    def edited(u: User, page_: str, form: dict, req: Request, car_id: str | None = None) -> None:
        ip, ua = ip_ua(req)
        j.db.log("dash_edit", person=u.name, actor=u.name, car_id=car_id, email=u.email, page=page_,
                 action=form.get("action", ""), fields={k: v for k, v in form.items() if k not in ("me", "sold_price")}, ip=ip)

    def me(u: User) -> str:
        return todo.code(j.cfg, u.name, j.db)

    def safe_next(n: str) -> str:
        return n if n.startswith("/dashboard") and "//" not in n and "\\" not in n else "/dashboard"

    def go(path: str, msg: str = "") -> RedirectResponse:
        path, hash_, frag = path.partition("#")  # the message goes before #section, or the browser drops it
        sep = "&" if "?" in path else "?"
        return RedirectResponse(path + (f"{sep}msg={quote(msg[:1500])}" if msg else "") + hash_ + frag, status_code=303)

    H = HTMLResponse

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/dashboard", status_code=303)

    # -- sign in / out --
    @app.get("/dashboard/login", response_class=H)
    def login_form(req: Request, next: str = "", msg: str = "", e: str = "") -> str:
        _, u = current(req)
        if u is not None:
            raise HTTPException(303, headers={"Location": safe_next(next)})
        return login_page("email", _norm(e)[:200], flash=msg, nxt=next)  # e: filled in from the welcome email

    @app.post("/dashboard/login", response_class=H)
    async def login_send(req: Request) -> str:
        form = await form_of(req)
        email = _norm(form.get("email", ""))[:200]
        ip, ua = ip_ua(req)
        send_code(j, email, ip, ua)
        return login_page("code", email, nxt=form.get("next", ""))

    @app.get("/dashboard/login/verify", response_class=H)
    def login_link(e: str = "", c: str = "") -> str:
        # A button, not an automatic sign-in: email scanners open links too.
        return page("Jimmy dashboard", "Glenside Auto Sales · owners and managers",
                    f"<div class='card login'><h2>Sign in as {escape(e)}?</h2>"
                    f"<form method=post action='/dashboard/login/verify'><input type=hidden name=email value='{escape(e)}'>"
                    f"<input type=hidden name=code value='{escape(c)}'><button>Sign in on this device</button></form></div>" + ONE_PRESS)

    @app.post("/dashboard/login/verify")
    async def login_verify(req: Request) -> Response:
        form = await form_of(req)
        ip, ua = ip_ua(req)
        u = check_code(j, form.get("email", ""), form.get("code", ""), ip, ua)
        if u is None:
            return H(login_page("code", _norm(form.get("email", "")), "That code didn't work. Check the newest email, "
                                "or start over for a new code.", form.get("next", ""), err=True), status_code=400)
        dest = safe_next(form.get("next", "")) if form.get("next") else ("/dashboard/home" if u.owner else "/dashboard")
        r = RedirectResponse(dest, status_code=303)
        r.set_cookie(COOKIE, cookie_for(j, u.email), max_age=REMEMBER_DAYS * 86400, httponly=True, samesite="lax",
                     secure=j.cfg.public_base_url.startswith("https"), path="/")
        return r

    @app.post("/dashboard/logout")
    def logout(req: Request) -> Response:
        _, u = current(req)
        if u is not None:
            sign_out(j, u)
        r = RedirectResponse("/dashboard/login?msg=" + quote("Signed out."), status_code=303)
        r.delete_cookie(COOKIE, path="/")
        return r

    # -- pages --
    @app.get("/dashboard", response_class=H)
    def overview(req: Request, loc: str = "", msg: str = "", refresh: str = "") -> Any:
        from . import assign, boardmove, procloc, savedpages
        snap, u = need(req)
        can_move = assign.can_manage(j, u.person)
        if refresh:
            savedpages.of(j).work_out("board")
            return RedirectResponse("/dashboard", status_code=303)
        view, chips = procloc.board_filter(j, snap, loc)  # one location's cars (Marc, Dec 17)
        from . import training
        if view is snap:  # all locations: the saved copy (Marc, Dec 22); worked out now after a change made here
            html = savedpages.of(j).show("board", me(u), now=bool(msg), saved=req.cookies.get(savedpages.COOKIE, ""))
            if msg:
                html = html.replace("<main>", f"<main><p style='background:#e8f5e9;color:#1b5e20;padding:10px;"
                                              f"border-radius:8px'>{escape(msg)}</p>", 1)
        else:
            html = board.render(j, view, me=me(u), msg=msg, can_move=can_move)
        if not can_move:  # the saved copy is made for people who can drag cars
            html = boardmove.view_only(html)
        page_ = html.replace("<main>", "<main>" + training.page_link("board"), 1)
        return adapt(j, page_.replace("<div class=cols-h>", chips + "<div class=cols-h>", 1), u, "")

    @app.get("/dashboard/locations", response_class=H)
    def locations_page(req: Request, days: int = 90) -> str:
        from . import procloc
        snap, u = need(req)
        return adapt(j, page("Locations", "Glenside Auto Sales · each car counts at the location that checked it in",
                             procloc.page(j, snap, days)), u, "/locations")

    @app.get("/dashboard/videos", response_class=H)
    def video_stats_page(req: Request, days: int = 30, who: str = "", v: str = "") -> str:
        from . import watchstats  # Reports > Training video views (Marc, Dec 21), owners only
        snap, u = need(req, owner=True)
        return adapt(j, page("Training video views", "Glenside Auto Sales · who watched the training videos",
                             watchstats.page(j, snap, days, who, v)), u, "/videos")

    @app.post("/dashboard/videos/youtube")
    def video_stats_youtube(req: Request):
        from . import watchstats  # "Bring in YouTube numbers now" (owners)
        _, u = need(req, owner=True)
        try:
            msg = watchstats.youtube_import(j, u.name)
        except Exception as e:  # noqa: BLE001
            msg = f"YouTube numbers failed: {e}"[:300]
        j.db.log("youtube_stats_by_hand", person=u.name, actor=u.name, result=msg[:300])
        return RedirectResponse("/dashboard/videos", status_code=303)

    @app.get("/dashboard/home", response_class=H)
    def owner_home(req: Request, refresh: str = "") -> Any:
        from . import savedpages
        snap, u = need(req, owner=True)
        if refresh:
            savedpages.of(j).work_out("home")
            return RedirectResponse("/dashboard/home", status_code=303)
        return adapt(j, _vid(savedpages.of(j).show("home", saved=req.cookies.get(savedpages.COOKIE, "")), "ownerhome"), u, "/home")

    @app.get("/dashboard/activity", response_class=H)
    def activity(req: Request, show: str = "", who: str = "", days: int = 7, hq: str = "", htype: str = "",
                 start: str = "", end: str = "", limit: int = 150) -> str:
        from . import owner
        snap, u = need(req, owner=True)
        return adapt(j, owner.activity(j, snap, htype or show, who, days, hq, start, end, limit=limit,
                                       query=req.url.query), u, "/activity")

    @app.get("/dashboard/board")
    def overview_alias() -> RedirectResponse:
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/dashboard/search", response_class=H)
    def find(req: Request, q: str = "") -> str:
        snap, u = need(req)
        c = me(u)
        return adapt(j, search.render(j, snap, u.person, q, f"/t/{c}/search", f"/t/{todo.code(j.cfg, board.BOARD, j.db)}",
                                      me=c), u, "/search")

    def car_of(snap: Snapshot, c: str, vin: str):
        car = carpage.find(j.cfg, snap, c, vin)
        if not car:
            raise HTTPException(404)
        return car

    def any_car(snap: Snapshot, c: str, vin: str):
        """A sold car too (soldcar.py): for its page and its files. Everything that saves uses car_of."""
        from . import soldcar
        car = soldcar.get(j, snap, c, vin)
        if not car:
            raise HTTPException(404)
        return car

    @app.get("/dashboard/car/{c}/{vin}", response_class=H)
    def car(req: Request, c: str, vin: str, msg: str = "", hq: str = "", htype: str = "") -> str:
        snap, u = need(req)
        return adapt(j, carpage.render(j, snap, any_car(snap, c, vin), f"/car/{c}/{vin}", u.person, me(u), msg, hq, htype),
                     u, "/search")

    @app.post("/dashboard/car/{c}/{vin}/act")
    async def car_act(req: Request, c: str, vin: str) -> Response:
        from . import soldcar
        snap, u = need(req)
        car_ = any_car(snap, c, vin)
        form = await form_of(req)
        if soldcar.is_sold(car_) and form.get("action", "") not in soldcar.ACTIONS:
            return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(soldcar.view_note(car_))}", status_code=303)
        if u.billing and form.get("action", "") not in BILLING_CAR_ACTIONS:
            return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(BILLING_NO)}", status_code=303)
        edited(u, "car", form, req, car_.id)
        msg, anchor = carpage.act(j, snap, car_, u.person, form)
        return go(f"/dashboard/car/{c}/{vin}", msg + "​") if False else RedirectResponse(
            f"/dashboard/car/{c}/{vin}?msg={quote(msg[:300])}{anchor}", status_code=303)

    @app.post("/dashboard/car/{c}/{vin}/cost")
    async def car_cost(req: Request, c: str, vin: str) -> Response:
        """Add or void a small recon cost from the car page on the dashboard (jimmy/costs.py decides who may)."""
        from . import costs
        snap, u = need(req)
        car_ = car_of(snap, c, vin)
        form, files = await costs._form_files(req)
        # kept in the History log, not on the car's history: the cost line logs itself there ("Cost added")
        edited(u, "car", {**form, "action": "cost_" + form.get("action", ""), "car": car_.stock}, req)
        msg = costs.act(j, snap, u.person, form, files, car=car_)
        return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(('Costs: ' + msg)[:600])}#costs", status_code=303)

    @app.get("/dashboard/car/{c}/{vin}/cost/{lid}")
    def car_cost_receipt(req: Request, c: str, vin: str, lid: int) -> Response:
        from . import costs
        snap, _u = need(req)
        car_ = any_car(snap, c, vin)
        x = costs.get(j, lid)
        if x is None or x["car_id"] != car_.id:
            raise HTTPException(404)
        return costs._file_response(j, x)

    from . import carmoney  # purchase and floor plan card: price, dates, principal, buyer's order, title (Dec 21)
    carmoney.register(app, j, need, car_of, edited, any_car)
    from . import automail  # the copy of a NextGear or Manheim email on its car
    automail.register(app, j, need, any_car)

    @app.post("/dashboard/car/{c}/{vin}/inspect")
    async def car_inspect(req: Request, c: str, vin: str) -> Response:
        from . import inspections
        from .app import _multipart
        snap, u = need(req)
        car_ = car_of(snap, c, vin)
        form, files = await _multipart(req)
        edited(u, "inspection", form, req, car_.id)
        _, msg = inspections.save(j, snap, car_, u.person, form.get("kind", ""), form, files)
        return RedirectResponse(f"/dashboard/car/{c}/{vin}?msg={quote(msg[:600])}#iflash", status_code=303)

    @app.post("/dashboard/car/{c}/{vin}/video/start")
    async def car_video_start(req: Request, c: str, vin: str) -> Response:
        """Final inspection from the dashboard: one-time Cloudflare upload link (jimmy/walkaround.py)."""
        from fastapi.responses import JSONResponse
        from . import inspections, walkaround
        snap, u = need(req)
        car_ = car_of(snap, c, vin)
        if not inspections.can_inspect(j, u.person, inspections.FINAL):
            raise HTTPException(403)
        try:
            body = await req.json()
            size = int(body.get("size") or 0)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(400)
        return JSONResponse(await run_in_threadpool(
            walkaround.start, j, car_, u.name, size, str(body.get("name", ""))[:200],
            str(body.get("replaces") or "")[:64], body.get("about")))

    @app.get("/dashboard/car/{c}/{vin}/photo/{photo_id}")
    def car_photo(req: Request, c: str, vin: str, photo_id: int) -> Response:
        snap, _ = need(req)
        car_ = any_car(snap, c, vin)
        row = next((x for x in j.db.photos(car_id=car_.id) if x["id"] == photo_id), None)
        if not row:
            raise HTTPException(404)
        return Response(j.photo_store.get(row["storage_key"]), media_type=row["content_type"])

    @app.get("/dashboard/car/{c}/{vin}/kfile/{item}/{idx}")
    def car_kfile(req: Request, c: str, vin: str, item: str, idx: int) -> Response:
        from . import carmoney, purchase
        snap, u = need(req)
        if item in purchase.MONEY_KEYS and not carmoney.can_see(j, u.person):
            raise HTTPException(404)
        return purchase.response(purchase.file_for(j, any_car(snap, c, vin), item, idx))

    @app.get("/dashboard/car/{c}/{vin}/est/{est_id}")
    def car_est(req: Request, c: str, vin: str, est_id: int) -> Response:
        snap, _ = need(req)
        car_ = any_car(snap, c, vin)
        est = next(iter(j.db.estimates(id=[est_id])), None)
        if not est or est["car_id"] != car_.id or not est["file_key"]:
            raise HTTPException(404)
        ctype = "application/pdf" if est["file_key"].endswith(".pdf") else "image/jpeg"
        return Response(j.photo_store.get(est["file_key"]), media_type=ctype)

    @app.get("/dashboard/car/{c}/{vin}/bill/{doc_id}")
    def car_bill(req: Request, c: str, vin: str, doc_id: int) -> Response:
        from . import bills
        snap, _ = need(req)
        got = bills.file_for_car(j, any_car(snap, c, vin), doc_id)
        if got is None:
            raise HTTPException(404)
        return Response(got[0], media_type=got[1])

    @app.get("/dashboard/map", response_class=H)
    def inv_map(req: Request) -> str:
        snap, u = need(req)
        from . import training
        line = training.slim_link("map", "the map").replace("<p ", "<span ", 1).replace("</p>", "</span>")
        return adapt(j, carmap.render(j, snap).replace("<div class=bar>", "<div class=bar>" + line, 1), u, "/map")

    @app.get("/dashboard/vendors", response_class=H)
    def vendors(req: Request, days: int = 90) -> str:
        snap, u = need(req)
        c = me(u)
        return adapt(j, scorecard.render(j, snap, days, f"/t/{c}/vendors", me=c), u, "/vendors")

    @app.get("/dashboard/people", response_class=H)
    def people_get(req: Request, msg: str = "", bad: int = 0, role: str = "", loc: str = "") -> str:
        snap, u = need(req)
        from . import training
        page_ = people.render(j, snap, u.person, f"/t/{me(u)}", msg, owner=u.owner, bad=bool(bad), role_f=role, loc_f=loc)
        return adapt(j, page_.replace("<main>", "<main>" + training.page_link("people"), 1), u, "/people")

    @app.post("/dashboard/people")
    async def people_post(req: Request) -> Response:
        snap, u = need(req)
        data = await req.form()
        form = {k: str(v) for k, v in data.items()}
        edited(u, "people", form, req)
        act = form.get("action", "")
        if act == "welcome":  # Resend welcome (jimmy/welcome.py): owners only
            from . import welcome
            if not u.owner:
                raise HTTPException(404)
            ok, msg = welcome.resend(j, snap, u.person, form.get("who", ""))
            return go("/dashboard/people" + ("" if ok else "?bad=1"), msg)
        if act in ("roles_locations", "roles_dept_types", "procloc_fill"):  # owners only (jimmy/roles.py, procloc.py)
            from . import procloc, roles
            if not u.owner:
                raise HTTPException(404)
            if act == "roles_locations":
                return go("/dashboard/people#roles", roles.save_locations(j, u.person, form.get("locs", ""),
                                                                         form.get("aliases", "")))
            if act == "roles_dept_types":
                return go("/dashboard/people#roles", roles.save_dept_types(j, u.person, form))
            done, left = procloc.backfill(j, snap, u.person, go=True)
            return go("/dashboard/people#roles", f"Set the processing location on {len(done)} cars from where they are now. "
                      f"{len(left)} cars aren't at one of our locations: they get theirs at check-in or on the car page.")
        if act in ("contact", "add_person", "contact_reset", "delete_person", "restore"):  # owners only
            from . import teamedits
            if not u.owner:
                raise HTTPException(404)
            if act == "delete_person":
                ok, msg = teamedits.delete(j.db, snap, u.person, form.get("who", ""), form.get("confirm", ""))
                return go("/dashboard/people" + ("" if ok else "?bad=1"), msg)
            if act == "restore":
                ok, msg = teamedits.restore(j.db, snap, u.person, form.get("who", ""))
                return go("/dashboard/people" + ("" if ok else "?bad=1"), msg)
            if act == "contact_reset":
                return go("/dashboard/people", teamedits.reset(j.db, snap, u.person, form.get("who", "")))
            from . import consent
            if act == "add_person":
                consent.baseline(j, snap)  # the first time, everyone already listed counts as seen (not this new person)
            ok, msg = teamedits.save(j.db, snap, u.person, form.get("who", ""), form.get("mobile", ""),
                                     form.get("email", ""), form.get("role", ""), active=form.get("active") == "1",
                                     add=act == "add_person",
                                     tags=people.tags_from_form([str(x) for x in data.getlist("rt")])
                                     if form.get("rt_form") else None, locations=roles_locations())
            if ok and act == "add_person":
                try:
                    snap2 = j.k.snapshot()
                    new = snap2.person(form.get("who", ""))
                    if new is not None and (new.email or "").strip():  # one welcome email, consent link inside
                        from . import welcome
                        _ok, m = welcome.send(j, snap2, new, u.person.name, with_consent=consent.auto_on(j.db))
                        msg += " " + m
                    elif consent.auto_send(j, snap2):
                        msg += " Jimmy sent them a link to sign text consent."
                except Exception as e:  # noqa: BLE001
                    j.db.log("consent_auto_failed", error=repr(e)[:500])
            return go("/dashboard/people" + ("" if ok else "?bad=1"), msg)
        who = snap.person(form.get("who", ""))
        if who is None or who.kind != "team":
            raise HTTPException(404)
        if form.get("action") == "morning_time":  # managers and owners (Marc, Dec 21)
            from . import teamtexts
            return go("/dashboard/people", teamtexts.set_morning(j, who, u.person, form.get("hour", "")))
        if form.get("action") == "prompt_perm":  # Ask Jimmy: owners only
            from . import askjimmy
            try:
                return go("/dashboard/people", askjimmy.set_permission(j, who, u.person, form.get("on") == "1"))
            except PermissionError:
                raise HTTPException(404)
        msg = people.save(j, who, u.person, form.get("title", ""), [str(x) for x in data.getlist("focus")],
                          form.get("notes", ""),
                          [str(x) for x in data.getlist("inspects")] if form.get("inspects_form") else None)
        return go("/dashboard/people", msg)

    @app.get("/dashboard/cover", response_class=H)
    def cover_get(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        return adapt(j, cover.render(j, snap, u.person, f"/t/{me(u)}", msg), u, "/cover")

    @app.post("/dashboard/cover")
    async def cover_post(req: Request) -> Response:
        _, u = need(req)
        form = await form_of(req)
        edited(u, "cover", form, req)
        return go("/dashboard/cover", cover.act(j, u.person, form))

    @app.get("/dashboard/auction", response_class=H)
    def auction_get(req: Request, sale: str = "") -> str:
        snap, u = need(req)
        try:
            day = date.fromisoformat(sale) if sale else None
        except ValueError:
            day = None
        from . import training
        page_ = auction.render(j, snap, day, f"/t/{me(u)}" if u.on_sheet else "", csv_base="/dashboard",
                               edit=u.role in ("Owner", "Manager"))
        yt = ("<p class=noprint style='font-size:14px'><a href='/dashboard/auction/youtube"
              + (f"?sale={day.isoformat()}" if day else "") + "'>&#9654; Walkaround videos for YouTube</a>: "
              "download each passing car's full video and save its YouTube link.</p>") if u.owner else ""
        reg = ("<p class=noprint style='font-size:14px'><a href='/dashboard/auction/register"
               + (f"?sale={day.isoformat()}" if day else "") + "'><b>Register run list</b></a>: the Excel file that tells the "
               "auction which cars we're running.</p>")
        page_ = page_.replace("<main>", "<main><div class=noprint>" + training.page_link("auction") + reg + yt + "</div>", 1)
        return adapt(j, page_, u, "/auction")

    from . import nosale, runmove, runorder, walkyt
    runorder.register(app, j, need)  # drag or number the cars (Marc, Dec 22)
    runmove.register(app, j, need)  # move a car to another sale, with a note
    nosale.register(app, j, need, go, edited)  # the cars that didn't sell, all to the next sale
    walkyt.register(app, j, need, adapt, go)

    @app.get("/dashboard/auction/videos.csv")
    def auction_videos_csv(req: Request, sale: str = "") -> Response:
        from . import walkaround
        snap, _u = need(req)
        try:
            day = date.fromisoformat(sale) if sale else auction.sale_for(j)
        except ValueError:
            day = auction.sale_for(j)
        return Response(walkaround.csv_for(j, runorder.cars(j, snap, day)[0]), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="walkaround-videos-{day:%Y-%m-%d}.csv"'})

    @app.get("/dashboard/auction-sheet", response_class=H)
    def auction_sheet_get(req: Request, sale: str = "", msg: str = "") -> str:
        """Thursday 8 PM auction sheet (Marc, Dec 13): owners only (buy prices, floor)."""
        from . import auctionsheet
        snap, u = need(req, owner=True)
        try:
            day = date.fromisoformat(sale) if sale else None
        except ValueError:
            day = None
        sheet = auctionsheet.build(j, snap, day)
        flash = f"<p class=flash>{escape(msg)}</p>" if msg else ""
        return adapt(j, page(sheet.title, "Glenside Auto Sales · emailed at 8 PM the night before each sale",
                             flash + auctionsheet.page_body(j, snap, sheet, u.owner)), u, "/auction-sheet")

    @app.get("/dashboard/auction-sheet.pdf")
    def auction_sheet_pdf(req: Request, sale: str = "") -> Response:
        from . import auctionsheet
        snap, u = need(req, owner=True)
        try:
            day = date.fromisoformat(sale) if sale else None
        except ValueError:
            day = None
        sheet = auctionsheet.build(j, snap, day)
        return Response(auctionsheet.pdf(sheet, j.cfg), media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{sheet.filename}"'})

    @app.post("/dashboard/auction-sheet")
    async def auction_sheet_post(req: Request) -> Response:
        from . import auctionsheet
        snap, u = need(req, owner=True)
        form = await form_of(req)
        edited(u, "auction-sheet", form, req)
        msg = auctionsheet.act(j, snap, form, u.name, u.email or u.person.email)
        sale = form.get("sale", "")
        if form.get("back") == "owner":
            return go("/dashboard/owner", msg)
        return go("/dashboard/auction-sheet" + (f"?sale={quote(sale)}" if sale else ""), msg)

    @app.get("/dashboard/asks", response_class=H)
    def asks_get(req: Request) -> str:
        snap, u = need(req)
        return adapt(j, asks_page(j, snap), u, "/asks")

    @app.get("/dashboard/my", response_class=H)
    def my_list(req: Request, msg: str = "") -> str:
        snap, u = need(req)
        if not u.on_sheet:
            return adapt(j, page("My list", "Glenside Auto Sales", "<p>You'll get your own daily list once you're on "
                                 "the Team tab of the Jimmy Lists sheet.</p>"), u, "/my")
        return adapt(j, todo.render(j, snap, u.person, f"/t/{me(u)}", msg), u, "/my")

    @app.post("/dashboard/act")
    async def my_act(req: Request) -> Response:
        snap, u = need(req)
        if not u.on_sheet:
            raise HTTPException(404)
        data = await req.form()
        fields, files_by = {}, {}
        for k, v in data.multi_items():
            if hasattr(v, "read"):
                from . import imagefix
                got = await imagefix.read_upload(v, k)  # HEIC -> JPEG, photos shrunk (paper kept readable)
                if got:
                    files_by.setdefault(k, []).append(got)
            else:
                fields[k] = str(v)
        edited(u, "my list", fields, req)
        return go("/dashboard/my", todo.act(j, u.person, fields.get("task", ""), fields.get("action", ""), fields, files_by))

    @app.get("/dashboard/photo/{photo_id}")
    def my_photo(req: Request, photo_id: int) -> Response:
        _, _u = need(req)
        row = next((x for x in j.db.photos() if x["id"] == photo_id), None)
        if not row:
            raise HTTPException(404)
        return Response(j.photo_store.get(row["storage_key"]), media_type=row["content_type"])

    @app.get("/dashboard/file/est:{est_id}")
    def my_est(req: Request, est_id: int) -> Response:
        _, _u = need(req)
        est = next(iter(j.db.estimates(id=[est_id])), None)
        if not est or not est["file_key"]:
            raise HTTPException(404)
        ctype = "application/pdf" if est["file_key"].endswith(".pdf") else "image/jpeg"
        return Response(j.photo_store.get(est["file_key"]), media_type=ctype)

    from . import askpage, reportbuilder
    askpage.register(app, j, need, go, edited)
    reportbuilder.register(app, j, need, go, edited)
    from . import consent
    consent.register(app, j, need, go, ip_ua)
    from . import agreement  # vendor agreement + insurance certificates (signed on the same /c/ link)
    agreement.register(app, j, need, go)
    from . import vendorview  # View as vendor: a vendor's screens, read-only (owners and managers)
    vendorview.register(app, j, need)
    from . import bills
    bills.register(app, j, need, go, edited)
    from . import arbitration  # Office > Purchase ARB (owners and managers)
    arbitration.register(app, j, need, go, edited)
    from . import arbimport  # Office > Purchase ARB: bring in a Kintone Purchase ARB report (Dec 21)
    arbimport.register(app, j, need, go, edited)
    from . import crtrack  # Office > CR tracker: which cars on a run need a CR or a new one (Dec 21)
    crtrack.register(app, j, need, go, edited)
    from . import carreports  # Office > Carfax & CRs: the reports in Google Drive (Dec 22)
    carreports.register(app, j, need, go, edited)
    from . import crdrop  # Office > CR drops: sale CR lower than the CR we bought on (Dec 18)
    crdrop.register(app, j, need, go, edited)
    from . import salearb  # Office > Sales ARB: cars a buyer arbitrated after we sold them (Dec 21)
    salearb.register(app, j, need, go, edited)
    from . import arbintel  # Jimmy ARB Intel on each claim, and the arbitration policy (Dec 23)
    arbintel.register(app, j, need, edited)
    from . import inbox  # Office > Inbox: emails about our cars that aren't invoices (Dec 19)
    inbox.register(app, j, need, go, edited)
    from . import costs  # Office > Costs: small recon costs and receipts (Dec 17)
    costs.register(app, j, need, go, edited)
    from . import fixloc  # Cars > Fix locations: move cars whose location is wrong (Dec 21)
    fixloc.register(app, j, need, edited)
    from . import tofinish  # Cars > Cars to update: what each car in stock is still missing (Dec 31)
    tofinish.register(app, j, need, go, edited)
    from . import inventory  # Cars > Inventory: every car, any field as a column, saved views (Dec 22)
    inventory.register(app, j, need, go, edited)
    from . import addcar  # Cars > Add a car, and Edit vehicle fields on a car's page (Dec 30)
    addcar.register(app, j, need, go, edited)
    from . import carcopy  # Settings > Move off Kintone (Dec 30)
    carcopy.register(app, j, need, go, edited)
    from . import listout  # Export CSV and Print on every list: the History log line (Dec 23)
    listout.register(app, j, current)
    from . import registerlist  # Office > Register run list: the cars we tell the auction we're running (Dec 28)
    registerlist.register(app, j, need)
    from . import notthere  # Office > Not at auction yet: due at the auction and not there (Dec 21)
    notthere.register(app, j, need, go, edited)
    from . import pulled  # Recon board card + Reports > Pulled from run: cars taken off a sale's run (Dec 21)
    pulled.register(app, j, need, go, edited)
    from . import teamscore  # Reports > Team scorecard: details, checks, drivers, response time (Dec 22)
    teamscore.register(app, j, need)
    from . import boardmove  # Recon board: drag a car to another step on a computer (Dec 22)
    boardmove.register(app, j, need, go, edited)
    from . import kintonecosts  # Office > Costs > Bring over Kintone costs: the boxes from before the cutoff (Dec 21)
    kintonecosts.register(app, j, need, go, edited)
    from . import statements  # Office > Auction & NextGear: daily Manheim remittances + NextGear files (Dec 17)
    statements.register(app, j, need, go, edited)
    from . import dealjacket  # Office > Deal Jacket Closing: money owed on sold cars until it's $0 (Dec 21)
    dealjacket.register(app, j, need, go, edited)
    from . import mhsheet  # Office > Manheim payments: every payment and charge by day (Dec 26)
    mhsheet.register(app, j, need, go, edited)
    from . import accrual  # Reports > Accrual inventory: the month-end CSV, emailed at 11 PM on the last day (Dec 28)
    accrual.register(app, j, need, go, edited)
    from . import titles  # Office > Titles: do we have the title, for every car in stock and sold (Dec 21)
    titles.register(app, j, need, go, edited)
    from . import carstatus  # Office > Pending & sold: every one followed up weekly (Dec 22)
    carstatus.register(app, j, need, go, edited)
    from . import auctionresults  # Reports > Auction results: what sold, Floor and profit, emailed after the sale (Dec 22)
    auctionresults.register(app, j, need, go, edited)
    from . import profitplan  # Reports > Profit recommendations: the week's best moves and whether they worked (Dec 25)
    profitplan.register(app, j, need, go, edited)
    from . import costreview  # Office > Cost review: every car on the next sale, its costs, estimates and Floor (Dec 21)
    costreview.register(app, j, need, go, edited)
    from . import checkinimport  # Settings > Import old check-ins: Kintone Inventory export (Dec 17)
    checkinimport.register(app, j, need, go, edited)
    from . import help as help_
    help_.register(app, j, need, go)
    from . import overview  # Help > What Jimmy does (every feature in plain words)
    overview.register_dashboard(app, j, need)
    from . import onboarding  # POST /dashboard/tour: first-time walkthrough finished or skipped
    onboarding.register_dashboard(app, j, need)

    @app.get("/dashboard/days", response_class=H)
    def days_get(req: Request, days: int = 0) -> str:
        from . import daysplit
        snap, u = need(req)
        return adapt(j, daysplit.render(j, snap, days or daysplit.DEFAULT_DAYS), u, "/days")

    @app.get("/dashboard/underwater", response_class=H)
    def underwater_get(req: Request, msg: str = "") -> str:
        from . import underwater
        snap, u = need(req)
        return adapt(j, _vid(underwater.render(j, snap, msg), "underwater"), u, "/underwater")

    @app.post("/dashboard/underwater")
    async def underwater_post(req: Request) -> Response:
        from . import underwater
        snap, u = need(req)
        form = await form_of(req)
        edited(u, "underwater", form, req)
        return go("/dashboard/underwater", underwater.save(j, snap, u.name, form.get("mmrs", "")))

    @app.get("/dashboard/car-details")
    def car_details_get(req: Request) -> RedirectResponse:  # old link: the field pickers live in Owner settings
        need(req, owner=True)
        return RedirectResponse("/dashboard/owner#fields", status_code=303)

    def here_of(req: Request) -> str:
        proto = req.headers.get("x-forwarded-proto", req.url.scheme).split(",")[0].strip()
        return f"{proto}://{req.headers.get('x-forwarded-host') or req.headers.get('host') or req.url.netloc}"

    # -- TV recon board (tv.py): public, no sign-in; the secret link is the key, owners turn it on/off --
    @app.get("/tv/{token}", response_class=H)
    def tv_board(token: str, part: str = "") -> Response:
        from . import tv
        if not tv.matches(j, token):
            raise HTTPException(404)
        snap = j.k.snapshot()
        if not part:
            j.db.log("tv_board_opened")
        html = tv.body(j, snap) if part else tv.page(j, snap)
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                           "X-Robots-Tag": "noindex, nofollow"})

    # -- Training videos to YouTube (youtube.py): owners connect the channel once with Google's sign-in --
    @app.get("/dashboard/youtube/connect")
    def youtube_connect(req: Request) -> Response:
        from . import youtube
        _snap, u = need(req, owner=True)
        if not youtube.configured(j):
            return go("/dashboard/settings/videos#youtube", "Add YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in Render first.")
        return RedirectResponse(youtube.connect_url(j, u.name), status_code=303)

    @app.get("/dashboard/youtube/callback")
    def youtube_callback(req: Request, code: str = "", state: str = "", error: str = "") -> Response:
        from . import youtube
        _snap, u = need(req, owner=True)
        msg = (f"Google sign-in stopped ({error[:80]}). Nothing changed." if error or not code
               else youtube.finish_connect(j, code, state, u.name))
        return go("/dashboard/settings/videos#youtube", msg)

    @app.get("/dashboard/youtube.csv")
    def youtube_csv(req: Request) -> Response:
        from . import youtube
        need(req, owner=True)
        return Response(youtube.csv_text(j), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=jimmy-youtube-links.csv"})

    @app.get("/dashboard/owner", response_class=H)
    def owner_get(req: Request, msg: str = "") -> str:
        snap, u = need(req, owner=True)
        return adapt(j, owner_page(j, snap, msg, here_of(req)), u, "/owner")

    # -- Settings home: grouped cards with status, launch checklist and search (settingshome.py) --
    @app.get("/dashboard/settings", response_class=H)
    def settings_home(req: Request, msg: str = "") -> str:
        from . import settingshome
        snap, u = need(req)
        return adapt(j, _vid(settingshome.home(j, snap, u, here_of(req), msg), "settings"), u, "/settings")

    @app.get("/dashboard/pilot", response_class=H)
    def pilot_page(req: Request, msg: str = "") -> str:
        """Test mode and pilot list: Owners, Admins and Managers (Marc, Dec 16)."""
        from . import pilot
        snap, u = need(req)
        f = f"<p class=flash>{escape(msg)}</p>" if msg else ""
        return adapt(j, page("Test mode and pilot list", "Settings · who gets texts and emails",
                             f + pilot.card(j, snap)), u, "/settings")

    @app.post("/dashboard/pilot")
    async def pilot_post(req: Request) -> Response:
        from . import pilot
        snap, u = need(req)
        data = await req.form()
        form = {k: str(v) for k, v in data.items()}
        edited(u, "test mode and pilot list", form, req)
        msg = pilot.save(j, snap, u.name, form, [str(x) for x in data.getlist("pilot")])
        back = "/dashboard/settings/texting#pilot" if u.owner and "/dashboard/settings/" in req.headers.get("referer", "") \
            else "/dashboard/pilot"
        return go(back, msg)

    # -- one-time "Jimmy starts Monday" heads-up email (headsup.py): Owners, Admins, Managers --
    def headsup_need(req: Request):
        snap, u = need(req)
        if u.billing:
            raise HTTPException(404)
        return snap, u

    @app.get("/dashboard/headsup", response_class=H)
    def headsup_page(req: Request, msg: str = "") -> str:
        from . import headsup
        snap, u = headsup_need(req)
        f = f"<p class=flash>{escape(msg)}</p>" if msg else ""
        return adapt(j, page("Heads-up before launch", "Settings · one email to everyone before Jimmy starts",
                             f + headsup.page_body(j, snap)), u, "/settings")

    @app.get("/dashboard/headsup/preview", response_class=H)
    def headsup_preview(req: Request, kind: str = "vendor") -> Response:
        from . import headsup
        snap, u = headsup_need(req)
        _, _, html = headsup.compose(j, headsup.sample(j, snap, "vendor" if kind == "vendor" else "staff"),
                                     headsup.PREVIEW_LINK, agreement=kind == "vendor")
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.post("/dashboard/headsup")
    async def headsup_post(req: Request) -> Response:
        from . import headsup
        snap, u = headsup_need(req)
        form = await form_of(req)
        edited(u, "heads-up before launch", form, req)
        act = form.get("action", "")
        if act == "start":
            msg = headsup.save_start(j, u.name, form.get("start", ""))
        elif act == "me":
            msg = headsup.send_me(j, snap, u)
        elif act == "send":
            msg = ("Tick “I've read both versions” to send." if form.get("confirm") != "on" else
                   headsup.send_all(j, snap, form.get("who", ""), u.name, form.get("skip_welcomed") == "on",
                                    form.get("text") == "on"))
        else:
            msg = ""
        return go("/dashboard/headsup", msg)

    @app.get("/dashboard/settings/{key}", response_class=H)
    def settings_group(req: Request, key: str, msg: str = "") -> str:
        from . import settingshome
        if key not in settingshome.BY_KEY:
            raise HTTPException(404)
        snap, u = need(req, owner=True)
        return adapt(j, settingshome.group_page(j, snap, key, here_of(req), msg), u,
                     "/settings/roadmap" if key == "roadmap" else "/settings")

    @app.middleware("http")
    async def back_to_settings_group(req: Request, call_next):  # noqa: ANN001, ANN202
        """The setting boxes post to /dashboard/owner (and a few other places) and come back there.
        When the save was made from a Settings group page, come back to that page instead."""
        resp = await call_next(req)
        loc = resp.headers.get("location", "")
        if req.method == "POST" and resp.status_code == 303 and re.match(r"/dashboard/owner(?=$|[?#])", loc):
            from urllib.parse import urlsplit
            ref = urlsplit(req.headers.get("referer", ""))
            if re.fullmatch(r"/dashboard/settings/[a-z]+", ref.path or "") and ref.netloc in ("", req.headers.get("host", "")):
                resp.headers["location"] = ref.path + loc[len("/dashboard/owner"):]
        return resp

    @app.post("/dashboard/owner")
    async def owner_post(req: Request) -> Response:
        snap, u = need(req, owner=True)
        form = await form_of(req)
        edited(u, "owner settings", form, req)
        if form.get("action") == "signout_all":
            sign_out(j, u, everywhere=True)
            r = RedirectResponse("/dashboard/login?msg=" + quote("Every device is signed out. Sign in again."),
                                 status_code=303)
            r.delete_cookie(COOKIE, path="/")
            return r
        if form.get("action") in ("read_only_on", "read_only_off"):
            from .readonly import switch
            on = form["action"] == "read_only_on"
            switch(j.cfg, j.db, on, u.name)
            return go("/dashboard/owner", "Jimmy is read-only now: nothing is written to Kintone or sent." if on
                      else "Jimmy is live now: it writes to Kintone and sends texts and emails.")
        if form.get("action") == "pilot_save":
            from . import pilot
            data = await req.form()
            return go("/dashboard/owner#pilot", pilot.save(j, snap, u.name, form, [str(x) for x in data.getlist("pilot")]))
        if form.get("action") in ("sheet_save", "sheet_test"):
            from . import sheetsetup
            if form["action"] == "sheet_save":
                return go("/dashboard/owner#sheet", sheetsetup.save(j, form.get("link", ""), u.name))
            sheetsetup.connect(j)
            bad = any(lvl == "bad" for lvl, _ in sheetsetup.check(j))
            return go("/dashboard/owner#sheet", "Test done: see what needs fixing below." if bad
                      else "Test done: the sheet is connected.")
        if form.get("action") == "approval_rules":
            from . import approvalrules
            return go("/dashboard/owner#approvals", approvalrules.save(j, snap, u.name, form))
        if form.get("action") == "apply_fields":
            import json as _json
            from .readonly import PICKS, load
            data = await req.form()
            raw = getattr(j, "kintone_raw", None)
            if raw is not None and hasattr(raw, "refresh_fields"):
                raw.refresh_fields()
            ok = set(field_list(j, snap))
            picks = {}
            if "show" in data or any(n in data for n in PICKS):
                for n in PICKS:
                    v = str(data.get(n, ""))
                    j.db.put(f"setting:field:{n}", v if v in ok else "")
                    picks[n] = v if v in ok else ""
                from .purchase import KEYS as PKEYS
                pok = ok | set(getattr(raw, "file_codes", []) or [])
                for n in PKEYS:
                    v = str(data.get(f"p_{n}", ""))
                    j.db.put(f"setting:pfield:{n}", v if v in pok else "")
                    picks[f"purchase:{n}"] = v if v in pok else ""
                show = {str(x) for x in data.getlist("show")}
                hide = sorted(c for c in ok if c not in show)
                j.db.put("setting:hidden_fields", _json.dumps(hide))
                j.db.log("dash_fields_picked", person=u.name, actor=u.name, picks=picks, hidden=hide)
            load(j.cfg, j.db)
            try:
                fresh = j.k.snapshot()  # re-read the cars with the new picks
            except Exception as e:  # noqa: BLE001
                j.db.put("setting:fields_last", _json.dumps({"msg": f"Saved, but Kintone couldn't be read just now "
                         f"({e.__class__.__name__}: {str(e)[:150]}). It applies on the next read.", "at": j.now().isoformat()}))
                return go("/dashboard/owner#fields", "")
            n = len(fresh.cars)
            got = {lbl: sum(1 for c in fresh.cars if getattr(c, k) not in (None, "")) for k, lbl in
                   (("mmr", "MMR at purchase"), ("purchase_price", "Purchase price"))}
            nf = len(field_list(j, fresh))
            msg = (f"Applied {fmt_time(j.cfg, j.now(), '%-I:%M %p')}. Found {nf} fields. Read {n} cars: "
                   + ", ".join(f"{v} have {k}" for k, v in got.items()) + "."
                   if nf else f"Tried {fmt_time(j.cfg, j.now(), '%-I:%M %p')}: Kintone still gave Jimmy no fields. See what Jimmy saw below.")
            j.db.put("setting:fields_last", _json.dumps({"msg": msg, "at": j.now().isoformat()}))
            return go("/dashboard/owner#fields", "")
        if form.get("action") == "hide_fields":
            import json as _json
            from .readonly import load
            raw = getattr(j, "kintone_raw", None)
            codes = field_list(j, snap)
            data = await req.form()
            show = set(data.getlist("show"))
            hide = sorted(c for c in codes if c not in show)
            j.db.put("setting:hidden_fields", _json.dumps(hide))
            load(j.cfg, j.db)
            j.db.log("dash_fields_hidden", person=u.name, actor=u.name, hidden=hide)
            return go("/dashboard/owner", f"Saved. {len(hide)} field{'s' if len(hide) != 1 else ''} hidden in Jimmy "
                      "(nothing changed in your Inventory app).")
        if form.get("action") == "fields":
            from .readonly import PICKS, load
            raw = getattr(j, "kintone_raw", None)
            ok = set(field_list(j, snap))
            for n in PICKS:
                v = form.get(n, "")
                j.db.put(f"setting:field:{n}", v if v in ok else "")
            load(j.cfg, j.db)
            j.db.log("dash_fields_picked", person=u.name, actor=u.name,
                     picks={n: j.cfg.field_picks.get(n, "") for n in PICKS})
            return go("/dashboard/owner", "Saved. Jimmy now reads the Inventory fields you picked.")
        if form.get("action") in ("tv_on", "tv_new", "tv_off", "tv_money"):
            from . import tv
            return go("/dashboard/owner#tv", tv.save(j, form["action"], form, u.name))
        if form.get("action") == "walkaround":
            from . import walkaround
            return go("/dashboard/owner", walkaround.save_settings(j, form, u.name))
        if form.get("action") in ("walkyt_on", "walkyt_off"):
            from . import walkyt
            j.db.put(walkyt.K_AUTO, "on" if form["action"] == "walkyt_on" else "off")
            j.db.log("walkaround_youtube_switched", actor=u.name, person=u.name, on=form["action"] == "walkyt_on")
            return go("/dashboard/owner#youtube", "Car walkaround videos: " + ("posting to YouTube."
                      if form["action"] == "walkyt_on" else "not posting to YouTube."))
        if form.get("action", "").startswith("youtube_"):
            from . import youtube
            return go("/dashboard/owner#youtube", youtube.save(j, form["action"], form, u.name))
        if form.get("action") == "rotate":
            name = form.get("name", "")
            if name == board.BOARD:
                todo.rotate(j.db, board.BOARD)
                label = "the recon board"
            elif snap.person(name):
                todo.rotate(j.db, name)
                label = name
            else:
                raise HTTPException(404)
            j.db.log("dash_link_rotated", person=u.name, actor=u.name, name=label)
            return go("/dashboard/owner", f"New link made for {label}. The old one no longer works.")
        return go("/dashboard/owner")
