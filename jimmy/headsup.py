"""One-time "Jimmy starts Monday" heads-up email (Marc, Dec 17: "send it through the platform with a video on
their role so they know what Jimmy is and the capabilities. Vendors would be a how to and overview. Any staff
would show a full overview").

Settings > People & access > Heads-up before launch (/dashboard/headsup), Owners, Admins and Managers:
  * Two versions. Vendors: the vendor how-to video and "What Jimmy does" for vendors. Everyone else, whatever
    their role: the whole overview, "How a car moves through Jimmy" and "How Jimmy works for the Glenside team",
    and "What Jimmy does".
  * Pick who gets it (vendors, staff, or both), see a preview of each version, see how many it goes to and who
    has no email, and email both versions to yourself first.
  * Email, and a text too (Marc, Dec 17: "I would like to text them as well. Might as well include the opt in").
    Anyone who hasn't signed text consent gets their signing link in the email and in the text. For them the
    text IS the one-time opt-in request, worded like Jimmy's consent texts ("one-time request", Msg & data
    rates, HELP, STOP), and it follows the same rules: 8 AM to 8 PM Eastern Monday to Saturday, not to anyone
    who texted STOP, at most one consent text a day and three in 30 days. Vendors who still need to sign the
    agreement get the same agreement + consent link the welcome would use. Monday's welcome reuses the link.
  * Once per person and channel: someone who already got the heads-up email (or text) isn't sent it again. By default people who already got their
    welcome email are skipped too (they already know).
  * Test mode and the pilot list apply, like welcomes to staff and vendors. A person the pilot list held back
    isn't marked as sent, so pressing Send again later reaches them.
  * Sends in read-only mode, like welcomes (it's onboarding, before Go live).
  * Every send is in the History log ("headsup_sent"), and listed on the page.

This is NOT the welcome email (welcome.py). The welcome, with the person's own page link and the agreement or
consent link, still goes out person by person from Monday. The heads-up tells people it's coming.
"""
from __future__ import annotations

import json
from html import escape
from typing import TYPE_CHECKING, Any

from .util import fmt_time, local

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

KEY = "headsup:"
PREVIEW_LINK = "https://jimmy.glensideauto.com/c/their-own-link"  # previews only: each person gets their own
K_START = "setting:headsup_start"
START = "Monday, December 21"
VENDOR_QUESTIONS = "info@glensideauto.com"

VENDOR_CHANGES = [
    "One private work page with the Glenside cars that are with you and what each one needs. No app to install and "
    "no password.",
    "Send your estimate and before photos from that page, and get a written approval before you start. A change to "
    "an estimate gets approved before the extra work, so there are no surprises.",
    "When the work is done, add the completed photos, and tell us where each job stands with one tap.",
    "See the cars coming your way ahead of time, so you can plan your week.",
    "Jimmy texts you about your Glenside work. Texting is essential: it's how we keep car locations and jobs up to "
    "date, so please sign up when your welcome email asks.",
]
TEAM_CHANGES = [
    "No more chasing vendors and each other by phone: Jimmy does the follow-ups for you.",
    "One list each day, most important first. Check an item off and it disappears.",
    "Everyone sees where every car is and what it's waiting on, so cars get to the sale in days, not weeks.",
    "Need something from a teammate? Ask in Jimmy and it lands at the top of their list.",
    "Texting is essential: one text each morning with your list, and a text only when something is urgent.",
]


# ---- record ---------------------------------------------------------------------------------------
def start(db: Any) -> str:
    return (db.get(K_START) or "").strip() or START


def history(db: Any, name: str) -> dict:
    try:
        return json.loads(db.get(KEY + name.strip().lower()) or "{}")
    except ValueError:
        return {}


def sent(db: Any, name: str) -> bool:
    return bool(history(db, name))


def got(db: Any, name: str, channel: str) -> bool:
    h = history(db, name)
    return bool(h.get(f"{channel}_at") or (channel == "email" and h.get("sent_at")))


def _mark(j: "Jimmy", name: str, channel: str, by: str, to: str) -> None:
    h = history(j.db, name)
    h.update({f"{channel}_at": j.now().isoformat(), f"{channel}_to": to, "by": by,
              "test_mode": bool(j.cfg.test_mode)})
    h.setdefault("sent_at", h[f"{channel}_at"])
    j.db.put(KEY + name.strip().lower(), json.dumps(h))


# ---- who --------------------------------------------------------------------------------------------
def audience(snap: "Snapshot", who: str) -> list["Person"]:
    """Active people: who = vendors, staff or both."""
    pool = (snap.vendors if who in ("vendors", "both") else []) + (snap.team if who in ("staff", "both") else [])
    return [p for p in pool if (p.contact_status or "Active") == "Active"]


def videos_for(j: "Jimmy", p: "Person") -> list[str]:
    """Vendors: the vendor how-to. Everyone else (Marc, Dec 17: "Anyone other than VENDOR would get the whole
    overview"): the full overview, the same two videos for every role."""
    if p.kind == "vendor":
        return ["vendors"]
    return ["process", "team"]


def wants(j: "Jimmy", p: "Person", text: bool) -> list[str]:
    """The channels this person can still get the heads-up on."""
    from .util import norm_phone
    out = []
    if (p.email or "").strip() and not got(j.db, p.name, "email"):
        out.append("email")
    if text and norm_phone(p.mobile or "") and not got(j.db, p.name, "sms") \
            and not j.db.contact(p.name).get("opted_out"):
        out.append("sms")
    return out


def plan(j: "Jimmy", snap: "Snapshot", who: str, skip_welcomed: bool = True,
         text: bool = True) -> dict[str, list["Person"]]:
    """Split the audience: send / no_email (no email or mobile) / done (already got it) / welcomed (skipped)."""
    from . import welcome
    out: dict[str, list[Person]] = {"send": [], "no_email": [], "done": [], "welcomed": []}
    for p in audience(snap, who):
        if not ((p.email or "").strip() or (text and (p.mobile or "").strip())):
            out["no_email"].append(p)
        elif not wants(j, p, text):
            out["done"].append(p)
        elif skip_welcomed and welcome.sent(j.db, p.name) and not sent(j.db, p.name):
            out["welcomed"].append(p)
        else:
            out["send"].append(p)
    return out


# ---- the email ----------------------------------------------------------------------------------------
def compose(j: "Jimmy", p: "Person", url: str = "", agreement: bool = False) -> tuple[str, str, str]:
    """(subject, text body, html body). url = their signing link (text consent, plus the vendor agreement when
    agreement=True), if they haven't signed."""
    from . import overview, training, welcome
    from .consent import greet
    vendor = p.kind == "vendor"
    first = greet(p.name, p.kind)
    day = start(j.db)
    base = (j.cfg.public_base_url or "").rstrip("/")
    about_url = base + overview.path_for(p)
    vids = [(k, training.VIDEOS[k], training.url(j, k)) for k in videos_for(j, p)]
    got_welcome = welcome.sent(j.db, p.name)

    if vendor:
        subject = f"Starting {day.split(',')[0]}: Glenside's recon work runs through Jimmy"
        intro = (f"Starting {day}, Glenside Auto Sales will run its recon work through Jimmy, our new recon assistant. "
                 "Jimmy keeps every car moving from purchase to the sale, and gives you one page with everything we "
                 "need from you on each car.")
        changes_title, changes = "What changes for you", VENDOR_CHANGES
        video_intro = "Please watch this short video before then. It shows exactly how it works:"
        nxt = ([] if got_welcome else
               [f"Starting {day.split(',')[0]} you'll get a welcome email from Jimmy with the link to your own work page.",
                "In it, sign our vendor agreement and sign up for work texts. It takes a few minutes on a phone."]) + [
            "Then the Glenside cars that are with you show up on your page, with what each one needs.",
        ]
        if got_welcome:
            nxt.insert(0, "You already have your welcome email from Jimmy with your work page link. Keep it handy, "
                          "and sign the agreement and text sign-up in it if you haven't yet.")
        if url:
            nxt[0:2] = ["Sign " + ("our vendor agreement and " if agreement else "") + "up for work texts now, with "
                        "the link below, so you're ready on day one.",
                        f"Starting {day.split(',')[0]} you'll get a welcome email from Jimmy with the link to your own "
                        "work page."] if not got_welcome else nxt[0:1]
        ask = f"Questions? Email {VENDOR_QUESTIONS}."
        today = "There's nothing to do today except watch the video."
    else:
        subject = f"Starting {day.split(',')[0]}: Jimmy goes live at Glenside"
        intro = (f"Starting {day}, we run recon through Jimmy, our new recon assistant. Jimmy keeps every car moving "
                 "from purchase to the sale, follows up with vendors for us, and keeps everyone's to-do list in one place.")
        changes_title, changes = "How Jimmy changes your work", TEAM_CHANGES
        video_intro = "Please watch these two before then. The first shows how a car moves through Jimmy, the second how your day works:"
        if got_welcome:
            nxt = ["You already have your welcome email from Jimmy with your link. Keep it handy, and sign the text "
                   "sign-up in it if you haven't yet."]
        else:
            nxt = ["You'll get a welcome email from Jimmy with your own link."]
        if url:
            nxt.insert(0, "Sign up for work texts now, with the link below. It takes a minute on a phone. Texting is "
                          "essential: it's how Jimmy keeps car locations and work moving.")
        elif not got_welcome:
            nxt[0] += " Please sign the text sign-up in it the same day: texting is essential."
        nxt += [f"From {day.split(',')[0]}, Jimmy texts you one link each morning to your list, plus urgent texts only.",
                "Stuck on something? Type your question in the Help box in Jimmy, or ask your manager."]
        ask = "Questions? Ask your manager."
        today = "There's nothing to do today except watch the videos."

    # text body
    t = [f"Hi {first},", "", intro, "", f"{changes_title}:"] + [f"- {c}" for c in changes] + ["", video_intro]
    for _, v, vurl in vids:
        t += [f"- {v['title']} ({v['length']}): {vurl}", f"  {v['covers']}"]
    t += ["", f"What Jimmy does, every feature in plain words: {about_url}", "", "What happens next:"]
    t += [f"{i}. {s}" for i, s in enumerate(nxt, 1)]
    from .consent import LINK_DAYS
    sign_head = "Sign our vendor agreement and work texts" if agreement else "Sign up for work texts"
    sign_txt = (("Read and sign our vendor agreement, and sign up for work texts from Jimmy. " if agreement
                 else "Sign up for work texts from Jimmy. ")
                + f"The link is just for you and works for {LINK_DAYS} days. Once you sign, reply STOP to any text "
                  "to stop them.")
    if url:
        t += ["", f"{sign_head}:", url, sign_txt]
        today = "Today: watch the video" + ("s" if len(vids) > 1 else "") + " and sign up."
    t += ["", today, ask, "", "Jimmy", "Glenside Auto Sales · Since 1949!"]
    text = "\n".join(t)

    # html: charcoal and G49 red, like the welcome email
    def video_card(v: dict, url: str, main: bool) -> str:
        return (f"<a href='{escape(url)}' style='display:block;text-decoration:none;color:#1f2328;border:1px solid "
                f"{'#c62828' if main else '#e6e8ec'};border-radius:10px;overflow:hidden;margin:0 0 14px'>"
                f"<img src='{escape(url)}.jpg' width=512 alt='{escape(v['title'])} (video)' style='display:block;"
                f"width:100%;height:auto;border:0'><span style='display:block;padding:10px 14px;font-size:14px'>"
                f"<b style='color:#c62828'>&#9654; Watch: {escape(v['title'])}</b> ({escape(v['length'])})<br>"
                f"<span style='color:#5b616b'>{escape(v['covers'])}</span></span></a>")
    h = [
        "<!doctype html><html><body style='margin:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Roboto,"
        "Helvetica,Arial,sans-serif;color:#1f2328'>",
        "<table role=presentation width='100%' cellpadding=0 cellspacing=0 style='background:#f3f4f6'><tr><td align=center "
        "style='padding:24px 12px'><table role=presentation width='100%' cellpadding=0 cellspacing=0 "
        "style='max-width:560px;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e6e8ec'>",
        "<tr><td style='background:#33373d;color:#fff;padding:18px 24px'><span style='display:inline-block;"
        "background:#c62828;color:#fff;font-weight:800;padding:4px 8px;border-radius:6px;margin-right:10px'>G49</span>"
        f"<span style='font-size:20px;font-weight:700;vertical-align:middle'>Jimmy starts {escape(day.split(',')[0])}</span>"
        "</td></tr>",
        "<tr><td style='padding:24px;font-size:15px;line-height:1.5'>",
        f"<p style='margin:0 0 12px'>Hi {escape(first)},</p><p style='margin:0 0 16px'>{escape(intro)}</p>",
        "<div style='border-left:4px solid #c62828;background:#f9fafb;padding:12px 16px;margin:0 0 18px'>"
        f"<b>{escape(changes_title)}</b><ul style='margin:6px 0 0;padding-left:18px'>"
        + "".join(f"<li style='margin:0 0 4px'>{escape(c)}</li>" for c in changes) + "</ul></div>",
        f"<p style='margin:0 0 10px'><b>{escape(video_intro)}</b></p>",
    ]
    h += [video_card(v, vurl, i == 0) for i, (_, v, vurl) in enumerate(vids)]
    h.append(f"<p style='margin:0 0 20px;font-size:14px'><a href='{escape(about_url)}' style='color:#c62828'>"
             "What Jimmy does</a>: every feature in plain words.</p>")
    h.append("<h3 style='margin:0 0 8px;font-size:16px'>What happens next</h3><ol style='padding-left:20px;margin:0 0 16px'>"
             + "".join(f"<li style='margin:0 0 8px'>{escape(s)}</li>" for s in nxt) + "</ol>")
    if url:
        h.append("<div style='background:#fff8e1;border-radius:10px;padding:14px 16px;margin:0 0 18px'>"
                 f"<b>{escape(sign_head)}</b><p style='margin:6px 0 10px;font-size:14px'>{escape(sign_txt)}</p>"
                 f"<a href='{escape(url)}' style='display:inline-block;background:#c62828;color:#fff;text-decoration:none;"
                 "font-weight:700;padding:12px 22px;border-radius:8px'>Review and sign</a></div>")
    h.append(f"<p style='margin:0 0 6px'>{escape(today)}</p>"
             f"<p style='margin:0;font-size:13px;color:#5b616b'>{escape(ask)}</p></td></tr>"
             "<tr><td style='background:#f1f2f4;color:#33373d;text-align:center;font-size:13px;font-weight:600;"
             "padding:14px'>Jimmy · Glenside Auto Sales · Since 1949!</td></tr></table></td></tr></table></body></html>")
    return subject, text, "".join(h)


def sample(j: "Jimmy", snap: "Snapshot", kind: str) -> "Person":
    """Someone to show the preview for: a real person of that kind, else a made-up one."""
    from .models import Person
    pool = audience(snap, "vendors" if kind == "vendor" else "staff")
    if pool:
        return pool[0]
    return Person(id="sample", name="Sample Vendor" if kind == "vendor" else "Sample Person", kind="vendor" if kind == "vendor" else "team")


# ---- sending -------------------------------------------------------------------------------------------
def text_for(j: "Jimmy", p: "Person", url: str = "", agreement: bool = False) -> str:
    """The heads-up text. With url (not signed yet) it is the one-time opt-in request, worded like consent texts."""
    from . import training
    from .consent import BUSINESS, greet
    first = greet(p.name, p.kind)
    day = start(j.db)
    short = day.split(",")[0][:3] + " " + day.split(",", 1)[1].strip()[:3] + " " + day.split()[-1] \
        if "," in day and len(day.split()) >= 3 else day
    video = training.url(j, "vendors" if p.kind == "vendor" else "process")
    what = ("our recon work runs through Jimmy, our recon assistant" if p.kind == "vendor"
            else "Jimmy, our recon assistant, goes live")
    if url:
        sign = "our vendor agreement and text consent" if agreement else "our text consent"
        texts = ("Jimmy will text you about the cars you work on with us" if p.kind == "vendor"
                 else "Jimmy will text you about your work")
        return (f"{BUSINESS}: Hi {first}, starting {short}, {what}. {texts}. One-time request: "
                f"please sign {sign}: {url} Video: {video} Msg & data rates may apply. Reply HELP for help, "
                f"STOP to opt out.")
    return (f"{BUSINESS}: Hi {first}, starting {short}, {what}. Watch the short video: {video} "
            f"Reply STOP to opt out.")


def _link(j: "Jimmy", p: "Person", by: str, channel: str, to: str) -> tuple[str, bool, dict | None]:
    """(signing url, agreement?, new request to record once sent). '' if they've signed everything."""
    from . import agreement, consent
    need_a = agreement.needs(j.db, p)
    if not need_a and consent.signed(j.db, p.name):
        return "", False, None
    url = ""
    if need_a:
        pend = agreement.pending(j, p.name, agreement.last_approved(j.db)["version"])
        url = consent.link(j, pend["token"]) if pend else ""
    else:
        url = consent.open_link(j, p.name)
    if url:
        return url, need_a, None
    req = consent.new_request(j, p, channel, to, by, via="headsup", parts=agreement.parts_for(j, p, True))
    return consent.link(j, req["token"]), need_a, req


def send_to(j: "Jimmy", p: "Person", by: str, text: bool = True) -> tuple[bool, str]:
    """The heads-up to one person: email and/or text. (anything went out, why something didn't)."""
    from . import consent
    from .askjimmy import live_outbox
    from .channels import why_blocked
    from .util import norm_phone
    chans = wants(j, p, text)
    ob = live_outbox(j, direct=False)  # test mode and the pilot list apply; sends in read-only mode
    url, agr, req = "", False, None
    went, why = [], []
    for ch in chans:
        to = (p.email or "").strip() if ch == "email" else norm_phone(p.mobile or "")
        if ch == "sms":
            if not consent_needed(j, p):
                lt = local(j.cfg, j.now())
                if lt.weekday() not in consent.TEXT_DAYS or not (consent.TEXT_HOURS[0] <= lt.hour < consent.TEXT_HOURS[1]):
                    why.append("text: texts go out 8 AM to 8 PM Eastern, Monday to Saturday")
                    continue
            else:
                ok_to, no = consent._check(j, p, "sms")
                if not ok_to:
                    why.append("text: " + no)
                    continue
        if not url and (ch == "email" or consent_needed(j, p)):
            url, agr, req = _link(j, p, by, ch, to)
        if ch == "email":
            subject, body, html = compose(j, p, url, agr)
            kw = {"subject": subject, "html": html}
        else:
            body, kw = text_for(j, p, url, agr), {}
        try:
            ok = ob.send(person=p.name, channel=ch, to=to, body=body, kind="headsup", count_toward_cap=False, **kw)
        except Exception as e:  # noqa: BLE001
            j.db.log("headsup_failed", person=p.name, actor=by, channel=ch, to=to, error=str(e)[:600])
            why.append(("email: " if ch == "email" else "text: ") + str(e)[:200])
            continue
        if not ok:
            j.db.log("headsup_blocked", person=p.name, actor=by, channel=ch, to=to,
                     reason=getattr(ob, "last_block", "") or "blocked")
            why.append(("email: " if ch == "email" else "text: ") + why_blocked(ob, p.name, ch).rstrip("."))
            continue
        if req is not None:
            consent.record_sent(j, req)
            req = None
        _mark(j, p.name, ch, by, to)
        went.append(ch)
        j.db.log("headsup_sent", person=p.name, actor=by, channel=ch, to=to, kind=p.kind, videos=videos_for(j, p),
                 sign_link=bool(url), test_mode=bool(j.cfg.test_mode), read_only=bool(j.cfg.read_only))
    return bool(went), "; ".join(why)


def consent_needed(j: "Jimmy", p: "Person") -> bool:
    from . import agreement, consent
    return agreement.needs(j.db, p) or not consent.signed(j.db, p.name)


def send_all(j: "Jimmy", snap: "Snapshot", who: str, by: str, skip_welcomed: bool = True, text: bool = True) -> str:
    if who not in ("vendors", "staff", "both"):
        return "Pick who gets it: vendors, staff, or both."
    pl = plan(j, snap, who, skip_welcomed, text)
    ok, failed = 0, []
    for p in pl["send"]:
        good, why = send_to(j, p, by, text)
        if good:
            ok += 1
        if why:
            failed.append(f"{p.name} ({why.rstrip('.')})")
    j.db.log("headsup_run", person=by, actor=by, audience=who, sent=ok, failed=len(failed),
             no_email=[p.name for p in pl["no_email"]], skipped_done=len(pl["done"]),
             skipped_welcomed=len(pl["welcomed"]), test_mode=bool(j.cfg.test_mode))
    bits = [f"Jimmy sent the heads-up to {ok} {'person' if ok == 1 else 'people'}"
            + (" (test mode: it went to the test email and phone)" if j.cfg.test_mode and ok else "") + "."]
    if failed:
        bits.append(f"{len(failed)} not fully sent: " + "; ".join(failed[:8]) + ("; ..." if len(failed) > 8 else "")
                    + ". Press Send again later to reach them.")
    if pl["no_email"]:
        bits.append(f"{len(pl['no_email'])} have no email or mobile: " + ", ".join(p.name for p in pl["no_email"]) + ".")
    if pl["done"]:
        bits.append(f"{len(pl['done'])} already had it.")
    if pl["welcomed"]:
        bits.append(f"{len(pl['welcomed'])} skipped because they already got their welcome email.")
    return " ".join(bits)


def send_me(j: "Jimmy", snap: "Snapshot", u: Any) -> str:
    """Both versions to the person who pressed the button, straight to them (not test mode or the pilot list)."""
    from .askjimmy import live_outbox
    to = (u.email or "").strip()
    if not to:
        return "Jimmy has no email for you."
    ob = live_outbox(j, direct=True)
    n = 0
    for kind in ("vendor", "staff"):
        p = sample(j, snap, kind)
        subject, body, html = compose(j, p, PREVIEW_LINK, agreement=kind == "vendor")
        body += ("\n\n---\nThe text, for anyone who hasn't signed yet:\n" + text_for(j, p, PREVIEW_LINK, kind == "vendor")
                 + "\n\nThe text, for anyone who has:\n" + text_for(j, p))
        try:
            if ob.send(person=u.name, channel="email", to=to, body=body, html=html, kind="headsup_preview",
                       subject=f"[Preview: {'vendor' if kind == 'vendor' else 'staff'} version, as {p.name}] {subject}",
                       count_toward_cap=False):
                n += 1
        except Exception as e:  # noqa: BLE001
            return f"The preview didn't go out. {str(e)[:300]}"
    j.db.log("headsup_preview_sent", person=u.name, actor=u.name, to=to, count=n)
    return f"Jimmy emailed you both versions at {to}." if n == 2 else "The preview didn't go out. See the History log."


def save_start(j: "Jimmy", by: str, day: str) -> str:
    day = " ".join((day or "").split())[:40]
    j.db.put(K_START, day)
    j.db.log("headsup_settings", person=by, actor=by, start=day or START)
    return f"Saved. The heads-up says Jimmy starts {day or START}."


# ---- the page ----------------------------------------------------------------------------------------------
def page_body(j: "Jimmy", snap: "Snapshot", base: str = "/dashboard") -> str:
    cfg = j.cfg
    day = start(j.db)
    if cfg.test_mode:
        mode = ("<p class=flash style='background:#fff4e5'><b>Test mode is on.</b> Every heads-up goes to the test email "
                f"({escape(cfg.test_email or cfg.alert_email or 'none set')}), labeled with who it was for, and that person "
                "is marked as sent. Turn test mode off on <a href='/dashboard/pilot'>Test mode and pilot list</a> before "
                "the real send.</p>")
    elif cfg.allow_list:
        mode = ("<p class=flash style='background:#fff4e5'><b>The pilot list is on.</b> Only people on it get the "
                "heads-up. Everyone else is held back and stays unsent, so after you clear the pilot list, Send again "
                "reaches them. <a href='/dashboard/pilot'>Test mode and pilot list</a></p>")
    else:
        mode = "<p class=muted>Test mode is off and there's no pilot list: Send goes to the real people below.</p>"
    mode += ("<p class=muted>Texts: anyone who hasn't signed text consent gets their signing link in the email and the "
             "text (the text is the one-time opt-in request, with HELP and STOP). Texts go out 8 AM to 8 PM Eastern, "
             "Monday to Saturday, never to anyone who texted STOP, and at most one consent text a day per person. "
             "Someone a text missed stays on the list, so Send again later reaches them.</p>")

    def counts(who: str, label: str) -> str:
        pl = plan(j, snap, who, True)
        allp = plan(j, snap, who, False)
        miss = ", ".join(escape(p.name) for p in pl["no_email"]) or "none"
        from . import consent
        uns = sum(1 for p in pl["send"] if not consent.signed(j.db, p.name))
        return (f"<tr><td><b>{label}</b></td><td>{len(pl['send'])}<br><small class=muted>{uns} get the sign-up link"
                f"</small></td><td>{len(allp['send'])}</td>"
                f"<td>{len(pl['done'])}</td><td>{len(pl['no_email'])}<br><small class=muted>{miss}</small></td></tr>")
    table = ("<table class=rt style='width:100%;border-collapse:collapse'><tr><th align=left>Who</th>"
             "<th align=left>Would get it</th><th align=left>Incl. people already welcomed</th>"
             "<th align=left>Already got it</th><th align=left>No email or mobile</th></tr>"
             + counts("vendors", "Vendors") + counts("staff", "Staff") + "</table>")

    done = sorted(((p, history(j.db, p.name)) for p in audience(snap, "both") if sent(j.db, p.name)),
                  key=lambda x: x[1].get("sent_at", ""), reverse=True)
    from datetime import datetime

    def when(s: str) -> str:
        try:
            return fmt_time(cfg, datetime.fromisoformat(s))
        except ValueError:
            return ""
    sent_list = "".join(f"<li>{escape(p.name)} <small class=muted>· {'vendor' if p.kind == 'vendor' else 'staff'} · "
                        f"{escape(when(h.get('sent_at', '')))} by {escape(h.get('by', ''))}"
                        f"{' · test mode' if h.get('test_mode') else ''}</small></li>" for p, h in done)

    pv = "".join(
        f"<div style='flex:1 1 340px;min-width:300px'><h4 style='margin:0 0 6px'>{t}</h4><p class=muted style='margin:0 0 6px'>"
        f"Shown as {escape(sample(j, snap, k).name)}. {note}</p><iframe src='{base}/headsup/preview?kind={k}' title='{t}' "
        "style='width:100%;height:720px;border:1px solid #e6e8ec;border-radius:10px;background:#f3f4f6'></iframe></div>"
        for k, t, note in (("vendor", "Vendor version", "How-to video and What Jimmy does for vendors."),
                           ("staff", "Staff version", "Everyone who isn't a vendor, any role: "
                                                      "the whole overview, same videos.")))
    return (
        "<div class=card id=headsup><h3 style='margin-top:0'>Heads-up: Jimmy starts " + escape(day) + "</h3>"
        "<p>One email and one text to everyone before launch: what Jimmy is, what it does for them, a video for their "
        "role, and the text sign-up for anyone who hasn't signed. Each person gets it once. This is not the "
        "welcome email: welcomes, with each person's own link and sign-up, still go out one by one.</p>"
        f"{mode}"
        f"<form method=post action='{base}/headsup' style='margin:8px 0'><input type=hidden name=action value=start>"
        f"<label>Start day in the email <input name=start value='{escape(day)}' style='width:220px'></label> "
        "<button class=off>Save</button></form>"
        f"{table}</div>"
        f"<div class=card><h3 style='margin-top:0'>Preview</h3><div style='display:flex;gap:16px;flex-wrap:wrap'>{pv}</div>"
        f"<form method=post action='{base}/headsup' style='margin-top:12px'><input type=hidden name=action value=me>"
        "<button class=off>Email me both versions</button> <small class=muted>Straight to you, to read on your phone "
        "first. The texts are at the bottom of each.</small></form>"
        + "".join(f"<p style='margin:10px 0 0'><b>{t}</b><br><span style='display:inline-block;background:#e9f2ff;"
                  f"border-radius:14px;padding:8px 12px;max-width:520px;font-size:14px'>{escape(x)}</span></p>"
                  for t, x in (("Vendor text, not signed yet", text_for(j, sample(j, snap, "vendor"), PREVIEW_LINK, True)),
                               ("Staff text, not signed yet", text_for(j, sample(j, snap, "staff"), PREVIEW_LINK)),
                               ("Staff text, already signed", text_for(j, sample(j, snap, "staff")))))
        + "</div>"
        f"<div class=card><h3 style='margin-top:0'>Send</h3><form method=post action='{base}/headsup'>"
        "<input type=hidden name=action value=send>"
        "<p><label><input type=radio name=who value=vendors> Vendors</label> &nbsp; "
        "<label><input type=radio name=who value=staff> Staff</label> &nbsp; "
        "<label><input type=radio name=who value=both checked> Both</label></p>"
        "<p><label><input type=checkbox name=text value=on checked> Text them too (with the sign-up link for anyone "
        "who hasn't signed)</label></p>"
        "<p><label><input type=checkbox name=skip_welcomed value=on checked> Skip people who already got their welcome "
        "email</label></p>"
        "<p><label><input type=checkbox name=confirm value=on required> I've read both versions. Send it now.</label></p>"
        "<p><button>Send heads-up</button></p></form>"
        + (f"<h4>Sent ({len(done)})</h4><ul>{sent_list}</ul>" if done else "<p class=muted>Not sent to anyone yet.</p>")
        + "</div>")
