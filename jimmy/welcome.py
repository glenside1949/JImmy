"""Welcome email for new people (Marc, Dec 15: "Yes add the welcome email").

When an owner adds someone on Settings > People (or a new vendor or team member shows
up on the Jimmy Lists sheet), Jimmy sends ONE welcome email:

  * Owners, Admins and Managers (they sign in to the dashboard): their role, what the
    role can do, a sign-in link and a short "what to do first" for their role. The link
    is NOT a one-tap sign-in: it opens the sign-in page with their email filled in, they
    tap "Email me a code" and type the 6-digit code. A sign-in link that lives in a
    welcome email for days would be a password anyone with the email could use.
  * Everyone else (staff and vendors, no dashboard): their private to-do page link
    (/t/<code>) and what to do first.
  * If they haven't signed text consent yet, the consent link is IN the welcome, so
    they get one email, not a welcome and a separate consent email (jimmy/consent.py).
    A consent link that still works is reused rather than replaced.

Who it goes to, and when (my calls, Marc can veto):
  * Email only. Somebody with no email gets the consent text as before, and no welcome
    by text: texting a welcome before they sign consent isn't allowed.
  * Sends in read-only mode (onboarding happens before Go live).
  * Owners/Admins/Managers: straight to the person, also in test mode and past the pilot
    list, like dashboard sign-in codes. Staff and vendors: test mode and the pilot list
    still apply, like consent links.
  * The hourly automatic send (people added on the sheet) is held in test mode, like
    automatic consent links. "Resend welcome" on People is always there for owners.
  * Every send is in the History log ("welcome_sent"), and on the person's People card.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .util import fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

KEY = "welcome:"
DASH_ROLES = ("owner", "manager", "billing")  # sign in to the dashboard (jimmy/roles.py SIGN_IN)
MAIN_PHONE = "215-784-7052"
RESEND_GAP = timedelta(minutes=2)  # a double tap on Resend sends one email

FIRST_STEPS: dict[str, list[str]] = {
    "Admin": [
        "Open Settings. The launch checklist at the top of the Settings home shows what's left before Go live.",
        "Go to People. Check everyone's role, mobile and email, and add anyone who's missing. Each new person "
        "gets a welcome email like this one.",
        "Go to Text consent. See who has signed, and send links to anyone not asked yet.",
        "Look at Owner home and the Recon board to see where today's cars stand.",
    ],
    "Owner": [
        "Open Settings. The launch checklist at the top of the Settings home shows what's left before Go live.",
        "Go to People. Check everyone's role, mobile and email, and add anyone who's missing.",
        "Go to Text consent. See who has signed, and send links to anyone not asked yet.",
        "Look at Owner home and the Recon board to see where today's cars stand.",
    ],
    "Manager": [
        "Open the Recon board: every car, its next step and who it's waiting on.",
        "Open My list for the items that are yours today, most important first.",
        "Check Team asks and the Map.",
        "Stuck on something? Type your question in the Help box on any page.",
    ],
    "Staff": [
        "Open your page. It lists today's items, most important first. Check one off when it's done and it disappears.",
        "Add the page to your phone's home screen so it's one tap away. It's just for you: please don't share it.",
        "Once Jimmy is live you'll get one text each morning with this link, and a text only when something is urgent.",
        "Stuck on something? Type your question in the Help box at the bottom of your page.",
    ],
    "Vendor": [
        "Open your page. It shows the Glenside cars that are with you and what each one needs.",
        "Before you start work on a car, send your estimate and before photos and wait for approval. "
        "A change to an estimate needs approval before the extra work.",
        "When the work is done, add the completed photos. That starts your NET 15.",
        "Send your final invoice from the car on your page, or email it to {invoice_to} (or text a photo of it to "
        "(717) 899-9707) with the stock number on it. Jimmy files it to the car and sends it to our Bill.com for payment.",
        "Add the page to your phone's home screen so it's one tap away. It's just for you: please don't share it.",
    ],
    # Marc, Dec 18: texting is recommended; a vendor who won't text must use email (or isn't in the system and gets
    # no work from us). Dealerships use a generic service email.
    "Vendor (email)": [
        "Open your page. It shows the Glenside cars that are with you and what each one needs.",
        "You're set up for email, so check this inbox during the day: Jimmy emails you a link to your list each "
        "morning, and emails you about a car only when it needs you. Just reply to Jimmy's emails in plain words, "
        "with the stock number.",
        "Before you start work on a car, send your estimate and before photos and wait for approval. "
        "A change to an estimate needs approval before the extra work.",
        "When the work is done, add the completed photos. That starts your NET 15.",
        "Send your final invoice from the car on your page, or email it to {invoice_to} with the stock number on it. "
        "Jimmy files it to the car and sends it to our Bill.com for payment.",
        "Add the page to your phone's home screen so it's one tap away. It's just for you: please don't share it.",
    ],
}
# Marc, Dec 15: "different for our employees vs vendors". Employees: how Jimmy changes their work.
# Vendors: what's in it for them.
WHY = {
    "team": ("How Jimmy changes your work", [
        "No more chasing vendors and each other by phone: Jimmy does the follow-ups for you.",
        "One list each day, most important first, so you always know what to do next.",
        "Everyone sees where every car is, so cars get to the sale in days, not weeks.",
    ]),
    "vendor": ("What's in it for you", [
        "More work from Glenside: we send the most cars to the vendors who turn them fastest.",
        "See the cars coming your way ahead of time, so you can plan your week.",
        "Estimates approved in writing before you start, so there are no surprises.",
        "Clear expectations and less back-and-forth: one page with everything we need from you on each car.",
        "A real partnership: you're part of the team getting cars to the sale, and we want to grow with you.",
    ]),
}
ROLE_EXTRA = {
    "buyer": "As a Buyer you also approve estimates on the cars you bought, right from your page.",
    "driver": "As a Driver your page lists the car moves: pickups, drop-offs and the Manheim run.",
    "check-in inspector": "As the Check-in Inspector your page lists newly stocked cars waiting for inspection.",
    "final inspector": "As the Final Inspector your page lists cars waiting for their final check before the sale.",
    "inspector": "As an Inspector your page lists cars waiting for check-in and final inspections.",
    "billing": "As Billing you can see every car and its full history on the dashboard, and add costs and notes.",
    "parts": "As Parts your page lists the cars that need parts ordered at your location.",
}


# ---- record ----------------------------------------------------------------------------
def history(db: Any, name: str) -> list[dict]:
    try:
        return json.loads(db.get(KEY + name.strip().lower()) or "[]")
    except ValueError:
        return []


def sent(db: Any, name: str) -> bool:
    return bool(history(db, name))


def _add(db: Any, name: str, entry: dict) -> None:
    h = history(db, name)[-19:]
    h.append(entry)
    db.put(KEY + name.strip().lower(), json.dumps(h))


# ---- who they are -------------------------------------------------------------------------
def role_of(j: "Jimmy", p: "Person") -> str:
    """Admin, Owner, Manager, Vendor, or their team role (Staff, Driver, Buyer, ...)."""
    if p.kind == "vendor":
        return "Vendor"
    r = (p.role or "Staff").strip().title()
    if r == "Owner":
        from . import teamedits
        is_admin = getattr(teamedits, "is_admin", None)  # Admin role (PR 67)
        try:
            if is_admin and is_admin(j.db, p):
                return "Admin"
        except Exception:  # noqa: BLE001  (a role label never stops a welcome)
            pass
    return r


def dashboard_user(j: "Jimmy", p: "Person") -> bool:
    return p.kind == "team" and (p.role or "").strip().lower() in DASH_ROLES


def _can_do(role: str) -> str:
    from .people import ROLE_CAN
    return next((t for r, t in ROLE_CAN if r.lower() == role.lower()), "")


# ---- the email ----------------------------------------------------------------------------
def sign_in_link(j: "Jimmy", p: "Person", role: str) -> str:
    nxt = "/dashboard/settings" if role in ("Admin", "Owner") else "/dashboard"
    return (f"{j.cfg.public_base_url.rstrip('/')}/dashboard/login?e={quote((p.email or '').strip().lower())}"
            f"&next={quote(nxt)}")


def compose(j: "Jimmy", p: "Person", by: str = "", consent_url: str = "", agreement: bool = False) -> tuple[str, str, str]:
    """(subject, text body, html body)."""
    from .consent import JIMMY_NUMBER, LINK_DAYS, greet
    from .todo import page_link
    role = role_of(j, p)
    dash = dashboard_user(j, p)
    first = greet(p.name, p.kind)
    who = by if by and not by.startswith("Jimmy") else ""
    subject = f"Welcome to Jimmy, {first}" + (f": you're set up as {role}" if dash else "")
    from .billcom import inbox_address
    from . import training  # the short "how Jimmy works" video (Dec 15); the email one for email vendors (Dec 18)
    by_email = training.email_only(p, j)
    steps = [x.replace("{invoice_to}", inbox_address(j)) for x in
             (FIRST_STEPS["Vendor (email)"] if by_email else
              FIRST_STEPS.get(role if role in FIRST_STEPS else ("Vendor" if p.kind == "vendor" else "Staff")))]
    if consent_url and not dash:
        steps.insert(0, "Sign our vendor agreement (link below)." if agreement else
                     "Sign our text consent (link below) so Jimmy can text you about your work.")
    extra = ROLE_EXTRA.get(role.lower(), "")

    a = "an" if role[0] in "AEIOU" else "a"
    intro = (f"{who + ' added you to Jimmy' if who else 'You are set up in Jimmy'} as {a} {role}. Jimmy is Glenside Auto Sales' "
             f"recon assistant: it keeps every car moving from purchase to the sale, and keeps everyone's to-do "
             f"list in one place." if p.kind == "team" else
             f"Glenside Auto Sales now runs its recon work through Jimmy, our recon assistant, and you're set up "
             f"as one of our vendors.")
    if dash:
        link = sign_in_link(j, p, role)
        how = ("Open this link, tap \"Email me a code\", and type the 6-digit code Jimmy emails you. "
               f"No password. Your device stays signed in for 30 days. Your sign-in email is {p.email.strip()}.")
        main_label, main_url = "Sign in to Jimmy", link
        can = _can_do(role)
    else:
        main_url = page_link(j.cfg, p.name, j.db)
        main_label = "Open my page" if p.kind == "team" else "Open my work page"
        how = "This is your private page. It's just for you, so there's no password: please don't share the link."
        can = ""
    consent_txt = (f"Please sign our text consent so Jimmy can text you from {JIMMY_NUMBER} about your work. "
                   f"It takes a minute and works on a phone. The link is just for you and works for {LINK_DAYS} days. "
                   f"Once you sign, you can reply STOP to any text to stop them.") if consent_url else ""
    if consent_url and agreement:  # vendors: the agreement (and consent, if not signed) on one link (agreement.py)
        consent_txt = (f"Please read and sign our vendor agreement. It covers estimates and approvals, turnaround, "
                       f"payment, and insurance for our cars while they're in your care. On the same page, please sign "
                       f"up for work texts from {JIMMY_NUMBER}: texting is essential, it's how Jimmy keeps car locations "
                       f"and jobs up to date. You can also upload your certificate of insurance there. "
                       f"The link is just for you and works for {LINK_DAYS} days.")
        if by_email:
            consent_txt = (f"Please read and sign our vendor agreement. It covers estimates and approvals, turnaround, "
                           f"payment, and insurance for our cars while they're in your care. You can also upload your "
                           f"certificate of insurance there. Texting is recommended: it's the fastest way to keep car "
                           f"locations and jobs up to date. If you won't text, everything comes to this email: leave the "
                           f"text box unticked, and Jimmy emails you instead. Vendors who use neither texts nor email "
                           f"aren't in our system and can't get work from us. "
                           f"The link is just for you and works for {LINK_DAYS} days.")
    consent_head = "Vendor agreement" if agreement else "Text consent"
    m = re.search(r"[\w.+-]+@[\w.-]+\.\w+", j.cfg.support_line or "")
    help_txt = f"Questions? Call {MAIN_PHONE}" + (f" or email {m.group(0)}" if m else "") + "."

    why_title, why = WHY["vendor" if p.kind == "vendor" else "team"]
    vk = training.kind_for(p, j)
    video_url, video = training.url(j, vk), training.VIDEOS[vk]
    from . import watchstats  # the link names who watched (Reports > Training video views)
    video_url = watchstats.welcome_link(j, video_url, p.name)
    video_txt = f"Watch the {video['length']} video, {video['title']}: {video['covers']}"

    # text body
    t = [f"Hi {first},", "", intro, "", f"{why_title}:"] + [f"- {w}" for w in why] + [""]
    if can:
        t += [f"What you can do as {role}: {can}", ""]
    if extra:
        t += [extra, ""]
    from . import overview  # "What Jimmy does", every feature in plain words (Dec 16)
    about_url = (j.cfg.public_base_url or "").rstrip("/") + overview.path_for(p)
    t += [f"{main_label}:", main_url, how, "", f"New to Jimmy? {video_txt}", video_url, "",
          "What Jimmy does, every feature in plain words:", about_url, "", "What to do first:"]
    t += [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    if consent_txt:
        t += ["", f"{consent_head}:", consent_url, consent_txt]
    t += ["", help_txt, "", "Jimmy", "Glenside Auto Sales · Since 1949!"]
    text = "\n".join(t)

    # html body: charcoal and G49 red, like the dashboard
    def btn(url: str, label: str, red: bool = True) -> str:
        bg, fg = ("#c62828", "#fff") if red else ("#fff", "#1f2328")
        return (f"<a href='{escape(url)}' style='display:inline-block;background:{bg};color:{fg};text-decoration:none;"
                f"font-weight:700;padding:12px 22px;border-radius:8px;border:2px solid #c62828'>{escape(label)}</a>")
    li = "".join(f"<li style='margin:0 0 8px'>{escape(s)}</li>" for s in steps)
    h = [
        "<!doctype html><html><body style='margin:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Roboto,"
        "Helvetica,Arial,sans-serif;color:#1f2328'>",
        "<table role=presentation width='100%' cellpadding=0 cellspacing=0 style='background:#f3f4f6'><tr><td align=center "
        "style='padding:24px 12px'><table role=presentation width='100%' cellpadding=0 cellspacing=0 "
        "style='max-width:560px;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e6e8ec'>",
        "<tr><td style='background:#33373d;color:#fff;padding:18px 24px'><span style='display:inline-block;"
        "background:#c62828;color:#fff;font-weight:800;padding:4px 8px;border-radius:6px;margin-right:10px'>G49</span>"
        "<span style='font-size:20px;font-weight:700;vertical-align:middle'>Welcome to Jimmy</span></td></tr>",
        "<tr><td style='padding:24px;font-size:15px;line-height:1.5'>",
        f"<p style='margin:0 0 12px'>Hi {escape(first)},</p><p style='margin:0 0 16px'>{escape(intro)}</p>",
        (f"<p style='margin:0 0 16px'><span style='display:inline-block;background:#1f2328;color:#fff;border-radius:12px;"
         f"padding:3px 10px;font-size:13px;font-weight:700'>{escape(role)}</span></p>"),
    ]
    h.append("<div style='border-left:4px solid #c62828;background:#f9fafb;padding:12px 16px;margin:0 0 16px'>"
             f"<b>{escape(why_title)}</b><ul style='margin:6px 0 0;padding-left:18px'>"
             + "".join(f"<li style='margin:0 0 4px'>{escape(w)}</li>" for w in why) + "</ul></div>")
    if can:
        h.append(f"<p style='margin:0 0 16px;color:#33373d'><b>What you can do:</b> {escape(can)}</p>")
    if extra:
        h.append(f"<p style='margin:0 0 16px;color:#33373d'>{escape(extra)}</p>")
    h.append(f"<p style='margin:0 0 8px'>{btn(main_url, main_label)}</p>"
             f"<p style='margin:0 0 20px;font-size:13px;color:#5b616b'>{escape(how)}</p>")
    h.append(f"<a href='{escape(video_url)}' style='display:block;text-decoration:none;color:#1f2328;border:1px solid #e6e8ec;"
             f"border-radius:10px;overflow:hidden;margin:0 0 20px'><img src='{escape(training.url(j, vk))}.jpg' width=512 alt='"
             f"{escape(video['title'])} (video)' style='display:block;width:100%;height:auto;border:0'>"
             f"<span style='display:block;padding:10px 14px;font-size:14px'><b style='color:#c62828'>&#9654; Watch the "
             f"{escape(video['length'])} video:</b> {escape(video['title'])}. {escape(video['covers'])}</span></a>")
    h.append(f"<p style='margin:-8px 0 20px;font-size:14px'><a href='{escape(about_url)}' style='color:#c62828'>"
             "What Jimmy does</a>: every feature in plain words.</p>")
    h.append(f"<h3 style='margin:0 0 8px;font-size:16px'>What to do first</h3><ol style='padding-left:20px;margin:0 0 20px'>"
             f"{li}</ol>")
    if consent_txt:
        h.append("<div style='background:#fff8e1;border-radius:10px;padding:14px 16px;margin:0 0 20px'>"
                 f"<b>{consent_head}</b><p style='margin:6px 0 10px;font-size:14px'>" + escape(consent_txt) + "</p>"
                 + btn(consent_url, "Review and sign", red=False) + "</div>")
    h.append(f"<p style='margin:0;font-size:13px;color:#5b616b'>{escape(help_txt)}</p></td></tr>"
             "<tr><td style='background:#f1f2f4;color:#33373d;text-align:center;font-size:13px;font-weight:600;"
             "padding:14px'>Jimmy · Glenside Auto Sales · Since 1949!</td></tr></table>"
             f"<p style='font-size:11px;color:#9aa1ab;margin:12px 0 0'>Link not working? Copy this into your browser: "
             f"{escape(main_url)}</p></td></tr></table></body></html>")
    return subject, text, "".join(h)


# ---- sending --------------------------------------------------------------------------------
def send(j: "Jimmy", snap: "Snapshot", p: "Person", by: str, auto: bool = False,
         with_consent: bool = True, added: bool = True) -> tuple[bool, str]:
    """Email the welcome to p. by = who added them / pressed Resend, or "Jimmy (automatic)".
    with_consent: put a text-consent link in it if they haven't signed. Returns (ok, message)."""
    from . import consent
    from .askjimmy import live_outbox
    first = consent.greet(p.name, p.kind)
    to = (p.email or "").strip()
    if not to:
        return False, f"{p.name} has no email yet, so Jimmy can't send a welcome. Add their email first."
    last = history(j.db, p.name)
    if not auto and last and (t := consent._dt(last[-1].get("sent_at", ""))) and j.now() - t < RESEND_GAP:
        return True, f"Jimmy just sent {first} a welcome email."
    from . import agreement
    req, url = None, ""
    need_a = agreement.needs(j.db, p)  # vendors: the approved agreement rides on the same link, so no second email
    if with_consent and (need_a or not consent.signed(j.db, p.name)):
        if need_a:
            pend = agreement.pending(j, p.name, agreement.last_approved(j.db)["version"])
            url = consent.link(j, pend["token"]) if pend else ""
        else:
            url = consent.open_link(j, p.name)
        if not url:
            req = consent.new_request(j, p, "email", to, by, auto=auto, via="welcome",
                                      parts=agreement.parts_for(j, p, True))
            url = consent.link(j, req["token"])
    role = role_of(j, p)
    subject, body, html = compose(j, p, by if added else "", url, agreement=need_a)
    direct = dashboard_user(j, p)  # a sign-in invite goes straight to them, like sign-in codes
    ob = live_outbox(j, direct=direct)
    try:
        ok = ob.send(person=p.name, channel="email", to=to, body=body, subject=subject, html=html,
                     kind="welcome", count_toward_cap=False)
    except Exception as e:  # noqa: BLE001
        j.db.log("welcome_failed", person=p.name, actor=by, to=to, role=role, error=str(e)[:600])
        return False, f"The welcome email to {first} didn't go out. {str(e)[:450]}"
    if not ok:
        from .channels import why_blocked
        why = getattr(ob, "last_block", "")
        j.db.log("welcome_blocked", person=p.name, actor=by, to=to, role=role, reason=why or "blocked")
        return False, f"Jimmy didn't send {first} a welcome. {why_blocked(ob, first)} See the History log."
    if req is not None:
        consent.record_sent(j, req)
    test = bool(j.cfg.test_mode) and not direct
    _add(j.db, p.name, {"sent_at": j.now().isoformat(), "by": by, "to": to, "role": role,
                        "consent": bool(url), "auto": auto, "test_mode": test})
    j.db.log("welcome_sent", person=p.name, actor=by, to=to, role=role, consent_link=bool(url), auto=auto,
             dashboard=direct, read_only=bool(j.cfg.read_only), test_mode=test)
    extra = " (test mode: it went to the test email)" if test else ""
    return True, (f"Jimmy emailed {first} a welcome{' with their text consent link' if url else ''}{extra}.")


def resend(j: "Jimmy", snap: "Snapshot", by: "Person", name: str) -> tuple[bool, str]:
    p = snap.person(name)
    if p is None:
        return False, f"No one named {name}."
    return send(j, snap, p, by.name, added=False)


def people_line(j: "Jimmy", p: "Person", base: str) -> str:
    """On each person's People card (owners): when the welcome went out, and Resend."""
    h = history(j.db, p.name)
    if h:
        e = h[-1]
        try:
            from datetime import datetime
            when = fmt_time(j.cfg, datetime.fromisoformat(e["sent_at"]))
        except (KeyError, ValueError):
            when = ""
        state = (f"Welcome emailed {when}" + (f" by {e['by']}" if e.get("by") and not str(e["by"]).startswith("Jimmy")
                                                else " automatically" if e.get("auto") else "")
                 + (" (test mode)" if e.get("test_mode") else ""))
        label = "Resend welcome"
    else:
        state, label = "Welcome email: not sent yet", "Send welcome"
    if not (p.email or "").strip():
        return f"<div class=sm style='margin-top:4px'>✉️ {escape(state)} · add an email to send one</div>"
    return (f"<form method=post action='{escape(base)}/people' class=pp style='margin-top:4px'>"
            f"<input type=hidden name=action value=welcome><input type=hidden name=who value='{escape(p.name)}'>"
            f"<span class=sm>✉️ {escape(state)}</span> <button class=off>{label}</button></form>")
