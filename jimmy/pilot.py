"""Test mode and the pilot list, set by an owner in Jimmy (Settings > Texting & consent > Test mode
and pilot list), so nobody needs Render to start a pilot (Marc, Dec 16).

  * Test mode: every text/email to staff and vendors goes to the test phone/email instead,
    labeled with who it was for. Saved here, it wins over JIMMY_TEST_MODE.
  * Test email / test phone: saved here, they win over JIMMY_TEST_EMAIL / JIMMY_TEST_PHONE.
  * Pilot list: people picked on this card. With test mode off, only they (and anyone on
    JIMMY_ALLOW_LIST in Render) get messages. Their email and mobile are read from People each
    time the cars and lists load, so a changed number follows the person.
Everything is saved in Jimmy's own database, so it works in read-only mode."""
from __future__ import annotations

import json
from html import escape
from typing import TYPE_CHECKING, Any

from .util import norm_phone

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Snapshot

K_TEST = "setting:test_mode"
K_EMAIL = "setting:test_email"
K_PHONE = "setting:test_phone"
K_NAMES = "setting:pilot_names"
K_ADDRS = "setting:pilot_addrs"


def _list(db: Any, key: str) -> list[str]:
    try:
        v = json.loads(db.get(key) or "[]")
        return [str(x) for x in v] if isinstance(v, list) else []
    except ValueError:
        return []


def names(db: Any) -> list[str]:
    return _list(db, K_NAMES)


def load(cfg: Any, db: Any) -> None:
    """Apply the saved choices to cfg. The Render values (or anything else that set cfg directly
    since the last load) stay the starting point for whatever isn't saved here."""
    base = getattr(cfg, "_render_pilot", None)
    applied = getattr(cfg, "_pilot_applied", None)
    now = {"test_mode": cfg.test_mode, "test_email": cfg.test_email, "test_phone": cfg.test_phone,
           "allow_list": list(cfg.allow_list)}
    if base is None:
        base = dict(now)
    elif applied:
        for f in now:  # changed by someone else since we applied ours: that's the new starting point
            if now[f] != applied[f]:
                base[f] = now[f]
    cfg._render_pilot = base
    v = db.get(K_TEST)
    cfg.test_mode = v == "1" if v in ("0", "1") else base["test_mode"]
    cfg.test_email = (db.get(K_EMAIL) or "").strip() or base["test_email"]
    cfg.test_phone = (db.get(K_PHONE) or "").strip() or base["test_phone"]
    if not isinstance(cfg.allow_list, list):
        cfg.allow_list = list(cfg.allow_list)
    cfg.allow_list[:] = base["allow_list"] + [a for a in _list(db, K_ADDRS) if a not in base["allow_list"]]
    cfg._pilot_applied = {"test_mode": cfg.test_mode, "test_email": cfg.test_email, "test_phone": cfg.test_phone,
                          "allow_list": list(cfg.allow_list)}


def _addrs(snap: "Snapshot", who: list[str]) -> list[str]:
    out: list[str] = []
    for n in who:
        p = snap.person(n)
        if p is None:
            continue
        for a in ((p.email or "").strip().lower(), norm_phone(p.mobile or "") or ""):
            if a and a not in out:
                out.append(a)
    return out


def refresh(cfg: Any, db: Any, snap: "Snapshot") -> None:
    """The pilot people's current email and mobile (People edits included) into the allow-list."""
    who = names(db)
    if not who:
        return
    addrs = _addrs(snap, who)
    if addrs != _list(db, K_ADDRS):
        db.put(K_ADDRS, json.dumps(addrs))
    load(cfg, db)


def save(j: "Jimmy", snap: "Snapshot", by: str, form: Any, picked: list[str]) -> str:
    db = j.db
    before = {"test_mode": j.cfg.test_mode, "test_email": j.cfg.test_email, "test_phone": j.cfg.test_phone,
              "pilot": names(db)}
    on = form.get("test_mode") == "on"
    email = (form.get("test_email") or "").strip()
    phone_raw = (form.get("test_phone") or "").strip()
    phone = norm_phone(phone_raw) or ""
    if phone_raw and not phone:
        return f"“{phone_raw}” isn't a phone number. Nothing was saved."
    if email and "@" not in email:
        return f"“{email}” isn't an email address. Nothing was saved."
    who = [n for n in dict.fromkeys(picked) if snap.person(n) is not None]
    db.put(K_TEST, "1" if on else "0")
    db.put(K_EMAIL, email)
    db.put(K_PHONE, phone)
    db.put(K_NAMES, json.dumps(who))
    db.put(K_ADDRS, json.dumps(_addrs(snap, who)))
    load(j.cfg, db)
    after = {"test_mode": j.cfg.test_mode, "test_email": j.cfg.test_email, "test_phone": j.cfg.test_phone,
             "pilot": who}
    db.log("pilot_settings", person=by, actor=by, before=before, after=after)
    if on:
        where = " and ".join(x for x in (j.cfg.test_email, j.cfg.test_phone) if x) or "nowhere (add a test email or phone)"
        return f"Saved. Test mode is on: staff and vendor messages go to {where}."
    if who:
        return ("Saved. Test mode is off: only " + ", ".join(who)
                + (" get" if len(who) > 1 else " gets") + " messages" + (" (plus the Render pilot list)" if j.cfg._render_pilot["allow_list"] else "") + ".")
    if j.cfg.allow_list:
        return "Saved. Test mode is off: only the Render pilot list gets messages."
    return "Saved. Test mode is off and there's no pilot list: everyone on People can get messages."


def card(j: "Jimmy", snap: "Snapshot") -> str:
    cfg = j.cfg
    who = set(names(j.db))
    people = sorted([p for p in snap.team + snap.vendors if (p.contact_status or "Active") == "Active"],
                    key=lambda p: (p.kind != "team", p.name.lower()))
    boxes = "".join(
        f"<label style='display:block;padding:4px 0'><input type=checkbox name=pilot value='{escape(p.name)}'"
        f"{' checked' if p.name in who else ''}> {escape(p.name)} <small class=muted>· "
        f"{'vendor' if p.kind == 'vendor' else escape(p.role or 'staff')}"
        f"{' · ' + escape(p.email) if p.email else ''}{' · ' + escape(p.mobile) if p.mobile else ''}"
        f"{'' if (p.email or p.mobile) else ' · no email or mobile yet'}</small></label>" for p in people)
    render = cfg._render_pilot["allow_list"] if hasattr(cfg, "_render_pilot") else []
    if cfg.test_mode:
        state = ("<span class=tag>Test mode on</span>", "Staff and vendor texts and emails go to the test phone and "
                 "email below, labeled with who they were for. Nobody else gets anything.")
    elif cfg.allow_list:
        state = ("<span class='tag late'>Pilot</span>", "Only the people checked below"
                 + (" (and the Render pilot list)" if render else "") + " get texts and emails.")
    else:
        state = ("<span class='tag late'>Everyone</span>", "Test mode is off and there's no pilot list: "
                 "everyone on People can get texts and emails.")
    warn = ("<p style='color:#c62828'><b>No test email is set</b>, so welcomes and consent links to staff and "
            "vendors go nowhere while test mode is on.</p>") if cfg.test_mode and not (cfg.test_email or cfg.alert_email) else ""
    ro = ("<p class=muted>Jimmy is read-only, so only welcomes and text consent links go out for now. "
          "Everything else waits for Go live.</p>") if cfg.read_only else ""
    return (f"<div class=card id=pilot><h3 style='margin-top:0'>Test mode and pilot list: {state[0]}</h3>"
            f"<p>{state[1]}</p>{warn}{ro}"
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=pilot_save>"
            f"<label style='display:block;margin:6px 0'><input type=checkbox name=test_mode value=on"
            f"{' checked' if cfg.test_mode else ''}> <b>Test mode</b>: send everything to the test phone and email</label>"
            f"<label>Test email <input type=email name=test_email value='{escape(cfg.test_email or '')}' "
            "placeholder='you@glensideauto.com'></label> "
            f"<label>Test phone <input name=test_phone value='{escape(cfg.test_phone or '')}' placeholder='215-555-0100'></label>"
            "<h4 style='margin:14px 0 4px'>Pilot list</h4><p class=muted style='margin-top:0'>With test mode off, only the "
            "people checked here get texts and emails. Leave all unchecked to message everyone (after Go live)."
            + (f" The Render list JIMMY_ALLOW_LIST also counts: {escape(', '.join(render))}." if render else "")
            + f"</p><div style='max-height:340px;overflow:auto;border:1px solid #eceef1;border-radius:8px;padding:6px 10px'>"
            f"{boxes or '<i>No one on People yet.</i>'}</div>"
            "<p><button>Save</button></p></form></div>")
