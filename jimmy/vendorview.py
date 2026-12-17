"""View as vendor (Marc, Dec 17): owners and managers see, screen by screen, exactly what one vendor sees,
without signing in as them and without changing anything.

    /dashboard/vendor-view?who=<vendor>&s=<screen>    the preview: vendor picker, screens in the order a vendor
                                                      meets them, each in a phone frame
    /dashboard/vendor-view/<mode>/<vendor id>/...    the vendor's own screens, read-only (mode real or sample)

Screens: welcome email, agreement and text consent page, work page, first-time tour, one car (the page a text
about one car opens), and every kind of text Jimmy sends a vendor. "Sample cars" fills the work page with one
made-up car in each state (estimate, before photos, waiting on Glenside, job, completed photos, final invoice),
so a vendor with nothing open still shows every card.

Read-only: the vendor's page is drawn with preview=True (no "page opened", the tour isn't marked seen), every
button posts to a catch-all that saves nothing and says what the real tap would do, file pickers are emptied
before a form leaves the browser, and links to the vendor's real page are pointed back at the preview.
Each preview is logged (vendor_preview) with who looked.
"""
from __future__ import annotations

import dataclasses
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import Request

from . import templates as T
from .models import AT_VENDOR, DONE, EST_APPROVED, EST_AWAITING, EST_PENDING, EST_PHOTOS, SCHEDULED, Car, Snapshot, Step

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person

ROOT = "/dashboard/vendor-view"
EVENT = "vendor_preview"
# the screens, in the order a new vendor meets them
SCREENS = [
    ("welcome", "1. Welcome email", "The first thing a vendor gets: one email when Connor presses Send welcome."),
    ("sign", "2. Agreement and text consent", "The private page the welcome's \"Review and sign\" button opens."),
    ("page", "3. Work page", "Their list: the link in the morning text and the welcome's \"Open my work page\"."),
    ("tour", "4. First-time tour", "Pops up by itself the first time they open their work page."),
    ("car", "5. One car", "A text about one car opens just that car. When they finish, it goes back to their list."),
    ("texts", "6. Texts", "Every kind of text Jimmy sends a vendor, with this vendor's cars where they have some."),
]
NAMES = {k for k, _, _ in SCREENS}

# what the real tap would have done (shown instead of doing it)
WOULD = {
    "estimate": "save the estimate and before photos, then text the buyer to approve it",
    "before": "add the before photos to the estimate, so the buyer can approve it",
    "status=here": "set the job to \"Car's here\" (the recon board and the car's location update)",
    "status=working": "set the job to \"Working on it\"",
    "status=parts": "set the job to \"Waiting on parts\" with the part and date",
    "status=glenside": "set the job to \"Waiting on Glenside\" and alert the step manager",
    "done": "mark the job done; it closes once completed photos are in",
    "newdate": "move the due date and tell the step manager",
    "invoice": "file the final invoice to this car and send it to Glenside's Bill.com",
    "after": "add the completed photos so the job can be closed",
    "more_work": "send the extra-work estimate to the buyer for approval",
    "problem": "flag the problem to the step manager",
    "insurance": "save their certificate of insurance",
    "sign": "record the signed agreement and text consent on their profile",
    "help": "answer their how-to question from the vendor help (no cars or dollars)",
}

BANNER_CSS = (".vvbar{position:sticky;top:0;z-index:9999;background:#fff3cd;color:#5c4400;font:600 13px/1.35 -apple-system,"
              "Segoe UI,Roboto,sans-serif;padding:7px 10px;border-bottom:2px solid #e0a800;text-align:center}"
              ".vvbar b{color:#3d2e00}.vvmsg{background:#e3f2fd;color:#0b3d6b;font:14px/1.4 -apple-system,Segoe UI,"
              "Roboto,sans-serif;padding:10px 12px;margin:8px;border-radius:8px;border:1px solid #90caf9}")
# file pickers are emptied before a form is sent (nothing big is uploaded for a preview)
GUARD_JS = ("<script>document.addEventListener('submit',function(e){var f=e.target;"
            "f.querySelectorAll('input[type=file]').forEach(function(i){i.disabled=true});"
            "f.querySelectorAll('[required]').forEach(function(i){i.required=false})},true);</script>")

HUB_CSS = """.vv-top{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.vv-top select{font-size:15px;padding:8px;
border-radius:8px;border:1px solid #c9cdd3;max-width:100%}.vv-top label{font-size:14px}
.vv-note{background:#fff3cd;color:#5c4400;border-radius:10px;padding:10px 14px;margin:12px 0;font-size:14px}
.vv-tabs{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}.vv-tabs a{background:#fff;border:1px solid #c9cdd3;
border-radius:18px;padding:6px 12px;font-size:14px;color:#2b2f36;text-decoration:none}
.vv-tabs a.on{background:#2b2f36;border-color:#2b2f36;color:#fff}.vv-when{color:#555;font-size:14px;margin:0 0 10px}
.vv-wrap{display:flex;flex-wrap:wrap;gap:18px;align-items:flex-start}
.vv-phone{width:390px;max-width:100%;height:780px;border:10px solid #1f2328;border-radius:34px;overflow:hidden;
background:#fff;box-shadow:0 8px 24px rgba(0,0,0,.18);flex:0 0 auto}.vv-phone iframe{width:100%;height:100%;border:0}
.vv-mail{width:640px;max-width:100%;height:900px;border:1px solid #d6d9de;border-radius:10px;overflow:hidden;background:#fff}
.vv-mail iframe{width:100%;height:100%;border:0}.vv-side{flex:1 1 280px;min-width:260px}
.vv-side pre{white-space:pre-wrap;background:#f6f7f9;border-radius:8px;padding:10px;font-size:13px}
.vv-cars a{display:block;padding:8px 10px;border:1px solid #d6d9de;border-radius:8px;margin:0 0 6px;text-decoration:none;
color:#2b2f36;background:#fff}.vv-cars a.on{border-color:#c62828;box-shadow:inset 3px 0 0 #c62828}
.vv-texts{max-width:460px}.vv-t{margin:0 0 16px}.vv-t h4{margin:0 0 2px;font-size:15px}.vv-t p{margin:0 0 6px;
font-size:13px;color:#555}.vv-b{background:#e9e9eb;color:#111;border-radius:18px;padding:10px 14px;white-space:pre-wrap;
font:15px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;display:inline-block;max-width:100%;overflow-wrap:anywhere}
.vv-sent .vv-b{background:#fff;border:1px solid #d6d9de}.vv-meta{font-size:12px;color:#777;margin-top:3px}"""


# ---- who and what ---------------------------------------------------------------------------
def can_view(role: str) -> bool:
    """Owners and managers (the people who invite vendors)."""
    from . import consent
    return consent.can_send(role)


def vendors(snap: Snapshot) -> list["Person"]:
    return sorted((p for p in snap.vendors if p.contact_status != "Inactive"), key=lambda p: p.name.lower())


def find(snap: Snapshot, key: str) -> "Person | None":
    """A vendor by id (frame URLs) or name (the picker)."""
    for p in snap.vendors:
        if p.id == key:
            return p
    p = snap.person(key)
    return p if p is not None and p.kind == "vendor" else None


def base(p: "Person", sample: bool) -> str:
    return f"{ROOT}/{'sample' if sample else 'real'}/{quote(p.id, safe='')}"


def hub_url(p: "Person", screen: str = "page", sample: bool = False, car: str = "") -> str:
    return (f"{ROOT}?who={quote(p.name)}&s={screen}" + ("&sample=1" if sample else "")
            + (f"&car={quote(car)}" if car else ""))


def link(p: "Person", label: str = "View as vendor", style: str = "") -> str:
    """The button on vendor rows (Settings > Vendors, Vendor agreement, Text consent)."""
    st = style or ("display:inline-block;background:#fff;border:1px solid #c9cdd3;color:#2b2f36;border-radius:8px;"
                   "padding:5px 10px;font-size:13px;font-weight:600;text-decoration:none;white-space:nowrap")
    return f"<a class=vv-btn href='{escape(hub_url(p))}' style='{st}'>&#128065; {escape(label)}</a>"


# ---- sample cars --------------------------------------------------------------------------------
SAMPLE_CARS = [  # stock = last 6 of the VIN (Marc's rule)
    ("2019", "Honda", "Accord EX", "1HGCV1F45KA104821"),
    ("2018", "Ford", "F-150 XLT", "1FTEW1EP5JF227365"),
    ("2020", "Toyota", "RAV4 LE", "2T3H1RFV0LC051492"),
    ("2017", "Chevrolet", "Equinox LT", "2GNALCEK1H1563318"),
    ("2021", "Nissan", "Rogue SV", "5N1AT3BB9MC707744"),
    ("2016", "Jeep", "Grand Cherokee", "1C4RJFAG0GC388127"),
]


def _sample_type(j: "Jimmy", p: "Person") -> str:
    for t in p.turnaround_days or {}:
        if t not in j.cfg.no_estimate_types:
            return t
    return "Body"


def sample_snapshot(j: "Jimmy", snap: Snapshot, p: "Person") -> Snapshot:
    """The real people with made-up cars: one of this vendor's jobs in each state a vendor card can be in."""
    today = j.today()
    fri = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    typ = _sample_type(j, p)
    states = [
        dict(status=SCHEDULED, estimate_status=EST_AWAITING, notes="Front bumper scuff, driver door ding"),
        dict(status=AT_VENDOR, estimate_status=EST_PHOTOS, estimate=640.0),
        dict(status=AT_VENDOR, estimate_status=EST_PENDING, estimate=880.0, before_photos=4),
        dict(status=AT_VENDOR, estimate_status=EST_APPROVED, approved_estimate=725.0, before_photos=5,
             due=today + timedelta(days=1), job_status="Working on it"),
        dict(status=AT_VENDOR, estimate_status=EST_APPROVED, approved_estimate=410.0, before_photos=3,
             done_reported=today, due=today),
        dict(status=DONE, estimate_status=EST_APPROVED, approved_estimate=560.0, before_photos=4, after_photos=4,
             completed=today - timedelta(days=1), due=today - timedelta(days=1)),
    ]
    cars = []
    for i, ((yr, mk, md, vin), st) in enumerate(zip(SAMPLE_CARS, states), 1):
        cid = f"preview-{i}"
        step = Step(id=f"preview-{i}-1", car_id=cid, type=typ, vendor=p.name, owner="", order=1,
                    drop_off=today - timedelta(days=2), **st)
        car = Car(id=cid, stock=vin[-6:], vin=vin, year=yr, make=mk, model=md, target_sale=fri,
                  current_location=p.name if st["status"] != SCHEDULED else "Lot")
        car.steps = [step]
        cars.append(car)
    return dataclasses.replace(snap, cars=cars) if dataclasses.is_dataclass(snap) else Snapshot(cars, snap.vendors, snap.team)


# ---- the vendor's own screens, read-only ------------------------------------------------------
def _guard(j: "Jimmy", html: str, p: "Person", b: str, msg: str = "") -> str:
    """Banner on top, nothing leaves: forms post to the preview, real page links point back at it."""
    from .todo import page_link
    real = page_link(j.cfg, p.name, j.db)
    html = html.replace(real, b).replace(real.replace(j.cfg.public_base_url.rstrip("/"), ""), b)
    html = html.replace(" data-gps=1", "")  # no location prompt in a preview
    bar = (f"<style>{BANNER_CSS}</style><div class=vvbar>PREVIEW: what <b>{escape(p.name)}</b> sees. "
           f"Nothing you tap is saved or sent.</div>"
           + (f"<div class=vvmsg>{escape(msg)}</div>" if msg else ""))
    i = html.find("<body")
    if i >= 0:
        k = html.find(">", i) + 1
        html = html[:k] + bar + html[k:]
    else:
        html = bar + html
    return html.replace("</body>", GUARD_JS + "</body>", 1) if "</body>" in html else html + GUARD_JS


def work_page(j: "Jimmy", snap: Snapshot, p: "Person", b: str, msg: str = "") -> str:
    from . import todo
    return _guard(j, todo.render(j, snap, p, b, preview=True), p, b, msg)


def car_page(j: "Jimmy", snap: Snapshot, p: "Person", b: str, key: str, msg: str = "") -> str | None:
    from . import todo
    car = todo.find_car(snap, key)
    if car is None:
        return None
    tasks = todo.car_tasks(j, snap, p, car)
    if not tasks:  # the real link sends them back to their list
        return work_page(j, snap, p, b, (msg + " " if msg else "") + "Nothing else needs them on that car, so the real "
                         "link opens their list (this page).")
    return _guard(j, todo.render_car(j, snap, p, b, car, tasks, preview=True), p, b, msg)


def sign_page(j: "Jimmy", p: "Person", b: str, msg: str = "") -> str:
    from . import consent
    html = consent.preview_page(j, p, f"{b}/sign").replace("/c/preview/agreement", f"{b}/agreement")
    return _guard(j, html, p, b, msg)


def agreement_page(j: "Jimmy", p: "Person", b: str) -> str:
    from . import agreement, consent
    la = agreement.last_approved(j.db)
    body = (f"<style>{agreement.AGREE_CSS}.agr{{max-height:none}}</style><div class='card terms'><h2 style='margin-top:0'>"
            f"{agreement.LEGAL_NAME} vendor agreement</h2><p class=sm>Version {escape(la['version'])} · {escape(p.name)}</p>"
            f"<div class=agr>{agreement.render(la['text'])}</div></div>" if la else
            "<div class=card><p>No agreement is approved yet, so vendors only get the text consent.</p></div>")
    return _guard(j, consent._shell("Vendor agreement", body, sub="Vendor agreement"), p, b)


def cars_for(j: "Jimmy", snap: Snapshot, p: "Person") -> list[tuple[Any, int]]:
    """(car, items) for each car with something for this vendor to tap."""
    from . import todo
    out = []
    for car in snap.cars:
        if any(s.vendor == p.name for s in car.steps) and todo.car_key(car):
            n = len(todo.car_tasks(j, snap, p, car))
            if n:
                out.append((car, n))
    return out


def welcome_mail(j: "Jimmy", p: "Person", by: str, b: str) -> tuple[str, str, str, str]:
    """(subject, text, html, note) of the welcome this vendor would get now, exactly as welcome.send builds it."""
    from . import agreement, consent, welcome
    need_a = agreement.needs(j.db, p)
    signing = need_a or not consent.signed(j.db, p.name)
    url = "https://jimmy.glensideauto.com/c/(their private signing link)"
    subj, text, html = welcome.compose(j, p, by=by, consent_url=url if signing else "",
                                       agreement=need_a and agreement.last_approved(j.db) is not None)
    html = html.replace(escape(url), f"{b}/sign")
    if not signing:
        note = f"{p.name} already signed, so their welcome has no signing link."
    elif agreement.last_approved(j.db) is None:
        note = "The vendor agreement isn't approved yet, so the welcome asks for text consent only."
    else:
        note = ""
    return subj, text, _guard(j, html, p, b), note


# ---- texts --------------------------------------------------------------------------------------
def sample_texts(j: "Jimmy", snap: Snapshot, p: "Person") -> list[tuple[str, str, str]]:
    """(name, when it goes out, body) for every kind of text Jimmy sends a vendor, using one of their cars."""
    from . import agreement, consent, teamtexts, todo
    pairs = [(c, s) for c in snap.cars for s in c.steps if s.vendor == p.name and s.is_open]
    car, step = pairs[0] if pairs else next((c, s) for c in sample_snapshot(j, snap, p).cars for s in c.steps)
    today = j.today()
    due = step.due or today + timedelta(days=2)
    step = dataclasses.replace(step, due=due, completed=step.completed or today)
    one = [(car, step)]
    first = consent.greet(p.name, p.kind)
    sign_url = "https://jimmy.glensideauto.com/c/(private link)"
    n, urgent = todo.summary(j, snap, p)
    page = todo.page_link(j.cfg, p.name, j.db)
    signing = "agreement" in agreement.parts_for(j, p, True)

    def wl(body: str) -> str:  # one-off texts carry the link to this car
        label, url = todo.link_for(j, p, [car]) if pairs else ("This car", page + "/car/" + car.stock)
        stop = " Reply STOP to opt out."
        return (body[: -len(stop)] + f"\n{label}: {url}\n{stop.strip()}") if body.endswith(stop) else body + f"\n{label}: {url}"
    out = [
        ("Signing link", "Once, when Connor sends the agreement (or the welcome email can't be sent)",
         consent.text_body(first, sign_url, ["consent", "agreement"] if signing else ["consent"])),
        ("Morning text", "Each work day at their text time, when something is on their list",
         teamtexts.digest_body(p, n or 3, urgent, page)),
        ("Later the same day", "Only when something new comes in after the morning text",
         teamtexts.digest_body(p, (n or 3) + 1, urgent, page, new=1)),
        ("Estimate needed", "When a job is assigned to them", wl(T.vendor_estimate_request(one))),
        ("Before photos", "When an estimate comes in without before photos", wl(T.vendor_before_photos(one))),
        ("Approved: start work", "When the buyer approves the estimate",
         T.vendor_approved(car, step, step.approved_estimate or 725.0, "estimate", due)),
        ("Hold off", "When the buyer wants to talk before approving", T.vendor_hold(car, step)),
        ("Not chosen", "When a second quote wins", T.vendor_not_chosen(car, step)),
        ("Still on track?", "The day before a job is due", wl(T.vendor_checkin(one))),
        ("Past due", "Each work day a job is late (firmer at 3 and 5 days)", wl(T.vendor_late([(car, step, 2)]))),
        ("Completed photos", "After they mark a job done without photos", wl(T.vendor_completed_photos(one))),
        ("Invoice missing", "When a finished job has no final invoice", wl(T.vendor_invoice_request(one))),
        ("Which car?", "When they text photos without a stock number", T.photo_which_car()),
    ]
    if agreement.last_approved(j.db) is not None:
        out.append(("Insurance reminder", "Days 7, 14, 21 and 28 after signing, until a certificate is on file",
                    agreement.coi_text(j, p, "due", page)[0]))
    out += [("HELP reply", "When they text HELP", T.help_text(j.cfg.support_line)),
            ("STOP reply", "When they text STOP", T.stop_confirm())]
    return out


def _bubble(body: str) -> str:
    """A text as the vendor reads it. Slashes as &#47; so the dashboard keeps full links as they're texted."""
    return escape(body).replace("/", "&#47;")


def sent_texts(j: "Jimmy", p: "Person", limit: int = 15) -> list[dict]:
    return list(reversed(j.db.messages(direction="out", person=p.name)))[:limit]


# ---- the preview page (dashboard) -------------------------------------------------------------
def hub(j: "Jimmy", snap: Snapshot, u: Any, who: str, screen: str, sample: bool, car_key: str = "") -> str:
    from .dashboard import page as dpage
    from .util import fmt_time
    vs = vendors(snap)
    p = find(snap, who) if who else (vs[0] if vs else None)
    if p is None:
        return dpage("View as vendor", "Glenside Auto Sales · see what a vendor sees",
                     "<div class=card>No vendors yet. Add vendors on the Jimmy Lists sheet.</div>" if not vs else
                     f"<div class=card>No vendor named {escape(who)}.</div>")
    screen = screen if screen in NAMES else "page"
    j.db.log(EVENT, person=p.name, actor=u.name, vendor=p.name, view=screen, sample=sample)
    shown = sample_snapshot(j, snap, p) if sample else snap
    b = base(p, sample)
    opts = "".join(f"<option value='{escape(v.name)}'{' selected' if v.name == p.name else ''}>{escape(v.name)}</option>"
                   for v in vs)
    picker = (f"<form class=vv-top method=get action='{ROOT}'><label>Vendor <select name=who onchange='this.form.submit()'>"
              f"{opts}</select></label><input type=hidden name=s value='{screen}'>"
              f"<label><input type=checkbox name=sample value=1{' checked' if sample else ''} onchange='this.form.submit()'> "
              f"Sample cars (one in every state)</label><noscript><button class=sec>Show</button></noscript></form>")
    note = (f"<div class=vv-note><b>Preview, read-only.</b> This is exactly what {escape(p.name)} sees. Nothing you tap is "
            f"saved, sent or counted as them opening their page; each button tells you what it would do. "
            + ("<b>Sample cars</b> are made up, so every kind of card shows." if sample else
               "These are their real cars right now.") + "</div>")
    tabs = "<div class=vv-tabs>" + "".join(
        f"<a class='{'on' if k == screen else ''}' href='{escape(hub_url(p, k, sample))}'>{escape(t)}</a>"
        for k, t, _ in SCREENS) + "</div>"
    when = next(w for k, _, w in SCREENS if k == screen)
    out = [picker, note, tabs, f"<p class=vv-when>{escape(when)}</p>"]

    def phone(src: str, side: str = "") -> str:
        return (f"<div class=vv-wrap><div class=vv-phone><iframe title='{escape(p.name)} preview' src='{escape(src)}'>"
                f"</iframe></div><div class=vv-side>{side}<p><a href='{escape(src)}' target=_blank rel=noopener>"
                f"Open full screen</a> (still a preview)</p></div></div>")

    if screen == "welcome":
        subj, text, _html, wnote = welcome_mail(j, p, u.name, b)
        to = (p.email or "").strip()
        out.append(f"<div class=card><b>To:</b> {escape(to) or '<i>no email on file: add one before sending</i>'}<br>"
                   f"<b>Subject:</b> {escape(subj)}" + (f"<p class=muted>{escape(wnote)}</p>" if wnote else "") + "</div>")
        out.append(f"<div class=vv-wrap><div class=vv-mail><iframe title='Welcome email' src='{b}/welcome'></iframe></div>"
                   f"<div class=vv-side><details><summary>Plain-text version (for email apps that don't show the "
                   f"design)</summary><pre>{escape(text)}</pre></details><p><a href='{b}/welcome' target=_blank "
                   f"rel=noopener>Open full screen</a></p></div></div>")
    elif screen == "sign":
        from . import agreement, consent
        done = []
        if agreement.signed_current(j.db, p.name):
            done.append("the agreement")
        if consent.signed(j.db, p.name):
            done.append("text consent")
        side = (f"<p>{escape(p.name)} already signed {' and '.join(done)}. This is the page a vendor sees before signing.</p>"
                if done else f"<p>Their link works for {consent.LINK_DAYS} days and only once.</p>")
        out.append(phone(f"{b}/sign", side))
    elif screen == "tour":
        out.append(phone(f"{b}#tour", "<p>Six short cards. They can reopen it any time from \"Show me around\" at the "
                                      "bottom of their page.</p>"))
    elif screen == "car":
        cs = cars_for(j, shown, p)
        if not cs:
            out.append("<div class=card>No cars on their list right now. Tick <b>Sample cars</b> to see this screen.</div>")
        else:
            from . import todo
            key = car_key if any(todo.car_key(c) == car_key for c, _ in cs) else todo.car_key(cs[0][0])
            side = "<div class=vv-cars>" + "".join(
                f"<a class='{'on' if todo.car_key(c) == key else ''}' href='{escape(hub_url(p, 'car', sample, todo.car_key(c)))}'>"
                f"<b>{escape(c.stock)}</b> {escape(' '.join(x for x in (c.year, c.make, c.model) if x))}"
                f"<br><small>{n} item{'s' if n != 1 else ''} for them</small></a>" for c, n in cs) + "</div>"
            out.append(phone(f"{b}/car/{quote(key, safe='')}", side))
    elif screen == "texts":
        rows = "".join(f"<div class=vv-t><h4>{escape(nm)}</h4><p>{escape(w)}</p><div class=vv-b>{_bubble(body)}</div></div>"
                       for nm, w, body in sample_texts(j, shown, p))
        sent = sent_texts(j, p)
        srows = "".join(
            f"<div class='vv-t vv-sent'><div class=vv-b>{_bubble(m.get('body') or '')}</div><div class=vv-meta>"
            f"{escape(fmt_time(j.cfg, m['ts']))} · {'text' if m.get('channel') == 'sms' else 'email'} · "
            f"{escape(m.get('status') or '')}</div></div>" for m in sent)
        out.append("<div class=vv-wrap><div class=vv-texts><h3 style='margin-top:0'>Every kind of text they can get</h3>"
                   f"<p class=muted>From (717) 899-9707. Each work day the morning text comes first; one-off texts only "
                   f"when something is off track.</p>{rows}</div><div class=vv-side><h3 style='margin-top:0'>Last texts "
                   f"Jimmy sent {escape(p.name)}</h3>"
                   + (srows or "<p class=muted>None yet.</p>") + "</div></div>")
    else:
        n = len(cars_for(j, shown, p))
        side = (f"<p><b>{n}</b> car{'s' if n != 1 else ''} with something for them to tap.</p>"
                + ("" if n or sample else "<p>Nothing open right now, so they'd see \"All done\". Tick <b>Sample cars</b> "
                                          "to see every kind of card.</p>"))
        out.append(phone(b, side))
    return dpage(f"View as vendor: {p.name}", "Glenside Auto Sales · what a vendor sees, screen by screen · read-only",
                 f"<style>{HUB_CSS}</style>" + "".join(out))


def would(action: str, path: str) -> str:
    what = WOULD.get(action) or WOULD.get(path) or "save this"
    return f"Preview only: nothing was saved or sent. On their real page, Jimmy would {what}."


# ---- routes ---------------------------------------------------------------------------------------
def register(app: Any, j: "Jimmy", need: Any) -> None:
    from fastapi import HTTPException
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    def viewer(req: Request):
        snap, u = need(req)
        if not can_view(u.role):
            raise HTTPException(404)
        return snap, u

    def vendor(req: Request, mode: str, vid: str):
        if mode not in ("real", "sample"):
            raise HTTPException(404)
        snap, u = viewer(req)
        p = find(snap, vid)
        if p is None:
            raise HTTPException(404)
        sample = mode == "sample"
        return (sample_snapshot(j, snap, p) if sample else snap), u, p, base(p, sample)

    @app.get(ROOT, response_class=HTMLResponse)
    def vv_hub(req: Request, who: str = "", s: str = "page", sample: int = 0, car: str = "") -> str:
        from .dashboard import adapt
        snap, u = viewer(req)
        return adapt(j, hub(j, snap, u, who, s, bool(sample), car), u, "/agreement")

    @app.get(ROOT + "/{mode}/{vid}", response_class=HTMLResponse)
    def vv_page(req: Request, mode: str, vid: str, msg: str = "") -> str:
        snap, _u, p, b = vendor(req, mode, vid)
        return work_page(j, snap, p, b, msg)

    @app.get(ROOT + "/{mode}/{vid}/car/{key}", response_class=HTMLResponse)
    def vv_car(req: Request, mode: str, vid: str, key: str, msg: str = "") -> str:
        snap, _u, p, b = vendor(req, mode, vid)
        html = car_page(j, snap, p, b, key, msg)
        if html is None:
            return work_page(j, snap, p, b, "That car isn't on their list, so the real link opens their list.")
        return html

    @app.get(ROOT + "/{mode}/{vid}/sign", response_class=HTMLResponse)
    def vv_sign(req: Request, mode: str, vid: str, msg: str = "") -> str:
        _snap, _u, p, b = vendor(req, mode, vid)
        return sign_page(j, p, b, msg)

    @app.get(ROOT + "/{mode}/{vid}/agreement", response_class=HTMLResponse)
    def vv_agreement(req: Request, mode: str, vid: str) -> str:
        _snap, _u, p, b = vendor(req, mode, vid)
        return agreement_page(j, p, b)

    @app.get(ROOT + "/{mode}/{vid}/welcome", response_class=HTMLResponse)
    def vv_welcome(req: Request, mode: str, vid: str) -> str:
        _snap, u, p, b = vendor(req, mode, vid)
        return welcome_mail(j, p, u.name, b)[2]

    @app.get(ROOT + "/{mode}/{vid}/photo/{photo_id}")
    def vv_photo(req: Request, mode: str, vid: str, photo_id: int) -> Response:
        snap, _u, p, _b = vendor(req, mode, vid)
        row = next((x for x in j.db.photos() if x["id"] == photo_id), None)
        found = snap.step(row["step_id"]) if row else None
        if not row or not found or found[1].vendor != p.name:
            raise HTTPException(404)
        return Response(j.photo_store.get(row["storage_key"]), media_type=row["content_type"])

    @app.get(ROOT + "/{mode}/{vid}/file/est:{est_id}")
    def vv_est(req: Request, mode: str, vid: str, est_id: int) -> Response:
        _snap, _u, p, _b = vendor(req, mode, vid)
        est = next(iter(j.db.estimates(id=[est_id])), None)
        if not est or not est["file_key"] or est["vendor"] != p.name:
            raise HTTPException(404)
        ctype = "application/pdf" if est["file_key"].endswith(".pdf") else "image/jpeg"
        return Response(j.photo_store.get(est["file_key"]), media_type=ctype)

    @app.post(ROOT + "/{mode}/{vid}/{rest:path}")
    async def vv_tap(req: Request, mode: str, vid: str, rest: str) -> Response:
        """Every button on a preview lands here: nothing is saved; back to the same screen with what it would do."""
        _snap, _u, _p, b = vendor(req, mode, vid)
        if rest == "tour":
            return Response(status_code=204)
        form = {k: str(v) for k, v in (await req.form()).items() if not hasattr(v, "read")}
        msg = quote(would(form.get("action", ""), rest.split("/")[0]))
        if rest == "sign":
            return RedirectResponse(f"{b}/sign?msg={msg}", status_code=303)
        if form.get("car"):
            return RedirectResponse(f"{b}/car/{quote(form['car'], safe='')}?msg={msg}", status_code=303)
        return RedirectResponse(f"{b}?msg={msg}", status_code=303)
