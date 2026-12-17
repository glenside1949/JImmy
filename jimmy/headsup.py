"""One-time "Jimmy starts Monday" heads-up email (Marc, Dec 17: "send it through the platform with a video on
their role so they know what Jimmy is and the capabilities. Vendors would be a how to and overview. Any staff
would show a full overview").

Settings > People & access > Heads-up before launch (/dashboard/headsup), Owners, Admins and Managers:
  * Two versions. Vendors: the vendor how-to video and "What Jimmy does" for vendors. Everyone else, whatever
    their role: the whole overview, "How a car moves through Jimmy" and "How Jimmy works for the Glenside team",
    and "What Jimmy does".
  * Pick who gets it (vendors, staff, or both), see a preview of each version, see how many it goes to and who
    has no email, and email both versions to yourself first.
  * Email only. Most people haven't signed text consent yet, and texting them before they sign isn't allowed.
  * Once per person: someone who already got the heads-up is skipped. By default people who already got their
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

from .util import fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot

KEY = "headsup:"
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


def plan(j: "Jimmy", snap: "Snapshot", who: str, skip_welcomed: bool = True) -> dict[str, list["Person"]]:
    """Split the audience: send / no_email / done (already got the heads-up) / welcomed (skipped)."""
    from . import welcome
    out: dict[str, list[Person]] = {"send": [], "no_email": [], "done": [], "welcomed": []}
    for p in audience(snap, who):
        if sent(j.db, p.name):
            out["done"].append(p)
        elif skip_welcomed and welcome.sent(j.db, p.name):
            out["welcomed"].append(p)
        elif not (p.email or "").strip():
            out["no_email"].append(p)
        else:
            out["send"].append(p)
    return out


# ---- the email ----------------------------------------------------------------------------------------
def compose(j: "Jimmy", p: "Person") -> tuple[str, str, str]:
    """(subject, text body, html body)."""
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
            nxt = ["You'll get a welcome email from Jimmy with your own link and a text sign-up. Please sign it the same "
                   "day: texting is essential, it's how Jimmy keeps car locations and work moving."]
        nxt += [f"From {day.split(',')[0]}, Jimmy texts you one link each morning to your list, plus urgent texts only.",
                "Stuck on something? Type your question in the Help box in Jimmy, or ask your manager."]
        ask = "Questions? Ask your manager."
        today = "There's nothing to do today except watch the videos."

    # text body
    t = [f"Hi {first},", "", intro, "", f"{changes_title}:"] + [f"- {c}" for c in changes] + ["", video_intro]
    for _, v, url in vids:
        t += [f"- {v['title']} ({v['length']}): {url}", f"  {v['covers']}"]
    t += ["", f"What Jimmy does, every feature in plain words: {about_url}", "", "What happens next:"]
    t += [f"{i}. {s}" for i, s in enumerate(nxt, 1)]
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
    h += [video_card(v, url, i == 0) for i, (_, v, url) in enumerate(vids)]
    h.append(f"<p style='margin:0 0 20px;font-size:14px'><a href='{escape(about_url)}' style='color:#c62828'>"
             "What Jimmy does</a>: every feature in plain words.</p>")
    h.append("<h3 style='margin:0 0 8px;font-size:16px'>What happens next</h3><ol style='padding-left:20px;margin:0 0 16px'>"
             + "".join(f"<li style='margin:0 0 8px'>{escape(s)}</li>" for s in nxt) + "</ol>")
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
def send_to(j: "Jimmy", p: "Person", by: str) -> tuple[bool, str]:
    """One heads-up to one person. (ok, why not)."""
    from .askjimmy import live_outbox
    from .channels import why_blocked
    to = (p.email or "").strip()
    subject, body, html = compose(j, p)
    ob = live_outbox(j, direct=False)  # test mode and the pilot list apply; sends in read-only mode
    try:
        ok = ob.send(person=p.name, channel="email", to=to, body=body, subject=subject, html=html,
                     kind="headsup", count_toward_cap=False)
    except Exception as e:  # noqa: BLE001
        j.db.log("headsup_failed", person=p.name, actor=by, to=to, error=str(e)[:600])
        return False, str(e)[:200]
    if not ok:
        why = getattr(ob, "last_block", "") or "blocked"
        j.db.log("headsup_blocked", person=p.name, actor=by, to=to, reason=why)
        return False, why_blocked(ob, p.name)
    test = bool(j.cfg.test_mode)
    j.db.put(KEY + p.name.strip().lower(), json.dumps({"sent_at": j.now().isoformat(), "by": by, "to": to,
                                                       "videos": videos_for(j, p), "test_mode": test}))
    j.db.log("headsup_sent", person=p.name, actor=by, to=to, kind=p.kind, videos=videos_for(j, p),
             test_mode=test, read_only=bool(j.cfg.read_only))
    return True, ""


def send_all(j: "Jimmy", snap: "Snapshot", who: str, by: str, skip_welcomed: bool = True) -> str:
    if who not in ("vendors", "staff", "both"):
        return "Pick who gets it: vendors, staff, or both."
    pl = plan(j, snap, who, skip_welcomed)
    ok, failed = 0, []
    for p in pl["send"]:
        good, why = send_to(j, p, by)
        if good:
            ok += 1
        else:
            failed.append(f"{p.name} ({why.rstrip('.')})")
    j.db.log("headsup_run", person=by, actor=by, audience=who, sent=ok, failed=len(failed),
             no_email=[p.name for p in pl["no_email"]], skipped_done=len(pl["done"]),
             skipped_welcomed=len(pl["welcomed"]), test_mode=bool(j.cfg.test_mode))
    bits = [f"Jimmy emailed the heads-up to {ok} {'person' if ok == 1 else 'people'}"
            + (" (test mode: they went to the test email)" if j.cfg.test_mode and ok else "") + "."]
    if failed:
        bits.append(f"{len(failed)} didn't go out: " + "; ".join(failed[:8]) + ("; ..." if len(failed) > 8 else "")
                    + ". Press Send again later to reach them.")
    if pl["no_email"]:
        bits.append(f"{len(pl['no_email'])} have no email: " + ", ".join(p.name for p in pl["no_email"]) + ".")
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
        subject, body, html = compose(j, p)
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

    def counts(who: str, label: str) -> str:
        pl = plan(j, snap, who, True)
        allp = plan(j, snap, who, False)
        miss = ", ".join(escape(p.name) for p in pl["no_email"]) or "none"
        return (f"<tr><td><b>{label}</b></td><td>{len(pl['send'])}</td><td>{len(allp['send'])}</td>"
                f"<td>{len(pl['done'])}</td><td>{len(pl['no_email'])}<br><small class=muted>{miss}</small></td></tr>")
    table = ("<table class=rt style='width:100%;border-collapse:collapse'><tr><th align=left>Who</th>"
             "<th align=left>Would get it</th><th align=left>Incl. people already welcomed</th>"
             "<th align=left>Already got it</th><th align=left>No email</th></tr>"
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
        "<p>One email to everyone before launch: what Jimmy is, what it does for them, and a video for their role. "
        "Email only, since most people haven't signed text consent yet. Each person gets it once. This is not the "
        "welcome email: welcomes, with each person's own link and sign-up, still go out one by one.</p>"
        f"{mode}"
        f"<form method=post action='{base}/headsup' style='margin:8px 0'><input type=hidden name=action value=start>"
        f"<label>Start day in the email <input name=start value='{escape(day)}' style='width:220px'></label> "
        "<button class=off>Save</button></form>"
        f"{table}</div>"
        f"<div class=card><h3 style='margin-top:0'>Preview</h3><div style='display:flex;gap:16px;flex-wrap:wrap'>{pv}</div>"
        f"<form method=post action='{base}/headsup' style='margin-top:12px'><input type=hidden name=action value=me>"
        "<button class=off>Email me both versions</button> <small class=muted>Straight to you, to read on your phone "
        "first.</small></form></div>"
        f"<div class=card><h3 style='margin-top:0'>Send</h3><form method=post action='{base}/headsup'>"
        "<input type=hidden name=action value=send>"
        "<p><label><input type=radio name=who value=vendors> Vendors</label> &nbsp; "
        "<label><input type=radio name=who value=staff> Staff</label> &nbsp; "
        "<label><input type=radio name=who value=both checked> Both</label></p>"
        "<p><label><input type=checkbox name=skip_welcomed value=on checked> Skip people who already got their welcome "
        "email</label></p>"
        "<p><label><input type=checkbox name=confirm value=on required> I've read both versions. Send it now.</label></p>"
        "<p><button>Send heads-up</button></p></form>"
        + (f"<h4>Sent ({len(done)})</h4><ul>{sent_list}</ul>" if done else "<p class=muted>Not sent to anyone yet.</p>")
        + "</div>")
