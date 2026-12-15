"""Phones, emails and roles set on the dashboard (Marc, Dec 13: "I want to be able
to add it in the portal", starting with Ben's phone).

Owners add a person or change a person's mobile, email, role or active switch on
Settings > People. Edits live in Jimmy's database (key teamedit:<name>) and are laid
over the Jimmy Lists sheet every time Jimmy reads it, so a dashboard value always
wins over the Team tab and a dashboard-only person shows up even before the sheet
is filled. "Use the Team tab again" drops the override.

Because the overlay feeds snap.team, everything that looks people up by phone or
email sees it: Ask Jimmy by text and email (an Owner here works the same as
JIMMY_OWNER_PHONES), dashboard sign-in by email, to-do links and texts. Every change
is logged (team_contact_edit) with who made it, before and after.

Roles and permissions are managed here, not in Render (Marc, Dec 15: "better just to
have roles and permissions in the platform"). A role change is also logged as
role_change so the History log reads "Marc: Ben's role Manager -> Owner". The last
Owner who can sign in can't be demoted, turned off or lose their email, so Jimmy
always has someone who can manage roles. JIMMY_OWNER_EMAILS in Render is only a
break-glass fallback now (see dashboard._resolve).
"""
from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .util import norm_phone

if TYPE_CHECKING:
    from .models import Person, Snapshot

PREFIX = "teamedit:"
FIELDS = ("mobile", "email", "role", "active")
# Same roles the Team tab accepts (sheets.ROLES), spelled for the picker
ROLES = ["Staff", "Manager", "Owner", "Buyer", "Driver", "Check-in Inspector", "Final Inspector", "Inspector"]
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def _key(name: str) -> str:
    return PREFIX + name.strip().lower()


def get(db: Any, name: str) -> dict[str, Any]:
    try:
        return json.loads(db.get(_key(name)) or "{}")
    except ValueError:
        return {}


def all_edits(db: Any) -> list[dict[str, Any]]:
    out = []
    for raw in db.get_prefix(PREFIX).values():
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if e:
            out.append(e)
    return out


def us_mobile(raw: str) -> str:
    """+1XXXXXXXXXX for a real-looking US number, '' otherwise (area code and exchange
    can't start with 0 or 1)."""
    ph = norm_phone(raw)
    if not ph:
        return ""
    area, exch = ph[2:5], ph[5:8]
    if area[0] in "01" or exch[0] in "01":
        return ""
    return ph


def apply(db: Any, snap: "Snapshot") -> "Snapshot":
    """Lay dashboard edits over the team list (sheet or fake data)."""
    saved = db.get_prefix(PREFIX)
    if not saved:
        return snap
    edits: dict[str, dict[str, Any]] = {}
    for k, raw in saved.items():
        try:
            edits[k[len(PREFIX):]] = json.loads(raw)
        except ValueError:
            continue
    team: list["Person"] = []
    seen = set()
    for p in snap.team:
        e = edits.get(p.name.strip().lower())
        seen.add(p.name.strip().lower())
        team.append(_over(p, e) if e else p)
    from .models import Person
    for key, e in sorted(edits.items()):
        if key in seen or not e.get("added"):
            continue
        p = Person(id=f"dash:team:{key}", name=e.get("name") or key.title(), kind="team")
        team.append(_over(p, e))
    snap.team = team
    return snap


def _over(p: "Person", e: dict[str, Any]) -> "Person":
    ch: dict[str, Any] = {}
    if "mobile" in e:
        ch["mobile"] = e["mobile"]
    if "email" in e:
        ch["email"] = e["email"]
    if "role" in e:
        ch["role"] = e["role"]
    if "active" in e:
        ch["contact_status"] = "Active" if e["active"] else "Inactive"
    return replace(p, **ch)


def can_sign_in_as_owner(p: "Person") -> bool:
    return ((p.role or "").strip().lower() == "owner" and p.contact_status != "Inactive"
            and bool((p.email or "").strip()))


def owners(snap: "Snapshot", but: str = "") -> list["Person"]:
    """Active Owners with an email (they can sign in and manage roles), except `but`."""
    b = but.strip().lower()
    return [p for p in snap.team if can_sign_in_as_owner(p) and p.name.strip().lower() != b]


LAST_OWNER = ("{who} is the last Owner who can sign in. Make someone else an Owner (with an email) first, "
              "so Jimmy always has an owner to manage roles.")


def adopt_env_owners(db: Any, snap: "Snapshot", emails: list[str]) -> list[str]:
    """One time, when roles move into Jimmy: anyone in JIMMY_OWNER_EMAILS whose People/Team tab
    row says something other than Owner is saved here as Owner, so nobody loses access on the
    day the Render list stops always winning. Changes snap.team in place. Returns the names."""
    if not emails or db.get("roles:env_adopted") == "1":
        return []
    done = []
    for i, p in enumerate(snap.team):
        if (p.email or "").strip().lower() in emails and p.contact_status != "Inactive" \
                and (p.role or "").strip().lower() != "owner":
            e = get(db, p.name)
            e.update({"name": p.name, "role": "Owner"})
            db.put(_key(p.name), json.dumps(e))
            db.log("role_change", person=p.name, actor="Jimmy", before=p.role or "Staff", after="Owner",
                   why="was in JIMMY_OWNER_EMAILS when roles moved into Jimmy")
            snap.team[i] = replace(p, role="Owner")
            done.append(p.name)
    db.put("roles:env_adopted", "1")
    return done


def source(db: Any, p: "Person", field: str) -> str:
    e = get(db, p.name)
    if e.get("added"):
        return "added on the dashboard"
    return "set on the dashboard" if field in e else "Team tab"


def save(db: Any, snap: "Snapshot", editor: "Person", name: str, mobile: str, email: str, role: str,
         active: bool = True, add: bool = False) -> tuple[bool, str]:
    """Owners only. Returns (ok, message)."""
    if (editor.role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    name = " ".join(name.split())[:60]
    if not name:
        return False, "Type the person's name."
    cur = snap.person(name)
    if add and cur is not None:
        return False, f"{cur.name} is already on the list: edit them below."
    if not add and (cur is None or cur.kind != "team"):
        return False, f"No team member named {name}."
    mob = us_mobile(mobile)
    if mobile.strip() and not mob:
        return False, (f"'{mobile.strip()}' isn't a US mobile number. Type 10 digits, like 215-784-7052.")
    if add and not mob:
        return False, "Add a mobile number so Jimmy can text them."
    em = email.strip().lower()
    if em and not EMAIL.match(em):
        return False, f"'{email.strip()}' isn't an email address."
    rl = next((r for r in ROLES if r.lower() == role.strip().lower()), "")
    if not rl:
        return False, "Pick a role."
    who = cur.name if cur is not None else name
    for other in snap.vendors + snap.team:
        if other.name.strip().lower() == who.lower():
            continue
        if mob and norm_phone(other.mobile) == mob:
            return False, f"{other.name} already has {pretty(mob)}. One phone can belong to one person."
        if em and (other.email or "").strip().lower() == em and other.contact_status != "Inactive":
            return False, f"{other.name} already has {em}."
    if cur is not None and can_sign_in_as_owner(cur) and not (rl == "Owner" and active and em) \
            and not owners(snap, but=cur.name):
        return False, LAST_OWNER.format(who=cur.name)
    before = ({"mobile": cur.mobile, "email": cur.email, "role": cur.role, "active": cur.contact_status != "Inactive"}
              if cur is not None else {})
    e = get(db, who)
    e.update({"name": who, "mobile": mob, "email": em, "role": rl, "active": bool(active)})
    if add:
        e["added"] = True
    after = {k: e[k] for k in FIELDS}
    if not add and {**before, "mobile": norm_phone(before["mobile"]), "email": (before["email"] or "").lower()} == after:
        return True, f"Nothing changed for {who}."
    db.put(_key(who), json.dumps(e))
    db.log("team_contact_edit", person=who, actor=editor.name, added=bool(add), before=before, after=after)
    if (before.get("role") or "").strip().lower() != rl.lower() or before.get("active", True) != bool(active):
        db.log("role_change", person=who, actor=editor.name, before=(before.get("role") or "new") if before else "new",
               after=rl, active=bool(active))
    first = who.split()[0]
    if add:
        return True, f"Added {who} ({rl}, {pretty(mob)}). Jimmy knows their phone now."
    return True, f"Saved {first}'s phone, email and role. Jimmy uses them from now on."


def reset(db: Any, snap: "Snapshot", editor: "Person", name: str) -> str:
    """Go back to the Team tab for this person (a dashboard-added person is removed)."""
    if (editor.role or "").strip().lower() != "owner":
        raise PermissionError("owners only")
    e = get(db, name)
    if not e:
        return "Nothing set on the dashboard for them."
    who = e.get("name") or name
    cur = snap.person(who)
    if cur is not None and can_sign_in_as_owner(cur) and not owners(snap, but=cur.name):
        return LAST_OWNER.format(who=cur.name)
    db.put(_key(name), "{}")
    db.log("team_contact_edit", person=who, actor=editor.name, reset=True, before={k: e.get(k) for k in FIELDS},
           after="Team tab")
    return (f"Removed {who} (they were only added on the dashboard)." if e.get("added")
            else f"{who.split()[0]} uses the Team tab again.")


def pretty(ph: str) -> str:
    d = re.sub(r"\D", "", ph or "")[-10:]
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else (ph or "")
