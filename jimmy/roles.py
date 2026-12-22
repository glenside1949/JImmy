"""Roles with locations (Marc, Dec 17: "People can have multiple permissions? I just want it
to be flexible and simple ... Joey is assigned Parts for Manheim, Danny is parts for
Wyandotte, Kevin is parts for Salem ... I want this to be easier to manipulate and filter").

One idea instead of two: every person has a set of role tags, and each tag says where it
applies (All locations, or one or more of our locations). A tag does both jobs:

* what the person can see and edit (permissions: Owner, Admin, Manager, Billing, ...), and
* what work comes to them (duties: Parts at Salem goes to Kevin, Check In / Final Check to Ben).

Work for a car goes to the person whose tag matches the car's processing location
(jimmy/procloc.py), then to whoever has the tag for All locations, then to the old
departments setting. There is no "Staff" role any more (Marc, Dec 17): everyone on People
has at least one real role.

Tags are saved on Settings > People (teamedits record "roles"). Anyone not saved there yet
gets tags worked out from what Jimmy used before (Team tab Role, inspection and arbitration
ticks, the departments setting), so nothing changes for them until an owner edits them.

Person.role keeps a single "main" role (Owner, Manager, Billing, Buyer, Inspector, Driver,
Parts, ...) worked out from the tags, so every older check that reads p.role keeps working.
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import Jimmy
    from .models import Car, Person, Snapshot

ALL = "All"

# (role, scoped by location?, can, can't). Order = order on People. Written so whoever manages
# roles (Marc, Dec 17: "make sure Connor can manage the permissions") can pick without asking.
ROLES4: list[tuple[str, bool, str, str]] = [
    ("Admin", False,
     "Everything an Owner can, plus make, change, turn off or delete Owners and other Admins.",
     "Nothing is off limits. Jimmy won't let the last Admin be removed."),
    ("Owner", False,
     "See and edit everything: Owner home, History log, all Settings, add and change people and their roles "
     "(everyone except Owners and Admins), give Prompt Permission (Ask Jimmy).",
     "Make, change or delete an Owner or Admin (only an Admin can)."),
    ("Manager", True,
     "Sign in to the dashboard; see and edit the whole recon system: board, cars, steps, vendors, estimate "
     "approvals (up to their limit), costs, notes, people's focus, covering for someone.",
     "Open Owner home, the History log or Owner settings; change anyone's roles, phone or email."),
    ("Billing", False,
     "Sign in to the dashboard; see every car, its full history, invoices and costs; add and void costs; do the "
     "cost review before each sale (Office > Cost review); write notes and answer team asks.",
     "Edit cars or steps, approve estimates, move cars, or change people or settings."),
    ("Check In / Final Check", True,
     "Do check-in inspections on newly stocked cars and final checks before the Manheim run, at their locations "
     "(each Fail becomes a recon step). Gets those on their daily list.",
     "Edit other cars, approve estimates, or sign in to the dashboard (unless they also have Manager or Billing)."),
    ("Parts", True,
     "Get Parts steps for cars at their locations on their daily list; mark parts ordered and arrived.",
     "Edit other cars or steps, approve estimates, or sign in to the dashboard."),
    ("Driver", True,
     "See their car moves and the Manheim run; tap Picked up and Delivered.",
     "Edit anything else: cars, steps, costs or people."),
    ("Internal Detail", True,
     "Get in-house Detail steps for cars at their locations on their daily list; mark them done.",
     "Edit other cars or steps, or sign in to the dashboard."),
    ("Internal Wash", True,
     "Get the steps a manager gives them in-house (any step type) for cars at their locations on their daily "
     "list; mark them done.",
     "Edit other cars or steps, or sign in to the dashboard."),
    ("Internal Mechanic", True,
     "Get the mechanical steps a manager gives them in-house for cars at their locations on their daily list; "
     "mark them done.",
     "Edit other cars or steps, or sign in to the dashboard."),
    ("Internal Wheel", True,
     "Get the wheel steps a manager gives them in-house for cars at their locations on their daily list; "
     "mark them done.",
     "Edit other cars or steps, or sign in to the dashboard."),
    ("Internal Misc", True,
     "Get any step a manager gives them in-house for cars at their locations on their daily list; mark them done.",
     "Edit other cars or steps, or sign in to the dashboard."),
    ("Arbitration", False,  # shown as "Purchase ARB" (LABEL); the saved key stays "Arbitration"
     "Get cars flagged for arbitration at check-in or brought in from Kintone; submit them, follow up and record "
     "the result on Office > Purchase ARB. Can sign in to the dashboard for that page only.",
     "See or edit other dashboard pages, cars' steps or costs (unless they also have Owner, Manager or Billing)."),
    ("Sale ARB", False,
     "Handle cars a buyer arbitrated after we sold them: see and edit Office > Sales ARB (claims, outcomes, costs) and get "
     "pending claims on their daily list. Can sign in to the dashboard for that page only.",
     "See or edit other dashboard pages, cars' steps or costs (unless they also have Owner, Manager or Billing)."),
    ("Titles", False,
     "Keep Office > Titles: see and edit the title status, notes, dates and sale money of every car in stock and sold; "
     "gets sold cars with no title and title follow ups on their daily list. Can sign in to the dashboard for that page only.",
     "See or edit other dashboard pages, cars' steps or costs (unless they also have Owner, Manager or Billing)."),
    ("Carfax & CRs", False,
     "Get a Carfax and a condition report for every car we buy: cars missing either one are on their daily list, new cars first, "
     "with one text when new cars come in. Works Office > Carfax & CRs: check what Jimmy read, match a file to its car, mark a "
     "report not available. Can sign in to the dashboard for that page only.",
     "See or edit other dashboard pages, cars' steps or costs (unless they also have Owner,
    ("Pending & Sold", False,
     "Follow up every week on each pending or sold car until it's paid and the title is in (Office > Pending & sold); gets the "
     "cars due as one item on their daily list. Can sign in to the dashboard for that page only.",
     "Change a car's status, or see or edit other dashboard pages (unless they also have Owner, Manager or Billing)."),
    ("CR Disputes", False,
     "Get cars the auction graded lower for the sale than the CR we bought them on (Office > CR drops); dispute "
     "them and record the result. Can type a car's sale CR.",
     "Edit other cars or steps, or sign in to the dashboard (unless they also have Manager or Billing)."),
    ("Mail Desk", False,
     "Check emails and team texts about our cars that aren't invoices (the auction, transporters, forwards) from their daily list or "
     "Office > Inbox: confirm which cars, have Jimmy alert the drivers or put it at the top of someone's list, send it "
     "to someone to approve or answer, and mark it resolved.",
     "Edit cars or steps, approve estimates, or sign in to the dashboard (unless they also have Manager or Billing)."),
    ("Buyer", False,
     "Approve estimates on the cars Kintone lists them as Buyer for, up to their limit. (More coming.)",
     "Approve estimates on other buyers' cars, or edit cars."),
]
# How a role is shown (Marc, Dec 21: "seperate Purchase ARb and Sale Arb with permissions for each").
# The saved tag keeps its old name so nobody's roles change.
LABEL = {"Arbitration": "Purchase ARB", "Mail Desk": "Inbox"}  # stored key -> name shown (Marc, Dec 21: Mail Desk is now Inbox)


def role_label(r: str) -> str:
    return LABEL.get(r, r)


ROLES: list[tuple[str, bool, str]] = [(r, sc, f"Can: {c} Can't: {n}") for r, sc, c, n in ROLES4]
CAN_DO = {r: c for r, _, c, _ in ROLES4}
CANT_DO = {r: n for r, _, _, n in ROLES4}
NAMES = [r for r, _, _ in ROLES]
SCOPED = {r for r, s, _ in ROLES if s}
CAN = {r: t for r, _, t in ROLES}
VENDOR_CAN = ("Vendors aren't on People: they're on the Vendors list. A vendor sees only their own cars and "
              "steps, and can't edit anything that isn't theirs.")
VENDOR_CAN_DO = "See only their own cars and steps; send estimates, photos and statuses; mark their work done."
VENDOR_CANT_DO = "See other vendors' cars or names, prices or costs, or edit anything that isn't theirs."

# Which Recon Steps Type each in-house role does (editable on People > Roles and permissions).
# Blank = no step type is automatically theirs: a manager gives them a step "In-house" on the car page
# or at check-in (Marc, Dec 17: those types "don't exist in Kintone, but they need to be in here to
# assign it to that person"). Parts and Detail steps are always in-house.
DEPT_ROLES = {"Parts": "Parts", "Internal Detail": "Detail", "Internal Wash": "", "Internal Mechanic": "",
              "Internal Wheel": "", "Internal Misc": ""}
INTERNAL = ["Internal Detail", "Internal Wash", "Internal Mechanic", "Internal Wheel", "Internal Misc"]
INHOUSE = "inhouse:"  # picker value prefix and DB key prefix for a step given to an in-house person
DEFAULT_LOCATIONS = ["Manheim", "Wyandotte Road", "Salem"]  # Marc, Dec 17

# Older role words (Team tab, the old picker) -> tags
LEGACY = {"owner": "Owner", "manager": "Manager", "buyer": "Buyer", "driver": "Driver",
          "inspector": "Check In / Final Check", "check-in inspector": "Check In / Final Check",
          "checkin inspector": "Check In / Final Check", "final inspector": "Check In / Final Check",
          "check in / final check": "Check In / Final Check", "billing": "Billing", "costs": "Billing",
          "office": "Billing", "bookkeeper": "Billing", "accounting": "Billing", "arbitration": "Arbitration",
          "purchase arb": "Arbitration", "purchase arbitration": "Arbitration",
          "title clerk": "Titles", "title": "Titles", "carfax": "Carfax & CRs",
          "parts": "Parts", "detail": "Internal Detail", "detailer": "Internal Detail", "admin": "Admin",
          **{r.lower(): r for r in NAMES}}

# Person.role (one word, for older checks) from the tags, strongest first
_MAIN = [("Admin", "Owner"), ("Owner", "Owner"), ("Manager", "Manager"), ("Billing", "Billing"), ("Buyer", "Buyer"),
         ("Check In / Final Check", "Inspector"), ("Driver", "Driver"), ("Parts", "Parts"),
         ("Internal Detail", "Detail"), ("Internal Wash", "Wash"), ("Internal Mechanic", "Mechanic"),
         ("Internal Wheel", "Wheel"), ("Internal Misc", "Misc"), ("Arbitration", "Arbitration"),
         ("Sale ARB", "Sale ARB"), ("Titles", "Titles"), ("Carfax & CRs", "Carfax & CRs")]
("Pending & Sold", "Pending & Sold")]

SIGN_IN = ("Owner", "Admin", "Manager", "Billing")  # may sign in to the dashboard
# may sign in to their arbitration page only (Marc, Dec 21: "Purchase ARB and Sale ARB with permissions for each");
# "Arbitration" is the Purchase ARB tag's stored name. Role -> the dashboard page it opens.
ARB_PAGES = {"Arbitration": "/arbitration", "Sale ARB": "/salearb",
             "Titles": "/titles",  # the title clerk (titles.py,
             "Pending & Sold": "/pendingsold",  # the weekly follow-up (carstatus.py, Marc Dec 22)
             "Titles": "/titles"}  # the title clerk (titles.py, Marc Dec 21)
             "Carfax & CRs": "/carreports"}  # whoever gets the reports on new cars (carreports.py, Marc Dec 22)


# ---- our locations ---------------------------------------------------------------------------
def locations(j: "Jimmy") -> list[str]:
    """Glenside's own locations (Settings > People > Roles and permissions)."""
    raw = j.db.get("roles:locations")
    if raw:
        try:
            got = [str(x).strip() for x in json.loads(raw) if str(x).strip()]
            if got:
                return got
        except ValueError:
            pass
    return list(DEFAULT_LOCATIONS)


# Built-in other spellings (Marc, Dec 17: "Main lot is Manheim", so Jimmy's old "Glenside lot" is Manheim)
DEFAULT_ALIASES = {"Manheim": ["Glenside lot", "Main lot"]}


def aliases(j: "Jimmy") -> dict[str, list[str]]:
    """Other spellings Kintone uses for each location ("Wyandotte Rd", ...): the ones typed on People,
    plus the built-in ones (Glenside lot and the home-location setting = Manheim, the main lot)."""
    try:
        saved = {k: [str(x) for x in v] for k, v in json.loads(j.db.get("roles:aliases") or "{}").items()}
    except ValueError:
        saved = {}
    out = {k: list(v) for k, v in saved.items()}
    home = (getattr(j.cfg, "home_location", "") or "").strip()
    built = {k: list(v) + ([home] if k == "Manheim" and home and home.lower() != k.lower() else [])
             for k, v in DEFAULT_ALIASES.items()}
    for k, v in built.items():
        if k in locations(j):
            have = [x.lower() for x in out.get(k, [])]
            out[k] = out.get(k, []) + [x for x in dict.fromkeys(v) if x.lower() not in have]
    return out


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = re.sub(r"\broad\b", "rd", s)
    s = re.sub(r"\bstreet\b", "st", s)
    return " ".join(s.split())


def match_location(j: "Jimmy", text: str) -> str:
    """Which of our locations a free-text place ("Manheim lot", "Wyandotte Rd") is, or ''.
    A vendor or the auction never matches ("Manheim Auto Auction" is not our Manheim lot)."""
    t = _norm(text)
    if not t or t.startswith("in transit"):
        return ""
    if _norm(j.cfg.auction_location) and _norm(j.cfg.auction_location) in t or "auction" in t:
        return ""
    al = aliases(j)
    for loc in locations(j):
        for name in [loc] + al.get(loc, []):
            n = _norm(name)
            if n and (t == n or re.search(rf"\b{re.escape(n)}\b", t)):
                return loc
    return ""


def save_locations(j: "Jimmy", editor: "Person", names: str, alias_text: str) -> str:
    locs = []
    for x in re.split(r"[\n,]", names or ""):
        x = " ".join(x.split())[:40]
        if x and x.lower() not in [y.lower() for y in locs]:
            locs.append(x)
    if not locs:
        return "Type at least one location."
    al: dict[str, list[str]] = {}
    for line in (alias_text or "").splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = next((x for x in locs if x.lower() == k.strip().lower()), "")
        if k:
            al[k] = [y.strip() for y in v.split(",") if y.strip()]
    before = {"locations": locations(j), "aliases": aliases(j)}
    j.db.put("roles:locations", json.dumps(locs))
    j.db.put("roles:aliases", json.dumps(al))
    j.db.log("roles_locations", actor=editor.name, before=before, after={"locations": locs, "aliases": al})
    return "Saved our locations: " + ", ".join(locs) + "."


def dept_types(j: "Jimmy") -> dict[str, str]:
    """In-house role -> the Recon Steps Type it does."""
    try:
        saved = json.loads(j.db.get("roles:dept_types") or "{}")
    except ValueError:
        saved = {}
    return {r: (saved[r] if r in saved else t) for r, t in DEPT_ROLES.items()}


def save_dept_types(j: "Jimmy", editor: "Person", form: dict[str, str]) -> str:
    before = dept_types(j)
    after = {r: " ".join(str(form.get("dt_" + r.replace(" ", "_"), "")).split())[:40] for r in DEPT_ROLES}
    j.db.put("roles:dept_types", json.dumps(after))
    j.db.log("roles_dept_types", actor=editor.name, before=before, after=after)
    return "Saved which step types the in-house roles do."


# ---- a person's tags --------------------------------------------------------------------------
def clean(raw: Any, locs: list[str] | None = None) -> dict[str, list[str]]:
    """{role: [locations]} with known roles only; unscoped roles and 'All' collapse to ['All']."""
    out: dict[str, list[str]] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        r = LEGACY.get(str(k).strip().lower())
        if not r:
            continue
        vs = [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]
        if locs is not None:
            vs = [ALL if x.lower() in ("all", "all locations") else
                  next((y for y in locs if y.lower() == x.lower()), "") for x in vs]
            vs = [x for x in vs if x]
        if r not in SCOPED or not vs or ALL in vs:
            vs = [ALL]
        out[r] = sorted(set(out.get(r, []) + vs), key=lambda x: (x != ALL, x))
        if ALL in out[r]:
            out[r] = [ALL]
    return out


def main_role(tags: dict[str, list[str]]) -> str:
    return next((m for r, m in _MAIN if r in tags), "")


def tags(j: "Jimmy", p: "Person | None") -> dict[str, list[str]]:
    """The person's role tags: saved on People, else worked out from the older settings."""
    if p is None or getattr(p, "kind", "") != "team":
        return {}
    if p.tags:
        return p.tags
    return legacy(j, p)


def legacy(j: "Jimmy", p: "Person") -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    r = LEGACY.get((p.role or "").strip().lower())
    if r:
        out[r] = [ALL]
    if r == "Owner":
        from . import teamedits
        if teamedits.get(j.db, p.name).get("admin"):
            out["Admin"] = [ALL]
    col = (p.inspects or "").lower()
    if col.strip():
        out["Check In / Final Check"] = [ALL]
    try:
        from . import people
        ins = people.profile(j, p).get("inspects") or []
    except Exception:  # noqa: BLE001
        ins = []
    if "checkin" in ins or "final" in ins:
        out["Check In / Final Check"] = [ALL]
    if "arbitration" in ins:
        out["Arbitration"] = [ALL]
    if "costs" in ins:
        out["Billing"] = [ALL]
    for dept, name in j.cfg.departments.items():
        if name == p.name:
            role = next((k for k, t in DEPT_ROLES.items() if t and t.lower() == dept.lower()), "")
            role = role or ("Internal Misc" if dept else "")
            if role:
                out[role] = [ALL]
    return out


def has(j: "Jimmy", p: "Person | None", role: str, loc: str = "") -> bool:
    """Does p hold this role (at this location, when one is given)? Turned-off people hold nothing."""
    if p is None or getattr(p, "kind", "") != "team" or p.contact_status == "Inactive":
        return False
    locs = tags(j, p).get(role)
    if not locs:
        return False
    return not loc or ALL in locs or loc in locs


def label(j: "Jimmy", p: "Person") -> str:
    """'Manager, Parts · Manheim' for lists."""
    return label_tags(tags(j, p))


def label_tags(t: dict[str, list[str]]) -> str:
    if not t:
        return "No role yet"
    if "Admin" in t:  # an Admin is always an Owner too: say Admin once
        t = {k: v for k, v in t.items() if k != "Owner"}
    return ", ".join(role_label(r) + ("" if v == [ALL] else " · " + " + ".join(v)) for r, v in
                     sorted(t.items(), key=lambda kv: NAMES.index(kv[0]) if kv[0] in NAMES else 99))


def can_sign_in(j: "Jimmy", p: "Person") -> bool:
    return any(has(j, p, r) for r in SIGN_IN)


def billing_only(j: "Jimmy", p: "Person | None") -> bool:
    """Billing and nothing that edits more (Owner, Admin, Manager)."""
    return has(j, p, "Billing") and not any(has(j, p, r) for r in ("Owner", "Admin", "Manager"))


# ---- who does in-house work for a car --------------------------------------------------------
def dept_roles_for(j: "Jimmy", step_type: str) -> list[str]:
    t = (step_type or "").strip().lower()
    return [r for r, typ in dept_types(j).items() if typ and typ.lower() == t]


def doers(j: "Jimmy", snap: "Snapshot", role: str, loc: str = "") -> list["Person"]:
    """People with this role at this location; if none, people with it for All locations."""
    team = [p for p in snap.team if p.contact_status != "Inactive"]
    here = [p for p in team if loc and has(j, p, role) and loc in tags(j, p).get(role, [])]
    if here:
        return here
    return [p for p in team if has(j, p, role) and ALL in tags(j, p).get(role, [])]


def dept_doer(j: "Jimmy", snap: "Snapshot", step_type: str, car: "Car | None") -> str:
    """Who does an in-house step of this type on this car: the role holder at the car's
    processing location, then All locations, then the old departments setting."""
    from . import procloc
    loc = procloc.of(j, car) if car is not None else ""
    for role in dept_roles_for(j, step_type):
        got = doers(j, snap, role, loc)
        if got:
            return got[0].name
    return j.cfg.departments.get(step_type, "") or next(
        (v for k, v in j.cfg.departments.items() if k.lower() == (step_type or "").lower()), "")


def is_dept_type(j: "Jimmy", snap: "Snapshot | None", step_type: str) -> bool:
    """An in-house step type: someone has its role, or the departments setting names it."""
    if step_type in j.cfg.departments:
        return True
    roles = dept_roles_for(j, step_type)
    if not roles or snap is None:
        return False
    return any(has(j, p, r) for r in roles for p in snap.team)


def dept_types_of(j: "Jimmy", snap: "Snapshot", p: "Person") -> list[str]:
    """Step types this person does in-house (any location)."""
    out = [d for d, m in j.cfg.departments.items() if m == p.name]
    for r, typ in dept_types(j).items():
        if typ and has(j, p, r) and typ not in out:
            out.append(typ)
    return out


# ---- the People filter -----------------------------------------------------------------------
def matches(j: "Jimmy", p: "Person", role: str = "", loc: str = "") -> bool:
    t = tags(j, p)
    if role and role not in t:
        return False
    if loc:
        vs = t.get(role) if role else [v for vv in t.values() for v in vv]
        if not vs or not (loc in vs or ALL in vs):
            return False
    return True


def covers_car(j: "Jimmy", p: "Person", role: str, car: "Car") -> bool:
    """Is this car in p's patch for the role? All locations: yes. Otherwise the car's processing
    location (or where it is now) must be one of theirs; a car whose location isn't known shows
    for everyone with the role, so nothing is missed."""
    locs = tags(j, p).get(role) or []
    if not locs or ALL in locs:
        return True
    from . import procloc
    loc = procloc.of(j, car)
    return not loc or loc in locs


def active_dept_types(j: "Jimmy", snap: "Snapshot | None" = None) -> set[str]:
    """Step types done in-house: the departments setting plus every in-house role somebody holds."""
    def load() -> set[str]:
        team = (snap or j.k.snapshot()).team
        out = set(j.cfg.departments)
        for r, typ in dept_types(j).items():
            if typ and any(has(j, p, r) for p in team):
                out.add(typ)
        return out
    from .speed import active, memo
    return memo("dept_types_active", load) if active() else load()


def dept_pairs(j: "Jimmy", snap: "Snapshot") -> list[tuple[str, str]]:
    """(step type, person) for every in-house list to send: each role holder, plus the old setting."""
    out: list[tuple[str, str]] = list(j.cfg.departments.items())
    for r, typ in dept_types(j).items():
        for p in snap.team:
            if typ and has(j, p, r) and (typ, p.name) not in out:
                out.append((typ, p.name))
    return out


def tagged(p: "Person | None", role: str) -> bool:
    """Quick check without Jimmy at hand: a saved tag, or the old single role word."""
    if p is None or getattr(p, "kind", "") != "team":
        return False
    if p.tags:
        return role in p.tags
    return LEGACY.get((p.role or "").strip().lower()) == role


# ---- one step given to an in-house person (any step type) ---------------------------------
def inhouse_of(j: "Jimmy", step_id: str) -> str:
    """The in-house person a step was given to on the car page or at check-in, or ''."""
    def load() -> dict[str, str]:
        out = {}
        for k, v in j.db.get_prefix(INHOUSE).items():
            try:
                rec = json.loads(v or "{}")
            except ValueError:
                continue
            if rec.get("person"):
                out[k[len(INHOUSE):]] = rec["person"]
        return out
    from .speed import active, memo
    return (memo("inhouse_steps", load) if active() else load()).get(str(step_id), "")


def inhouse_people(j: "Jimmy", snap: "Snapshot", car: "Car | None") -> list[tuple["Person", str]]:
    """(person, role) for everyone with an Internal role who covers this car's location."""
    out = []
    for p in snap.team:
        if p.contact_status == "Inactive":
            continue
        for r in INTERNAL:
            if has(j, p, r) and (car is None or covers_car(j, p, r, car)):
                out.append((p, r))
                break
    return out


def inhouse_options(j: "Jimmy", snap: "Snapshot", car: "Car | None") -> list[tuple[str, str]]:
    """Picker options: ('inhouse:<name>', '<name> (Internal Mechanic)')."""
    return [(INHOUSE + p.name, f"{p.name} ({r})") for p, r in inhouse_people(j, snap, car)]


def mark_inhouse(j: "Jimmy", step_id: str, person: str, by: str, prev_owner: str = "") -> None:
    """prev_owner: the step manager before, put back if the step later goes to a vendor."""
    old = _inhouse_rec(j, step_id)
    j.db.put(INHOUSE + str(step_id), json.dumps({"person": person, "by": by, "at": j.now().isoformat(),
                                                  "prev_owner": old.get("prev_owner", prev_owner)}))


def _inhouse_rec(j: "Jimmy", step_id: str) -> dict:
    try:
        return json.loads(j.db.get(INHOUSE + str(step_id)) or "{}")
    except ValueError:
        return {}


def inhouse_prev_owner(j: "Jimmy", step_id: str) -> "str | None":
    """The step manager to put back when an in-house step goes to a vendor (None = it wasn't in-house)."""
    rec = _inhouse_rec(j, step_id)
    return rec.get("prev_owner", "") if rec.get("person") else None


def clear_inhouse(j: "Jimmy", step_id: str) -> None:
    if j.db.get(INHOUSE + str(step_id)):
        j.db.put(INHOUSE + str(step_id), "{}")
