"""The Settings home (Marc, Dec 15: "relayout the settings tab to make it easy to use").

Settings had grown into one long Owner settings page. Now /dashboard/settings is a home with:
  * a search box ("MMR", "Twilio", "approve", "link"...) that narrows the cards as you type,
  * a launch checklist (owners): what's done, what's left, each line a link to the fix,
  * plain-words cards, one per group, each with its status at a glance
    (green = fine, amber = needs a look, red = needs a fix) and the settings inside it.
Each card opens a short page with only that group's settings (/dashboard/settings/<group>).
The cards reuse the same setting boxes as before, and their forms still post to the same
places; after a save Jimmy brings the person back to the group page they were on.
The old one-long-page view is still there (Advanced > All settings on one page).

Owners see every card. Managers see only what they may open: People and Text consent.
Every setting lives under Settings, never on car or report pages (Marc, Dec 13).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from html import escape
from typing import TYPE_CHECKING, Callable

from .models import Snapshot

if TYPE_CHECKING:
    from .dashboard import User
    from .engine import Jimmy

# status levels -> (pill background, text color, word for screen readers)
LEVELS = {"ok": ("#e8f5e9", "#1b5e20"), "warn": ("#fff4e5", "#a15c00"), "bad": ("#fdecea", "#b71c1c"),
          "info": ("#eceef1", "#4a4f57")}


@dataclass
class Item:
    label: str
    href: str
    words: str = ""  # extra search words
    owner: bool = True  # owners only


@dataclass
class Group:
    key: str
    title: str
    icon: str
    blurb: str
    items: list[Item] = field(default_factory=list)
    owner: bool = True  # the group page is owners only (managers get the items they may open)
    manager_blurb: str = ""


GROUPS = [
    Group("people", "People & access", "team", "Who's on the team, their roles, who can sign in, private page links.", [
        Item("People: roles, phones, emails", "/dashboard/people", "team staff vendor role owner manager phone mobile "
             "email add person permission prompt ask jimmy inspector focus", owner=False),
        Item("Heads-up before launch: email everyone", "/dashboard/headsup", "heads up headsup launch monday "
             "announce announcement coming email everyone vendors staff video starts", owner=False),
        Item("Who can sign in", "/dashboard/settings/people#signin", "sign in login dashboard access break glass render"),
        Item("Private page links", "/dashboard/settings/people#links", "link url leak new link to-do page board map"),
    ], manager_blurb="Who's on the team, their roles and focus."),
    Group("vendors", "Vendors", "car", "Vendor agreement (wording and Approve), insurance, Bill.com, text consent, page links.", [
        Item("Vendor agreement: wording and Approve", "/dashboard/settings/vendors#agreement",
             "vendor agreement contract wording version approve draft attorney edit terms"),
        Item("Agreement and insurance, vendor by vendor", "/dashboard/agreement", "vendor agreement sign signed insurance "
             "coi certificate garagekeepers liability expires expired reminder send link csv", owner=False),
        Item("Bill.com: email final invoices", "/dashboard/settings/vendors#billcom",
             "bill.com billcom invoice invoices forward pay payment glenside@bill.com accounts payable ap inbox"),
        Item("Vendors' text consent", "/dashboard/settings/vendors#consent", "vendor consent texts opt-in stop"),
        Item("View as vendor: see their screens", "/dashboard/vendor-view", "preview impersonate view as vendor see what "
             "vendor sees screens welcome email work page texts tour sample", owner=False),
        Item("Vendor scorecard", "/dashboard/vendors", "vendor scorecard score turnaround spend on time", owner=False),
        Item("Vendors' private page links", "/dashboard/settings/vendors#links", "vendor link url to-do page new link"),
    ], manager_blurb="Vendor agreements, insurance and the scorecard."),
    Group("connections", "Kintone & Jimmy Lists", "car", "Where Jimmy reads cars and lists from, and the Go live switch.", [
        Item("Kintone and messages: live or read-only", "/dashboard/settings/connections#kintone",
             "kintone go live read-only read only write send texts emails switch"),
        Item("Move off Kintone", "/dashboard/settings/kintone-move",
             "kintone cancel stop using switch copy car records history attachments files comments go back"),
        Item("Jimmy Lists sheet", "/dashboard/settings/connections#sheet",
             "google sheet vendors team locations price book step templates goals share test connection key"),
        Item("Inventory fields (MMR, purchase price, miles)", "/dashboard/settings/connections#fields",
             "mmr purchase price miles odometer stock vin buyer source field kintone carfax cr arb purchase type hide"),
        Item("Carfax and condition reports from Google Drive", "/dashboard/settings/connections#carreports",
             "carfax condition report cr google drive folder share viewer pre-existing damage write into kintone cost limit"),
        Item("Import old check-ins (Kintone export)", "/dashboard/checkin-import",
             "import export csv check in checkin notes old cr date pre-existing carfax red green light arb "
             "requested adjustment vehicle location inventory review notes transition"),
        Item("Bring over Kintone costs (Vehicle Costing boxes)", "/dashboard/costs/kintone",
             "kintone costs recon cost boxes transport parts service body pdr detail other credit card import "
             "bring over before cutoff opening balance"),
    ]),
    Group("texting", "Texting & consent", "check", "Signed text consents, and whether Jimmy's texting is hooked up.", [
        Item("Text consent list", "/dashboard/consent", "consent sign signed link opt-in stop withdrawn csv", owner=False),
        Item("Test mode and pilot list", "/dashboard/pilot",
             "test mode pilot list allow list test email test phone who gets texts emails welcome", owner=False),
        Item("Consent switches", "/dashboard/settings/texting#consent", "automatic links only text people who signed required"),
        Item("Texting check (Twilio)", "/dashboard/settings/texting#texting", "twilio webhook sms phone number 717 sid token"),
    ], manager_blurb="Who signed text consent, and sending them the link."),
    Group("approvals", "Estimate approvals", "list", "Who answers a vendor's estimate, and up to how much.", [
        Item("Who approves, and limits", "/dashboard/settings/approvals#approvals",
             "estimate approve approval buyer limit joey ben marc 1000 second quote before photos"),
    ]),
    Group("reports", "Auction sheet & Ask Jimmy", "reports", "The Thursday auction sheet email, and Ask Jimmy's budget.", [
        Item("Auction sheet: who gets it, columns", "/dashboard/settings/reports#auction",
             "auction sheet email thursday recipients floor arb recon columns manheim"),
        Item("Ask Jimmy: monthly cap, who can ask", "/dashboard/settings/reports#ask",
             "ask jimmy claude cap budget spend prompt permission reports"),
        Item("Daily Manheim and NextGear upload: who", "/dashboard/settings/reports#statements",
             "manheim nextgear upload daily sales remittance floor plan principal payoff billing task"),
        Item("Month-end accrual inventory: who gets it", "/dashboard/settings/reports#accrual",
             "month end accrual inventory csv email last day close accounting purchase price recon"),
        Item("CR tracker: when a CR is too old, who gets them done", "/dashboard/settings/reports#crtrack",
             "cr tracker condition report old age days redo new cr run list"),
        Item("Titles: when a missing title goes on the list", "/dashboard/settings/reports#titles",
             "titles title clerk missing days after purchase before sale auction reminder follow up"),
        Item("Arbitration policy: NAAA and the auction's rules", "/dashboard/settings/reports#arbpolicy",
             "arbitration policy naaa manheim rules sales arb claim valid upload pdf jimmy arb intel"),
        Item("CR drops: dollars per 0.1 lower", "/dashboard/settings/reports#crdrops",
             "cr condition report grade drop downgrade lower sale cr dispute fight rob dollars"),
    ]),
    Group("videos", "Videos", "car", "Walkaround video quality and keep days, and training videos on YouTube.", [
        Item("Walkaround video quality and keep days", "/dashboard/settings/videos#videos",
             "walkaround video quality 720p 1080p 4k cloudflare stream youtube keep delete days resolution camera"),
        Item("YouTube: car walkarounds and training videos", "/dashboard/settings/videos#youtube",
             "youtube channel training videos car walkaround playlist run list upload publish unlisted remade links google connect"),
    ]),
    Group("tv", "TV recon board", "reports", "The full-screen board for the owners' TV: its secret link, and dollar totals.", [
        Item("TV board link: turn on, copy, new link, turn off", "/dashboard/settings/tv#tv",
             "tv television screen monitor wall board kiosk display public link full screen dollars money"),
    ]),
    Group("roadmap", "Roadmap", "list", "What's coming next for Jimmy, and how each thing will work.", [
        Item("What's planned, and how each one works", "/dashboard/settings/roadmap",
             "roadmap plan planned coming next future ideas features build after sale review built"),
    ]),
    Group("security", "Security & history", "clock", "Everything Jimmy did, sign-ins, and signing out a lost phone.", [
        Item("History log", "/dashboard/activity", "history log activity audit texts emails what happened"),
        Item("Sign-ins and edits", "/dashboard/settings/security#signins", "sign in edits who changed"),
        Item("Sign out every device", "/dashboard/settings/security#signout", "lost phone laptop stolen sign out"),
    ]),
]
BY_KEY = {g.key: g for g in GROUPS}


# ---- status at a glance ---------------------------------------------------------------
def _sheet_state(j: "Jimmy") -> tuple[str, str]:
    from . import sheetsetup
    if not j.cfg.sheet_id:
        return "bad", "Lists sheet not connected"
    try:
        last = json.loads(j.db.get(sheetsetup.LAST) or "{}")
    except ValueError:
        last = {}
    lines = last.get("lines", []) if last.get("sheet") == j.cfg.sheet_id else []
    if not lines:
        return "warn", "Lists sheet not tested"
    if any(x[0] == "bad" for x in lines):
        return "bad", "Lists sheet needs a fix"
    return "ok", "Lists sheet connected"


def _kintone_ok(j: "Jimmy", snap: Snapshot) -> bool:
    return getattr(j, "kintone_raw", None) is not None and bool(snap.cars)


def _mmr_found(j: "Jimmy", snap: Snapshot) -> bool:
    raw = getattr(j, "kintone_raw", None)
    used = (getattr(raw, "used", {}) or {}) if raw is not None else {}
    return bool(used.get("mmr") or j.cfg.field_picks.get("mmr") or any(c.mmr not in (None, "") for c in snap.cars))


def _texting(j: "Jimmy", here: str) -> dict:
    from . import askjimmy
    try:
        return askjimmy.texting_check(j, here)
    except Exception:  # noqa: BLE001
        return {}


def _agreement_line(j: "Jimmy", snap: Snapshot) -> tuple[bool, str, str, str]:
    from . import agreement
    if agreement.last_approved(j.db) is None:
        return False, "Vendor agreement wording approved", "Read it, then press Approve", "/dashboard/agreement/edit"
    n, total = agreement.counts(j, snap)
    return (bool(total) and n == total, "Vendors signed the vendor agreement", f"{n} of {total} signed",
            "/dashboard/agreement")


def _insurance_line(j: "Jimmy", snap: Snapshot) -> tuple[bool, str, str, str]:
    from . import agreement
    vs = agreement._active_vendors(snap)
    bad = [p.name for p in vs if agreement.coi_status(j, p.name)[1] != "green"]
    return (bool(vs) and not bad, "Vendors' insurance certificates current",
            f"{len(vs) - len(bad)} of {len(vs)} on file" + (f" · needs a look: {', '.join(bad[:4])}" if bad else ""),
            "/dashboard/agreement")


def _consent_counts(j: "Jimmy", snap: Snapshot) -> tuple[int, int]:
    from . import consent
    people = consent._active(snap)
    return sum(1 for p in people if consent.status(j, p)[1] == "green"), len(people)


def _worst(*levels: str) -> str:
    order = ["ok", "info", "warn", "bad"]
    return max(levels, key=order.index) if levels else "info"


def status(j: "Jimmy", snap: Snapshot, key: str, u: "User", here: str = "") -> tuple[str, str]:
    """(level, short words) for a group's card."""
    from . import dashboard, teamedits
    if key == "people":
        rows = dashboard.allowed_list(j, snap)
        can = [r for r in rows if r["email"]]
        no_email = len(rows) - len(can)
        if not teamedits.owners(snap):
            return "bad", "No Owner on People has an email"
        n_o = sum(1 for r in can if r["role"] == "Owner")
        words = f"{n_o} owner{'s' if n_o != 1 else ''}, {len(can) - n_o} manager{'s' if len(can) - n_o != 1 else ''} can sign in"
        return ("warn", words + f" · {no_email} missing an email") if no_email else ("ok", words)
    if key == "connections":
        lvl, sheet = _sheet_state(j)
        if getattr(j, "kintone_raw", None) is None:
            return "warn", "Practice mode: sample cars, not Kintone · " + sheet
        if not _kintone_ok(j, snap):
            return "bad", "Cars aren't loading · " + sheet
        mode = ("warn", "Read-only, not live yet") if j.cfg.read_only else ("ok", "Live")
        return _worst(mode[0], lvl), f"{mode[1]} · {sheet}"
    if key == "vendors":
        from . import agreement
        if agreement.last_approved(j.db) is None:
            return "warn", "Agreement not approved yet"
        n, total = agreement.counts(j, snap)
        vs = agreement._active_vendors(snap)
        cols = [agreement.coi_status(j, p.name)[1] for p in vs]
        ins = sum(1 for c in cols if c == "green")
        lvl = "bad" if "red" in cols else ("ok" if total and n == total and ins == total else "warn")
        from . import billcom
        bc = "Bill.com on" if billcom.is_on(j) else "Bill.com off"
        return (lvl if billcom.is_on(j) else _worst(lvl, "warn")), f"{n} of {total} signed · insurance {ins} of {total} current · {bc}"
    if key == "texting":
        n, total = _consent_counts(j, snap)
        words = f"{n} of {total} signed text consent"
        if not u.owner:
            return ("ok" if total and n == total else "warn"), words
        c = _texting(j, here)
        if c and not (c.get("account_sid") and c.get("auth_token") and c.get("sender")):
            return "bad", "Texting isn't hooked up in Render · " + words
        return ("ok" if total and n == total else "warn"), words
    if key == "approvals":
        from . import approvalrules
        saved = j.db.get(approvalrules.KEY) is not None
        r = approvalrules.load(j)["default"]
        first = f"{r['first']} up to ${r['first_upto']:,.0f}, then the buyer" if r.get("first") and r.get("first_upto") \
            else "The buyer approves"
        return ("ok" if saved else "info"), first + ("" if saved else " (not set yet)")
    if key == "roadmap":
        from . import roadmap
        return "info", roadmap.summary()
    if key == "reports":
        from . import askjimmy, auctionsheet
        to, _saved = auctionsheet.recipients(j, snap)
        sp, cap = askjimmy.spent(j), askjimmy.cap(j)
        lvl = "warn" if cap and sp >= 0.8 * cap else ("warn" if not to else "ok")
        return lvl, (f"Auction sheet to {len(to)} {'person' if len(to) == 1 else 'people'}" if to
                     else "Auction sheet email is off") + f" · Ask Jimmy ${sp:,.0f} of ${cap:,.0f}"
    if key == "videos":
        from . import walkaround as W
        k = W.keep_days(j)
        words = f"{W.quality(j)}p · kept {f'{k} days' if k else 'forever'}"
        from . import youtube as Y
        yt = (" · YouTube paused" if Y.paused(j) else " · YouTube connected") if Y.connected(j) else " · YouTube not connected"
        if not W.enabled(j.cfg):
            return "warn", "Cloudflare not connected: YouTube links only · " + words + yt
        return ("warn" if Y.paused(j) else "ok"), words + yt
    if key == "tv":
        from . import tv
        if not tv.is_on(j):
            return "info", "Off: no TV link works"
        return "ok", "On · " + ("shows dollar totals" if tv.money_on(j) else "no dollar amounts")
    if key == "security":
        return "info", "History log and sign-ins"
    return "info", ""


def pill(level: str, words: str) -> str:
    bg, fg = LEVELS.get(level, LEVELS["info"])
    dot = {"ok": "&#10003;", "warn": "!", "bad": "&#10007;"}.get(level, "")
    return (f"<span class='st st-{level}' style='background:{bg};color:{fg}'>"
            + (f"<b aria-hidden=true>{dot}</b> " if dot else "") + f"{escape(words)}</span>")


# ---- launch checklist (owners) ------------------------------------------------------------
def checklist(j: "Jimmy", snap: Snapshot, here: str = "") -> list[tuple[bool, str, str, str]]:
    """[(done, what, why or how, link)] for going live, in order."""
    from . import approvalrules, billcom, teamedits
    c = _texting(j, here)
    sheet_lvl, sheet_words = _sheet_state(j)
    n, total = _consent_counts(j, snap)
    pub = (j.cfg.public_base_url or "").lower()
    return [
        (_kintone_ok(j, snap), "Kintone cars are loading", f"{len(snap.cars)} open cars read" if snap.cars else
         "Check KINTONE settings in Render", "/dashboard/settings/connections#kintone"),
        (sheet_lvl == "ok", "Jimmy Lists sheet connected and tested", sheet_words, "/dashboard/settings/connections#sheet"),
        (_mmr_found(j, snap), "MMR at purchase field found", "Pick it under Inventory fields if Jimmy can't find it",
         "/dashboard/settings/connections#fields"),
        (bool(teamedits.owners(snap)), "Owners on People with an email", "So roles are managed in Jimmy, not Render",
         "/dashboard/people"),
        (pub.startswith("https://") and "localhost" not in pub and "127.0.0.1" not in pub, "Jimmy's web address is set",
         "JIMMY_PUBLIC_URL in Render (jimmy.glensideauto.com)", ""),
        (bool(c.get("account_sid") and c.get("auth_token") and c.get("sender")), "Texting hooked up (Twilio)",
         "Account, token and sending number in Render", "/dashboard/settings/texting#texting"),
    ] + ([(bool(j.cfg.test_email or j.cfg.alert_email) and bool(j.cfg.test_phone), "Test mode has a test phone and email",
            "Test mode sends staff and vendor texts/emails to the test phone and email, so with none set, "
            "welcomes and consent links go nowhere", "/dashboard/pilot")] if j.cfg.test_mode else []) + [
        (j.db.get(approvalrules.KEY) is not None, "Estimate approval rules saved", "Who approves, and up to how much",
         "/dashboard/settings/approvals#approvals"),
        (bool(total) and n == total, "Everyone signed text consent", f"{n} of {total} signed", "/dashboard/consent"),
        _agreement_line(j, snap),
        _insurance_line(j, snap),
        (billcom.is_on(j), "Final invoices email to Bill.com", f"Jimmy forwards each one to {billcom.address(j)} once",
         "/dashboard/settings/vendors#billcom"),
        (not j.cfg.read_only, "Go live", "Jimmy starts writing to Kintone and texting", "/dashboard/settings/connections#kintone"),
    ]


CSS = """<style>
.shome{max-width:1100px;margin:auto;display:flex;flex-direction:column}.shome .lead{color:#5b616b;margin:4px 2px 12px}
.ssearch{display:flex;gap:8px;align-items:center;background:#fff;border:1px solid #d5d9e0;border-radius:12px;padding:6px 12px;margin:8px 0 14px}
.ssearch .ic{color:#6b717b;flex:none}main .ssearch input[type=search]{border:0;outline:0;font-size:17px;padding:8px 0;width:100%;background:transparent;box-shadow:none;margin:0}
.sgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:12px}
.sgrp{background:#fff;border-radius:14px;box-shadow:0 1px 2px rgba(0,0,0,.06);border:1px solid #eceef1;display:flex;flex-direction:column}
.sgrp>a.hd{display:flex;gap:12px;align-items:flex-start;padding:16px 16px 10px;color:inherit;text-decoration:none}
.sgrp>a.hd:hover h3{color:#c62828}.sgrp .gi{flex:none;width:40px;height:40px;border-radius:10px;background:#2b2f36;color:#fff;
display:flex;align-items:center;justify-content:center}.sgrp h3{margin:0;font-size:17px}.sgrp p{margin:3px 0 0;color:#5b616b;font-size:14px}
.st{display:inline-block;border-radius:12px;padding:3px 10px;font-size:13px;font-weight:600;margin:0 16px 8px}
.sgrp ul{list-style:none;margin:0;padding:0 8px 10px;border-top:1px solid #f0f1f3}.sgrp li a{display:flex;justify-content:space-between;
align-items:center;padding:11px 8px;color:#1f2328;text-decoration:none;border-radius:8px;font-size:15px;min-height:24px}
.sgrp li a:hover{background:#f5f6f8}.sgrp li a:after{content:'\\203A';color:#9aa1ab;font-size:20px;margin-left:8px}
.sgrp li.hide,.sgrp.hide{display:none}.snone{display:none;text-align:center;color:#5b616b;padding:24px}
.slaunch{background:#fff;border-radius:14px;border:1px solid #eceef1;box-shadow:0 1px 2px rgba(0,0,0,.06);margin:0 0 14px}
.slaunch summary{cursor:pointer;padding:14px 16px;list-style:none;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.slaunch summary::-webkit-details-marker{display:none}.slaunch summary b{font-size:17px}
.sbar{flex:1 1 160px;height:8px;background:#eceef1;border-radius:4px;min-width:120px}.sbar i{display:block;height:8px;border-radius:4px;background:#c62828}
.slaunch ol{margin:0;padding:0 16px 12px;list-style:none}.slaunch li{display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-top:1px solid #f0f1f3}
.slaunch .bx{flex:none;width:22px;height:22px;border-radius:50%;border:2px solid #c9cdd3;display:flex;align-items:center;justify-content:center;
font-size:13px;color:#fff;margin-top:1px}.slaunch li.ok .bx{background:#2e7d32;border-color:#2e7d32}.slaunch li.ok .w{color:#5b616b;text-decoration:line-through}
.slaunch .w{font-weight:600}.slaunch small{display:block;color:#6b717b}.slaunch li a{margin-left:auto;white-space:nowrap;font-size:14px;color:#c62828}
.sadv{margin:16px 2px;color:#5b616b;font-size:14px}
.sback{display:inline-block;margin:6px 0 2px;color:#c62828;text-decoration:none;font-weight:600}
.sjump{display:flex;gap:8px;overflow-x:auto;padding:4px 0 2px}.sjump a{flex:none;background:#fff;border:1px solid #d5d9e0;border-radius:16px;
padding:6px 12px;color:#2b2f36;text-decoration:none;font-size:14px}
@media(max-width:640px){.sgrid{grid-template-columns:1fr}.slaunch{order:5;margin-top:14px}.sadv{order:6}.slaunch li a{font-size:13px}}
</style>"""

SEARCH_JS = """<script>(function(){var q=document.getElementById('sq');if(!q)return;
function run(){var t=q.value.trim().toLowerCase(),any=false;document.querySelectorAll('.sgrp').forEach(function(g){
var gk=(g.getAttribute('data-k')||'').toLowerCase(),gm=!t||gk.indexOf(t)>=0,n=0;g.querySelectorAll('li').forEach(function(li){
var m=!t||gm||(li.getAttribute('data-k')||'').toLowerCase().indexOf(t)>=0;li.classList.toggle('hide',!m);if(m)n++});
var show=gm||n>0;g.classList.toggle('hide',!show);if(show)any=true});
document.getElementById('snone').style.display=any?'none':'block';
var l=document.querySelector('.slaunch');if(l)l.style.display=t?'none':''}
q.addEventListener('input',run);q.addEventListener('keydown',function(e){if(e.key!=='Enter')return;
var a=[].filter.call(document.querySelectorAll('.sgrp:not(.hide) li:not(.hide) a'),function(x){return x.offsetParent});
if(a.length){e.preventDefault();location.href=a[0].href}})})();</script>"""


def _items_for(g: Group, u: "User") -> list[Item]:
    return [it for it in g.items if u.owner or not it.owner]


def home(j: "Jimmy", snap: Snapshot, u: "User", here: str = "", flash: str = "") -> str:
    from .dashboard import page
    from .shell import icon
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    launch = ""
    if u.owner:
        rows = checklist(j, snap, here)
        done = sum(1 for r in rows if r[0])
        lis = "".join(
            f"<li class='{'ok' if ok else ''}'><span class=bx>{'&#10003;' if ok else ''}</span><span><span class=w>"
            f"{escape(what)}</span><small>{escape(how)}</small></span>"
            + (f"<a href='{escape(href)}'>{'Open' if ok else 'Fix'} &rsaquo;</a>" if href else "") + "</li>"
            for ok, what, how, href in rows)
        launch = (f"<details class=slaunch{'' if done == len(rows) else ' open'}><summary><b>Launch checklist</b>"
                  f"<span class=muted>{done} of {len(rows)} done</span><span class=sbar><i style='width:"
                  f"{round(100 * done / len(rows))}%'></i></span></summary><ol>{lis}</ol></details>")
    cards = []
    for g in GROUPS:
        items = _items_for(g, u)
        if not items:
            continue
        lvl, words = status(j, snap, g.key, u, here)
        href = f"/dashboard/settings/{g.key}" if u.owner else items[0].href
        lis = "".join(f"<li data-k='{escape(it.label + ' ' + it.words, quote=True)}'><a href='{escape(it.href)}'>"
                      f"{escape(it.label)}</a></li>" for it in items)
        cards.append(f"<section class=sgrp id=g-{g.key} data-k='{escape(g.title + ' ' + g.blurb, quote=True)}'>"
                     f"<a class=hd href='{href}'><span class=gi>{icon(g.icon, 22)}</span><span><h3>{escape(g.title)}</h3>"
                     f"<p>{escape(g.blurb if u.owner else g.manager_blurb or g.blurb)}</p></span></a>{pill(lvl, words)}<ul>{lis}</ul></section>")
    adv = ("<p class=sadv><b>Advanced:</b> <a href='/dashboard/owner'>All owner settings on one page</a> "
           "(the old long page, handy for Ctrl+F).</p>") if u.owner else ""
    body = (f"{CSS}<div class=shome>{f}<p class=lead>Everything you can set up in Jimmy, grouped. Tap a card to open it.</p>"
            f"<label class=ssearch>{icon('search', 20)}<input id=sq type=search placeholder='Search settings, e.g. MMR' aria-label='Search settings' autocomplete=off enterkeyhint=go></label>"
            f"{launch}<div class=sgrid>{''.join(cards)}</div><p id=snone class=snone>Nothing matches. Try another word, "
            f"or ask on the Help page.</p>{adv}</div>{SEARCH_JS}")
    return page("Settings", "Glenside Auto Sales · " + ("owners" if u.owner else "managers"), body)


# ---- one group's page (owners) --------------------------------------------------------------
def _people(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from .dashboard import links_card, signin_card
    return ("<div class=card id=people><h3 style='margin-top:0'>People</h3><p>Add people, change roles, phones and "
            "emails, and who may use Ask Jimmy.</p><a class=btn href='/dashboard/people' style='text-decoration:none;"
            "display:inline-block'>Open People</a></div>"
            f"<div class=card>{signin_card(j, snap)}</div><div class=card>{links_card(j, snap)}</div>")


def _connections(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import carreports, sheetsetup
    from .dashboard import _fields_card, kintone_card
    return kintone_card(j) + sheetsetup.settings_card(j) + carreports.settings_card(j, snap) + _fields_card(j, snap)


def _texting_page(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import askpage, consent, pilot
    n, total = _consent_counts(j, snap)
    return (f"<div class=card><h3 style='margin-top:0'>Text consent list</h3><p><b>{n} of {total}</b> people signed. "
            "Send links, see who signed, download the signed copies.</p><a class=btn href='/dashboard/consent' "
            "style='text-decoration:none;display:inline-block'>Open Text consent</a></div>"
            + pilot.card(j, snap) + consent.settings_card(j)
            + askpage.check_card(j, here).replace("<div class=card>", "<div class=card id=texting>", 1))


def _approvals(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import approvalrules
    return approvalrules.settings_card(j, snap)


def _reports(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import askpage, auctionsheet
    from . import arbintel, crdrop, crtrack, statements, titles
    from . import accrual, auctionresults, profitplan
    return (auctionsheet.settings_card(j, snap) + auctionresults.settings_card(j, snap) + profitplan.settings_card(j, snap) + accrual.settings_card(j, snap) + askpage.settings_card(j, here, check=False)
            + statements.settings_card(j, snap) + crtrack.settings_card(j, snap) + crdrop.settings_card(j)
            + titles.settings_card(j) + arbintel.settings_card(j))


def _videos(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import walkaround, youtube
    return walkaround.settings_card(j) + youtube.settings_card(j)


def _tv(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import tv
    return tv.settings_card(j)


def _roadmap(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from . import roadmap
    return roadmap.page_body()


def _security(j: "Jimmy", snap: Snapshot, here: str) -> str:
    from .dashboard import SIGNOUT_CARD, signins_log
    return ("<div class=card><h3 style='margin-top:0'>History log</h3><p>Every text, email, approval and change Jimmy "
            "made or saw, with search.</p><a class=btn href='/dashboard/activity' style='text-decoration:none;"
            f"display:inline-block'>Open History log</a></div>{SIGNOUT_CARD}<div class=card>{signins_log(j)}</div>")


def _vendors(j: "Jimmy", snap: Snapshot, here: str) -> str:
    """Everything about vendors in one place (Marc, Dec 15: "shouldn't all of that be in settings under vendors")."""
    from . import agreement, consent
    from .dashboard import links_card
    d, la = agreement.doc(j.db), agreement.last_approved(j.db)
    vs = agreement._active_vendors(snap)
    n, total = agreement.counts(j, snap)
    if d.get("approved_at"):
        st = (f"Version <b>{escape(d['version'])}</b> is approved (by {escape(d.get('approved_by', ''))}). Vendors sign it. "
              f"<b>{n} of {total}</b> vendors signed.")
        approve = ""
    else:
        st = (f"Version <b>{escape(d['version'])}</b> is a <b>draft</b>: no vendor gets it until you approve it."
              + (f" Vendors keep signing version {escape(la['version'])} until then." if la else ""))
        approve = ("<form method=post action='/dashboard/agreement' style='display:inline'><input type=hidden name=action "
                   "value=approve><input type=hidden name=back value='/dashboard/agreement/edit'>"
                   "<button>Approve this version</button></form> ")
    agr = (agreement.suggest_card(j.db, "/dashboard/agreement/edit")
           + f"<div class=card id=agreement><h3 style='margin-top:0'>Vendor agreement</h3><p>{st}</p>"
           f"<p><a class=btn href='/dashboard/agreement/edit' style='text-decoration:none;display:inline-block'>"
           f"Read or edit the wording</a> {approve}</p><p class=muted>Have your attorney read it before approving. "
           f"Every save is a new version; after you approve a new one, vendors who signed an older one get a link "
           f"to sign again.</p></div>")
    from . import vendorview
    rows = "".join(f"<tr><td><a href='/dashboard/agreement/view?who={escape(p.name)}'>{escape(p.name)}</a></td>"
                   f"<td>{agreement.badge(j, p, short=True)}</td><td>{agreement.coi_badge(j, p.name)}</td>"
                   f"<td>{consent.badge(j, p, short=True)}</td><td>{vendorview.link(p)}</td></tr>"
                   for p in sorted(vs, key=lambda x: x.name.lower()))
    view = (f"<div class=card id=view-as-vendor><h3 style='margin-top:0'>See what a vendor sees</h3><p>Every screen a vendor "
            f"gets, in order: welcome email, agreement page, work page, first-time tour, one car, and every kind of text. "
            f"Read-only: nothing you tap is saved or sent.</p><p><a class=btn href='/dashboard/vendor-view' "
            f"style='text-decoration:none;display:inline-block'>View as vendor</a></p></div>")
    ins = (f"<div class=card id=insurance><h3 style='margin-top:0'>Agreement, insurance and text consent by vendor</h3>"
           f"<p class=muted>Insurance is due 30 days after a vendor signs; Jimmy reminds them on days 7, 14, 21 and 28, "
           f"30 days before it expires and when it expires. Overdue shows red (flag only).</p>"
           f"<div class=tw><table><tr><th>Vendor</th><th>Agreement</th><th>Insurance</th><th>Text consent</th><th></th></tr>"
           f"{rows or '<tr><td colspan=5>No vendors yet.</td></tr>'}</table></div>"
           f"<p><a class=btn href='/dashboard/agreement' style='text-decoration:none;display:inline-block'>Send links, "
           f"add certificates, download</a> <a href='/dashboard/vendors'>Vendor scorecard</a></p></div>")
    cons = (f"<div class=card id=consent><h3 style='margin-top:0'>Vendors' text consent</h3><p>A vendor's agreement link "
            f"also asks for text consent (optional) if they haven't signed it. Staff consent and the consent switches "
            f"are on <a href='/dashboard/settings/texting'>Texting &amp; consent</a>.</p>"
            f"<a href='/dashboard/consent'>Open Text consent</a></div>")
    price = ("<div class=card><h3 style='margin-top:0'>Price book</h3><p>Vendor prices live on the Jimmy Lists "
             "sheet for now; Jimmy doesn't keep a price book page yet.</p></div>")
    from . import billcom
    return view + agr + ins + billcom.settings_card(j) + cons + f"<div class=card>{links_card(j, snap, vendors_only=True)}</div>" + price


BODIES: dict[str, Callable[["Jimmy", Snapshot, str], str]] = {
    "vendors": _vendors, "people": _people, "connections": _connections, "texting": _texting_page, "approvals": _approvals,
    "reports": _reports, "security": _security, "videos": _videos, "tv": _tv, "roadmap": _roadmap}


def group_page(j: "Jimmy", snap: Snapshot, key: str, here: str = "", flash: str = "") -> str:
    from .dashboard import page
    g = BY_KEY[key]
    f = f"<p class=flash>{escape(flash)}</p>" if flash else ""
    jump = ""
    anchors = [(it.label.split(':')[0].split(' (')[0], it.href.split('#', 1)[1]) for it in g.items if '#' in it.href]
    if len(anchors) > 1:
        jump = "<nav class=sjump aria-label='On this page'>" + "".join(
            f"<a href='#{escape(a)}'>{escape(lbl)}</a>" for lbl, a in anchors) + "</nav>"
    body = (f"{CSS}<a class=sback href='/dashboard/settings'>&larr; All settings</a><p class=muted style='margin:4px 0'>"
            f"{escape(g.blurb)}</p>{jump}{f}{BODIES[key](j, snap, here)}")
    return page(g.title, "Settings · owners only", body)
