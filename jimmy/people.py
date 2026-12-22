"""People and their roles (Marc, Dec 11): "Everyone's role is to get cars to the
sale ... as fast and efficiently and as cheaply as possible, but some people
have very specific roles what they need to look out for, and we should have
that role listed on their profile so that the system knows and factors that
into their prioritization of vehicles."

Each team member has a role profile: a job title, the things they watch for
(picked from a fixed list, so Jimmy can act on them) and free notes. Items on
their list that match one of their watch-fors rank higher on THEIR list
(x FOCUS_BOOST) and the why line says so. The dollars shown stay the same.

Profiles live in Jimmy's database (not Kintone, not the sheet), start from a
default for the person's role or department, and are edited on the People page
from the recon board by managers and owners. Every edit is logged with who
made it, before and after.
"""
from __future__ import annotations

import json
from html import escape
from typing import TYPE_CHECKING, Any, Callable

from .util import AVATAR, FOOTER, SPEECH_JS, fmt_time

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Person, Snapshot
    from .priority import Score
    from .todo import Task

GOAL = "Everyone's job: get every car to the sale as fast, as efficiently and as cheaply as we can."
FOCUS_BOOST = 1.5

# key -> (label, does this list item match?)
FOCUS: dict[str, tuple[str, Callable[["Jimmy", "Task", "Score"], bool]]] = {
    "sale_risk": ("Cars about to miss their sale", lambda j, t, s: s.miss >= 0.6),
    "approvals": ("Estimates waiting on approval", lambda j, t, s: t.group == "Approve"),
    "parts": ("Parts: orders, back-orders and late parts", lambda j, t, s: t.group == "Parts"),
    "late_vendors": ("Late vendors", lambda j, t, s: t.title.startswith("Late") or (t.group == "Jobs" and t.urgent)),
    "new_cars": ("New cars: getting them scheduled", lambda j, t, s: t.group == "Pick a vendor"
                 or t.title.startswith("Needs scheduling")),
    "moves": ("Driver moves and the auction run", lambda j, t, s: t.group == "Moves"),
    "detail": ("Detail before the sale", lambda j, t, s: t.group.lower() == "detail"),
    "no_date": ("Cars with no Target Run Date", lambda j, t, s: s.no_date),
    "big_jobs": ("Big repair bills (cost control)", lambda j, t, s: s.size >= j.cfg.second_quote_over),
    "off_track": ("Off-track cars", lambda j, t, s: t.group == "Off track"),
    "inspections": ("Cars waiting for inspection", lambda j, t, s: t.group in ("Check-in inspection", "Final inspection")),
}
# Inspection duties (Marc, Dec 11), ticked on the People page or set on the Team tab
INSPECTS = {"checkin": "Check-in Inspector (newly stocked cars)", "final": "Final Inspector (before the Manheim run)",
            # Marc, Dec 15: "Arbitration also needs a permission or role so that we can assign it to somebody"
            "arbitration": "Purchase ARB (submits and follows up arbitrations on cars we bought)",
            # Marc, Dec 17: the office tracks down credit card receipts and small costs (costs.py)
            "costs": "Costs (enters receipts and small recon costs)"}


def default(j: "Jimmy", p: "Person") -> dict[str, Any]:
    role = (p.role or "Staff").strip()
    from . import roles
    dept = next((d for d, m in j.cfg.departments.items() if m == p.name), "") or (
        "Parts" if roles.tagged(p, "Parts") else "Detail" if roles.tagged(p, "Internal Detail") else "")
    if dept.lower() == "parts":
        return {"title": f"Parts{' and ' + role.lower() if role.lower() in ('manager', 'owner') else ''}",
                "focus": ["parts", "sale_risk"], "notes": "Order parts the day a car needs them; chase back-orders."}
    if dept.lower() == "detail":
        return {"title": "Detail", "focus": ["detail", "sale_risk"],
                "notes": "Detail cars in sale order so every finished car is ready by Thursday 6 PM."}
    if "inspector" in role.lower():
        what = "Check-in" if "check" in role.lower() else "Final" if "final" in role.lower() else "Check-in and final"
        return {"title": f"{what} inspector", "focus": ["inspections", "sale_risk"],
                "notes": "Inspect new cars the day they're stocked; final check and walkaround video before the sale."}
    if role.lower() == "driver" or roles.tagged(p, "Driver") or p.name == j.cfg.dispatcher:
        return {"title": "Driver", "focus": ["moves", "sale_risk"],
                "notes": "Move cars the day a vendor finishes; every ready car to the auction by Thursday."}
    if role.lower() == "owner":
        return {"title": "Owner", "focus": ["big_jobs", "no_date", "off_track"],
                "notes": "Watch spend per car and cars that keep missing sales."}
    if role.lower() == "manager":
        return {"title": "Recon manager", "focus": ["approvals", "late_vendors", "new_cars", "sale_risk"],
                "notes": "Keep vendors moving and approvals same-day."}
    if role.lower() == "billing":  # Billing (Dec 17): costs and notes
        return {"title": "Billing", "focus": ["big_jobs"], "notes": "Keep every car's costs complete and current."}
    if role.lower() == "buyer":  # buyers approve estimates on the cars they bought (Marc, Dec 14)
        return {"title": "Buyer", "focus": ["approvals", "big_jobs", "sale_risk"],
                "notes": "Approve estimates on your cars the same day; before photos are always in first."}
    return {"title": role, "focus": ["sale_risk"], "notes": ""}


def profile(j: "Jimmy", p: "Person") -> dict[str, Any]:
    from .speed import active, memo
    key = f"profile:{p.name.lower()}"
    raw = memo("profiles", lambda: j.db.get_prefix("profile:")).get(key) if active() else j.db.get(key)
    if raw:
        try:
            got = json.loads(raw)
            got["focus"] = [k for k in got.get("focus", []) if k in FOCUS]
            return {**default(j, p), **got, "custom": True}
        except ValueError:
            pass
    return {**default(j, p), "custom": False}


def save(j: "Jimmy", p: "Person", editor: "Person", title: str, focus: list[str], notes: str,
         inspects: list[str] | None = None) -> str:
    before = profile(j, p)
    after = {"title": title.strip()[:60] or before["title"], "focus": [k for k in focus if k in FOCUS],
             "notes": notes.strip()[:500],
             "inspects": [k for k in (inspects if inspects is not None else before.get("inspects") or []) if k in INSPECTS]}
    j.db.put(f"profile:{p.name.lower()}", json.dumps(after))
    j.db.log("profile_edit", person=p.name, actor=editor.name,
             before={k: before.get(k) for k in ("title", "focus", "notes", "inspects")}, after=after)
    return f"Saved {p.name}'s role. Their list re-ranks the next time it opens."


def boost(j: "Jimmy", p: "Person | None", t: "Task", s: "Score") -> tuple[float, str]:
    """How much this person's focus lifts this item, and the label that matched."""
    if p is None or p.kind != "team":
        return 1.0, ""
    for k in profile(j, p)["focus"]:
        label, match = FOCUS[k]
        try:
            if match(j, t, s):
                return FOCUS_BOOST, label
        except Exception:  # a bad match never breaks a page
            continue
    return 1.0, ""


def focus_text(j: "Jimmy", p: "Person") -> str:
    pr = profile(j, p)
    return ", ".join(FOCUS[k][0].lower() for k in pr["focus"])


CSS = ("body{font-family:-apple-system,system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1d1d1f}"
       "header{background:#14365d;color:#fff;padding:14px 16px}h1{margin:0;font-size:20px}"
       "main{padding:12px;max-width:900px;margin:auto}.goal{background:#e8f5e9;color:#1b5e20;font-weight:600;"
       "border-radius:10px;padding:12px;margin:8px 0}.p{background:#fff;border-radius:10px;padding:12px;margin:10px 0;"
       "box-shadow:0 1px 2px rgba(0,0,0,.08)}.n{font-weight:700;font-size:17px}.ti{color:#14365d;font-weight:600}"
       ".chips span{display:inline-block;background:#eef1f5;border-radius:12px;padding:3px 9px;margin:3px 4px 0 0;"
       "font-size:13px}.chips span.askp{background:#e3f2fd;color:#0d47a1;font-weight:600}"
       ".pp{margin-top:8px;font-size:14px}.pp button{font-size:13px;padding:4px 10px;margin-left:4px}.pp button.off{background:#fff;color:#14365d}"
       ".chips span.insp{background:#fff4e5;color:#a15c00;font-weight:600}"
       ".chips span.rtag{background:#fdecea;color:#8a1c12;font-weight:600}.fchips a{display:inline-block;border:1px solid #ccd;"
       "border-radius:14px;padding:3px 10px;margin:3px 4px 0 0;font-size:13px;color:#1d1d1f;text-decoration:none;background:#fff}"
       ".fchips a.on{background:#c62828;border-color:#c62828;color:#fff}.fchips b{font-size:12px;color:#777;margin-right:4px}"
       "table.rm{border-collapse:collapse;font-size:13px;margin:4px 0}table.rm td,table.rm th{padding:3px 6px;"
       "border-bottom:1px solid #eee;text-align:center}table.rm td:first-child,table.rm th:first-child{text-align:left}.notes{font-size:14px;color:#444;margin-top:6px}.sm{font-size:12px;color:#777}"
       "label.cb{display:inline-block;width:48%;font-size:14px;margin:3px 0}input[type=text],textarea{width:100%;font-family:inherit;"
       "font-size:15px;padding:7px;box-sizing:border-box;margin:4px 0}button{font-size:15px;padding:8px 14px;"
       "border-radius:8px;border:1px solid #14365d;background:#14365d;color:#fff}.flash{background:#e8f5e9;"
       "padding:10px;border-radius:8px}.flash.bad{background:#fdecea;color:#8a1c12}.ct{font-size:14px;margin-top:6px}"
       ".ct .src{font-size:12px;color:#777}.cg{display:flex;flex-wrap:wrap;gap:8px}.cg label{flex:1 1 180px;font-size:13px;"
       "color:#555}.cg input,.cg select{width:100%;font-size:15px;padding:7px;box-sizing:border-box;margin:3px 0;"
       "font-family:inherit}.p.off{opacity:.75}.addp summary{margin-top:0}"
       "details summary{color:#14365d;font-weight:600;cursor:pointer;margin-top:6px}")


# What each role can do (Marc, Dec 15: roles and permissions live in Jimmy; Dec 17: several role
# tags per person, each with locations, jimmy/roles.py). Shown on People and in welcome emails.
def _role_can() -> list[tuple[str, str]]:
    from . import roles
    return [(r, t) for r, _, t in roles.ROLES] + [("Vendor", roles.VENDOR_CAN)]


ROLE_CAN = _role_can()


def roles_card(j: "Jimmy", snap: "Snapshot", editor: "Person | None", owner: bool, base: str = "") -> str:
    """Who the owners are, what each role can do, and the extra permissions on top of a role."""
    from . import teamedits
    from .dashboard import break_glass
    own = teamedits.owners(snap)
    names = ", ".join(p.name for p in own) or "nobody yet"
    adm = ", ".join(p.name for p in teamedits.admins(j.db, snap)) or "nobody yet: any Owner can make the first Admin"
    env_only = [e for e in j.cfg.owner_emails if not any((p.email or "").strip().lower() == e for p in snap.team)]
    warn = ""
    if break_glass(j, snap):
        warn = ("<p class='flash bad'>Nobody on this page is an Owner with an email, so owners are getting in "
                "through the Render list (JIMMY_OWNER_EMAILS) as a break-glass. Give at least one person the Owner "
                "role and an email below.</p>")
    elif env_only:
        warn = ("<p class=sm>Signing in as Owner only through the Render list, not managed here yet: "
                + ", ".join(escape(e) for e in env_only) + ". Add them below (+ Add a person) to manage their role in Jimmy.</p>")
    rows = role_table()
    how = ("Tick roles with <b>Edit ...'s phone, email and roles</b> on each person. A person can have as many "
           "roles as they need, each for All locations or for one or more of our locations: work for a car goes to "
           "the person with that role at the car's processing location, then to whoever has it for All. Every change "
           "goes in the History log with your name. Only an Admin changes Owners and Admins, and the last Admin "
           "can't be demoted, turned off or deleted."
           if owner and editor else "Only owners change roles and permissions.")
    return (f"<details class='p' id=roles open><summary>Roles and permissions</summary>"
            f"<p class=sm><b>Admin:</b> {escape(adm)}<br><b>Owners who can sign in:</b> {escape(names)}</p>{warn}"
            f"<p class=sm>{how}</p><div style='overflow-x:auto'><table class=sm style='border-collapse:collapse'>"
            f"{rows}</table></div>"
            f"<p class=sm><b>On top of roles:</b> Prompt Permission (Ask Jimmy, owners turn it on per person) and "
            f"estimate approval limits per buyer (Settings &gt; Estimate approvals). Anyone Kintone lists as a car's "
            f"Buyer still approves estimates on that car.</p>"
            + (locations_box(j, snap, base) if owner and editor else "") + "</details>")


def locations_box(j: "Jimmy", snap: "Snapshot", base: str) -> str:
    """Our locations, other spellings, in-house step types and the one-time processing-location fill."""
    from . import procloc, roles
    locs = roles.locations(j)
    al = roles.aliases(j)
    al_text = "\n".join(f"{k} = {', '.join(v)}" for k, v in al.items())
    dts = roles.dept_types(j)
    done, left = procloc.backfill(j, snap, None, go=False)
    dt_rows = "".join(f"<label>{escape(r)}: always does<input type=text name='dt_{r.replace(' ', '_')}' value='{escape(t)}' "
                      f"placeholder='nothing automatic'></label>" for r, t in dts.items())
    fill = (f"<form method=post action='{escape(base)}/people' onsubmit=\"return confirm('Set the processing location on '+this.dataset.n+' cars "
            f"from where Kintone says they are now?')\" data-n='{len(done)}'><input type=hidden name=action value=procloc_fill>"
            f"<p class=sm><b>Cars in stock with no processing location:</b> {len(done) + len(left)}. {len(done)} are at one "
            f"of our locations now and can be set from that; {len(left)} are somewhere else (vendor, in transit, unknown) "
            f"and get theirs at check-in or from a manager on the car page.</p>"
            f"<button{' disabled' if not done else ''}>Set from where cars are now ({len(done)})</button></form>")
    return (f"<h3 style='margin:14px 0 4px'>Our locations</h3><form method=post action='{escape(base)}/people'>"
            f"<input type=hidden name=action value=roles_locations><div class=cg><label>Locations (one per line)"
            f"<textarea name=locs rows=3>{escape(chr(10).join(locs))}</textarea></label><label>Other spellings Kintone "
            f"uses (Location = spelling, spelling)<textarea name=aliases rows=3 placeholder='Wyandotte Road = Wyandotte Rd'>"
            f"{escape(al_text)}</textarea></label></div><button>Save locations</button></form>"
            f"<h3 style='margin:14px 0 4px'>In-house work</h3><form method=post action='{escape(base)}/people'>"
            f"<input type=hidden name=action value=roles_dept_types><div class=cg>{dt_rows}</div>"
            f"<p class=sm>Any step can go to one of our in-house people: on the car page pick them under <b>In-house (our "
            f"people)</b> in the vendor box, or at check-in in a Fail's vendor box. It goes on their daily list; no new "
            f"Kintone step types are needed. Optional: a Kintone step type here is always theirs (with no vendor) at the "
            f"car's location, like Parts and Detail. Leave blank for pick-per-step.</p><button>Save</button></form>"
            f"<h3 style='margin:14px 0 4px'>Processing location for cars already in stock</h3>{fill}")


def render(j: "Jimmy", snap: "Snapshot", editor: "Person | None", base: str, flash: str = "",
           owner: bool = False, bad: bool = False, role_f: str = "", loc_f: str = "") -> str:
    """The People page. editor = a manager or owner (can edit) or None (view only, the board link).
    owner=True (dashboard Owners): add people and edit their phone, email and role (jimmy/teamedits.py)."""
    from . import askjimmy, consent, teamedits, todo, welcome
    out = [f"<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Jimmy: people and roles</title><style>{CSS}</style></head><body><header>{AVATAR}"
           f"<h1>People and roles</h1><div>Glenside Auto Sales · <a style='color:#fff' href='{escape(base)}"
           f"{'/board' if editor else ''}'>back to the recon board</a></div></header><main>"]
    if flash:
        out.append(f"<p class='flash{' bad' if bad else ''}'>{escape(flash)}</p>")
    if owner and editor:  # roles and permissions: owners only (Marc, Dec 15)
        out.append(roles_card(j, snap, editor, owner, base))
    if owner and editor:
        out.append("<details class='p addp'>"
                   f"<summary>+ Add a person</summary><form method=post action='{escape(base)}/people'>"
                   "<input type=hidden name=action value=add_person><input type=hidden name=active value=1>"
                   "<div class=cg><label>Name<input type=text name=who required placeholder='First and last name'></label>"
                   + _contact_fields(j, "", "", {}, top=teamedits.can_admin(j.db, snap, editor))
                   + "</div><button>Add</button> <span class=sm>Jimmy texts them from "
                   "(717) 899-9707 once Go live is on. An Owner's phone works for Ask Jimmy by text right away.</span>"
                   "</form></details>")
    out.append(filters(j, snap, role_f, loc_f))
    out.append(f"<div class=goal>{escape(GOAL)}</div><p class=sm>On top of that, each person watches for the things "
               f"checked below. Jimmy moves those items up on that person's list and says so (\"Your focus: ...\"). "
               + ("Edit anyone's role below; every change is logged with your name." if editor else
                  "Managers and owners edit these from the board link on their own list.") + "</p>")
    from . import roles
    for p in snap.team:
        if (role_f or loc_f) and not roles.matches(j, p, role_f, loc_f):
            continue
        off = p.contact_status == "Inactive"
        if off and not (owner and editor and teamedits.get(j.db, p.name)):
            continue
        if off:  # turned off on the dashboard: only the switch to turn them back on
            out.append(f"<div class='p off'><div class=n>{escape(p.name)} <span class=sm>· turned off on the dashboard"
                       f"</span></div>{_contact_form(j, base, p, snap, editor)}</div>")
            continue
        pr = profile(j, p)
        n, nu = len(todo.tasks_for(j, snap, p)), 0
        duties = [roles.role_label(r) + ("" if v == [roles.ALL] else " · " + " + ".join(v))
                  for r, v in roles.tags(j, p).items() if not ("Admin" in roles.tags(j, p) and r == "Owner")]
        out.append(f"<div class=p><div class=n>{escape(p.name)} <span class=ti>· {escape(pr['title'])}</span></div>"
                   f"<div class=sm>{str(n) + ' on their list' if n else 'Nothing on their list'}"
                   f"{'' if pr['custom'] else ' · default for their role'}</div><div class=chips>"
                   + "".join(f"<span>{escape(FOCUS[k][0])}</span>" for k in pr["focus"])
                   + "".join(f"<span class=rtag>{escape(d)}</span>" for d in duties)
                   + ("" if duties else "<span class=insp>No role yet: an owner ticks at least one</span>")
                   + ("<span class=askp>Ask Jimmy</span>" if askjimmy.has_permission(j, p) else "") + "</div>"
                   + (f"<div class=notes>{escape(pr['notes'])}</div>" if pr["notes"] else "")
                   + (_contact_line(j, p) if editor else "")
                   + (consent.people_line(j, p) if editor and consent.can_send(editor.role) else "")
                   + (welcome.people_line(j, p, base) if owner and editor else ""))
        if editor:  # morning text time (Marc, Dec 21): 8 AM default, changeable per person
            out.append(morning_form(j, p, base))
        if editor and (editor.role or "").strip().lower() == "owner":  # only owners grant Prompt Permission
            on = askjimmy.has_permission(j, p)
            out.append(f"<form method=post action='{escape(base)}/people' class=pp><input type=hidden name=who "
                       f"value='{escape(p.name)}'><input type=hidden name=action value=prompt_perm>"
                       f"<input type=hidden name=on value='{0 if on else 1}'><b>Prompt Permission</b> "
                       f"<span class=sm>(Ask Jimmy on the dashboard, by text and email · {escape(askjimmy.source(j, p))})</span> "
                       f"<button class='{'on' if on else 'off'}'>{'On: turn off' if on else 'Off: turn on'}</button></form>")
        if owner and editor:
            out.append(f"<details><summary>Edit {escape(p.name.split()[0])}'s phone, email and roles</summary>"
                       f"{_contact_form(j, base, p, snap, editor)}</details>")
        if editor:
            out.append(f"<details><summary>Edit {escape(p.name.split()[0])}'s focus</summary>"
                       f"<form method=post action='{escape(base)}/people'><input type=hidden name=who "
                       f"value='{escape(p.name)}'><input type=text name=title value='{escape(pr['title'])}' "
                       f"placeholder='Job title'><div>"
                       + "".join(f"<label class=cb><input type=checkbox name=focus value='{k}'"
                                 f"{' checked' if k in pr['focus'] else ''}> {escape(lbl)}</label>"
                                 for k, (lbl, _) in FOCUS.items())
                       + "</div><div class=sm style='margin-top:6px'>Inspections, arbitration, parts and the other "
                         "duties are roles now: an owner ticks them in each person's roles grid.</div>"
                       + f"<textarea name=notes rows=2 placeholder='What else they look out for'>"
                         f"{escape(pr['notes'])}</textarea><button>Save</button></form></details>")
        out.append("</div>")
    gone = teamedits.deleted(j.db) if owner and editor else []
    if gone:
        out.append("<details class=p><summary>Deleted people (" + str(len(gone)) + ")</summary>" + "".join(
            f"<form method=post action='{escape(base)}/people' class=pp><input type=hidden name=action value=restore>"
            f"<input type=hidden name=who value='{escape(e.get('name', ''))}'>{escape(e.get('name', ''))} "
            f"<span class=sm>({escape(e.get('deleted_role') or e.get('role') or 'Staff')}, deleted by "
            f"{escape(e.get('deleted_by', ''))})</span> <button class=off>Restore</button></form>"
            for e in gone) + "</details>")
    hist = sorted(list(j.db.events("profile_edit")) + list(j.db.events("team_contact_edit")),
                  key=lambda e: str(e["ts"]))[-8:]
    if hist:
        out.append("<h3>Recent changes</h3><ul class=sm>" + "".join(
            f"<li>{escape(fmt_time(j.cfg, e['ts']))}: {escape(e['actor'])} "
            f"{'added' if (e.get('data') or {}).get('added') else 'changed'} {escape(e['person'] or '')}"
            f"{"'s phone, email or role" if e['kind'] == 'team_contact_edit' and not (e.get('data') or {}).get('added') else ''}</li>"
            for e in reversed(hist)) + "</ul>")
    out.append(f"</main>{FOOTER}{SPEECH_JS}</body></html>")
    return "".join(out)


def _contact_line(j: "Jimmy", p: "Person") -> str:
    from . import teamedits
    mob = teamedits.pretty(p.mobile) if p.mobile else "no mobile yet"
    src = teamedits.source(j.db, p, "mobile")
    return (f"<div class=ct>📱 {escape(mob)}{' · ✉ ' + escape(p.email) if p.email else ''} "
            f"<span class=src>({escape(src)})</span></div>")


def morning_form(j: "Jimmy", p: "Person", base: str) -> str:
    """One drop-down: when this person's morning text (the link to their list) goes out."""
    from . import teamtexts as TT
    cur, d = TT.morning_hour(j, p), TT.default_morning(j)
    opts = [f"<option value=''{'' if cur else ' selected'}>Default ({TT.fmt_hour(d)})</option>"] + [
        f"<option value='{h}'{' selected' if h == cur else ''}>{TT.fmt_hour(h)}</option>"
        for h in TT.MORNING_CHOICES if h != d]
    return (f"<form method=post action='{escape(base)}/people' class=pp><input type=hidden name=who "
            f"value='{escape(p.name)}'><input type=hidden name=action value=morning_time><b>Morning text</b> "
            f"<select name=hour aria-label='Morning text time for {escape(p.name)}'>{''.join(opts)}</select> "
            f"<button class=off>Save</button> <span class=sm>work days, the link to their list</span></form>")


def role_table() -> str:
    """Role | Can | Can't rows (Marc, Dec 17: Connor manages permissions, so each role says both)."""
    from . import roles
    rows = [(r, roles.CAN_DO[r], roles.CANT_DO[r], sc) for r, sc, _, _ in roles.ROLES4]
    rows.append(("Vendor", roles.VENDOR_CAN_DO, roles.VENDOR_CANT_DO, False))
    return ("<tr><th align=left>Role</th><th align=left>Can</th><th align=left>Can't</th></tr>" + "".join(
        f"<tr><td><b>{escape(roles.role_label(r))}</b>{'<br><span class=sm>per location</span>' if sc else ''}</td>"
        f"<td>{escape(c)}</td><td>{escape(n)}</td></tr>" for r, c, n, sc in rows))


def _contact_fields(j: "Jimmy", mobile: str, email: str, tags: dict, top: bool = True) -> str:
    """Phone, email and the roles grid: one row per role, a box for All locations and one per
    location (roles that aren't per location only have All). top: the editor may tick Owner or
    Admin (only Admins, or any Owner while there is no Admin)."""
    from . import roles
    locs = roles.locations(j)
    head = "".join(f"<th>{escape(x)}</th>" for x in ["All"] + locs)
    rows = []
    for r, scoped, what in roles.ROLES:
        if not top and r in ("Owner", "Admin"):
            continue
        have = tags.get(r) or []
        cells = []
        for x in [roles.ALL] + locs:
            if x != roles.ALL and not scoped:
                cells.append("<td></td>")
                continue
            cells.append(f"<td><input type=checkbox name=rt value='{escape(r + '|' + x)}' aria-label='{escape(roles.role_label(r))} {escape(x)}'"
                         f"{' checked' if x in have else ''}></td>")
        rows.append(f"<tr title='{escape(what)}'><td>{escape(roles.role_label(r))}</td>{''.join(cells)}</tr>")
    return (f"<label>Mobile<input type=tel name=mobile inputmode=tel value='{escape(mobile)}' "
            f"placeholder='215-784-7052'></label><label>Email<input type=email name=email value='{escape(email)}' "
            f"placeholder='name@glensideauto.com'></label><input type=hidden name=rt_form value=1>"
            f"<div style='flex-basis:100%;overflow-x:auto'><b style='font-size:13px'>Roles</b> <span class=sm>(tick as "
            f"many as they need; All = every location)</span><table class='rm'><tr><th>Role</th>{head}</tr>"
            f"{''.join(rows)}</table><details><summary class=sm>What each role can and can't do</summary>"
            f"<div style='overflow-x:auto'><table class=sm style='border-collapse:collapse'>{role_table()}</table></div>"
            f"</details></div>")


def tags_from_form(values: list[str]) -> dict[str, list[str]]:
    """['Parts|Manheim', 'Manager|All'] -> {'Parts': ['Manheim'], 'Manager': ['All']}."""
    out: dict[str, list[str]] = {}
    for v in values:
        r, _, loc = str(v).partition("|")
        if r and loc:
            out.setdefault(r, []).append(loc)
    return out


def _form_tags(j: "Jimmy", p: "Person") -> dict:
    """What the grid starts on: their saved tags, else what Jimmy works out today (Admin = Admin + Owner)."""
    from . import roles
    return roles.tags(j, p)


def filters(j: "Jimmy", snap: "Snapshot", role_f: str, loc_f: str) -> str:
    """Filter chips: by role and by location (Marc, Dec 17: "easier to manipulate and filter")."""
    from urllib.parse import urlencode

    from . import roles
    team = [p for p in snap.team if p.contact_status != "Inactive"]

    def link(r: str, lo: str, text: str, on: bool) -> str:
        q = urlencode({k: v for k, v in (("role", r), ("loc", lo)) if v})
        return f"<a class='{'on' if on else ''}' href='?{q}'>{escape(text)}</a>"
    counts = {r: sum(1 for p in team if roles.matches(j, p, r, loc_f)) for r in roles.NAMES}
    rl = [link("", loc_f, f"Everyone ({sum(1 for p in team if roles.matches(j, p, '', loc_f))})", not role_f)] + [
        link(r, loc_f, f"{roles.role_label(r)} ({n})", role_f == r) for r, n in counts.items() if n or role_f == r]
    none = [p.name for p in team if not roles.tags(j, p)]
    lo = [link(role_f, "", "All locations", not loc_f)] + [link(role_f, x, x, loc_f == x) for x in roles.locations(j)]
    warn = (f"<p class='flash bad'>No role yet: {escape(', '.join(none))}. Every person needs at least one role "
            f"(there's no Staff role any more).</p>") if none else ""
    return (f"<div class='p fchips' id=filter><div><b>Role</b>{''.join(rl)}</div><div style='margin-top:4px'><b>Location</b>"
            f"{''.join(lo)}</div></div>{warn}")


def _contact_form(j: "Jimmy", base: str, p: "Person", snap: "Snapshot", editor: "Person") -> str:
    from . import teamedits
    top = teamedits.can_admin(j.db, snap, editor)
    if (p.role or "").strip().lower() == "owner" and not top:
        return (f"<p class=sm>{escape(p.name)} is {escape(teamedits.role_label(j.db, p))}. Only an Admin can change, "
                f"turn off or delete an Owner or Admin.</p>")
    e = teamedits.get(j.db, p.name)
    first = escape(p.name.split()[0])
    delete = (f"<details style='margin-top:6px'><summary style='color:#b3261e'>Delete {first}</summary>"
              f"<form method=post action='{escape(base)}/people' onsubmit=\"return confirm('Delete '+this.dataset.n+' from Jimmy? They drop off every list and page '"
              f"+'and cannot sign in. You can restore them later.')\" data-n='{escape(p.name)}'>"
              f"<input type=hidden name=action value=delete_person><input type=hidden name=who value='{escape(p.name)}'>"
              f"<p class=sm>More than turning {first} off: they're removed from every list, page and text, can't sign "
              f"in, and the Render owner list can't let them back in. Restore them from Deleted people at the bottom.</p>"
              f"<label>Type <b>{escape(p.name)}</b> to confirm<input type=text name=confirm autocomplete=off required></label>"
              f"<button class=off>Delete {first}</button></form></details>")
    on = p.contact_status != "Inactive"
    reset = (f"<form method=post action='{escape(base)}/people' style='display:inline'><input type=hidden name=who "
             f"value='{escape(p.name)}'><input type=hidden name=action value=contact_reset><button class=off>"
             f"{'Remove' if e.get('added') else 'Use the Team tab again'}</button></form>") if e else ""
    return (f"<form method=post action='{escape(base)}/people' class=ctf><input type=hidden name=who value='{escape(p.name)}'>"
            f"<input type=hidden name=action value=contact><div class=cg>"
            + _contact_fields(j, teamedits.pretty(p.mobile) if p.mobile else "", p.email or "",
                              _form_tags(j, p), top=top)
            + f"</div><label class=cb><input type=checkbox name=active value=1{' checked' if on else ''}> Active "
              f"(off = Jimmy stops texting them and they drop off lists)</label><div><button>Save</button> "
            + "</div></form>" + (f"<div style='margin-top:4px'>{reset}</div>" if reset else "")
            + "<div class=sm>Saved in Jimmy and used instead of the Team tab. Every change is logged with your name.</div>"
            + delete)
