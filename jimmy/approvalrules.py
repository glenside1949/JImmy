"""Who approves an estimate: adjustable rules (Marc, Dec 14: "if the estimate is
below $1000 Joey can approve it. Above it goes to the buyer. We would want to
adjust that", per buyer too).

Set on Settings > Owner settings > Estimate approvals. One rule for all cars,
and optionally a rule per buyer that replaces it for that buyer's cars:

  * Small estimates: a set person (e.g. Joey) approves when the step total is
    at or under an amount (e.g. $1,000). Nobody = skip this tier.
  * Above that: the car's buyer (Kintone Buyer), up to the buyer's limit. Blank
    limit = their Team tab Approval Limit, else $1,000. A car with no buyer on
    the Team tab goes to the step's manager instead, at their limit.
  * Over that limit, and the owner rules (10% over book, car recon over
    $2,500, flagged vendor, two quotes): Ben, then Marc. See approvals.py.

Stored in Jimmy's database (setting:approval_rules), every change logged
(approval_rules_changed) with who made it.
"""
from __future__ import annotations

import json
from html import escape
from typing import TYPE_CHECKING, Any

from .models import Person, Snapshot

if TYPE_CHECKING:
    from .engine import Jimmy

KEY = "setting:approval_rules"
SAME = "__same__"  # per-buyer row: use the all-cars small-estimate person


def load(j: "Jimmy") -> dict[str, Any]:
    try:
        r = json.loads(j.db.get(KEY) or "{}")
    except ValueError:
        r = {}
    r.setdefault("default", {})
    r.setdefault("buyers", {})
    return r


def rule_for(j: "Jimmy", buyer: str | None) -> dict[str, Any]:
    """The rule for a buyer's cars: their own row over the all-cars row, field by field."""
    r = load(j)
    base = {"first": "", "first_upto": None, "buyer_upto": None, **r["default"]}
    own = r["buyers"].get((buyer or "").lower()) if buyer else None
    if not own:
        return base
    out = dict(base)
    if own.get("first", SAME) != SAME:
        out["first"] = own.get("first", "")
        out["first_upto"] = own.get("first_upto")
    if own.get("buyer_upto") is not None:
        out["buyer_upto"] = own["buyer_upto"]
    return out


def _num(v: str) -> float | None:
    v = (v or "").replace("$", "").replace(",", "").strip()
    if not v:
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if x >= 0 else None


def buyers(j: "Jimmy", snap: Snapshot) -> list[Person]:
    """Team members who buy cars: Buyer role, or named as a car's buyer."""
    from .approvals import buyer_of
    from .roles import tagged as _tagged
    seen: dict[str, Person] = {}
    for p in snap.team:
        if (p.role or "").strip().lower() == "buyer" or _tagged(p, "Buyer"):
            seen[p.name.lower()] = p
    for c in snap.cars:
        b = buyer_of(j, snap, c)
        if b is not None:
            seen[b.name.lower()] = b
    return sorted(seen.values(), key=lambda p: p.name.lower())


def save(j: "Jimmy", snap: Snapshot, by: str, form: dict[str, str]) -> str:
    team = {p.name.lower(): p.name for p in snap.team}
    old = load(j)

    def person(v: str, allow_same: bool) -> str | None:
        if allow_same and v == SAME:
            return SAME
        if not v:
            return ""
        return team.get(v.lower())

    first = person(form.get("first_default", ""), False)
    if first is None:
        return "Pick someone from the Team list."
    upto = _num(form.get("upto_default", ""))
    if first and upto is None:
        return "Enter the amount the small-estimate person can approve up to."
    new: dict[str, Any] = {"default": {"first": first, "first_upto": upto if first else None,
                                       "buyer_upto": _num(form.get("buyer_default", ""))}, "buyers": {}}
    for i in range(200):
        name = form.get(f"name_{i}")
        if name is None:
            break
        f = person(form.get(f"first_{i}", SAME), True)
        if f is None:
            return f"Pick someone from the Team list for {name}."
        u = _num(form.get(f"upto_{i}", ""))
        if f not in (SAME, "") and u is None:
            return f"Enter the amount {f} can approve up to on {name}'s cars."
        b = _num(form.get(f"buyer_{i}", ""))
        if f == SAME and b is None:
            continue  # nothing of their own: the all-cars rule applies
        new["buyers"][name.lower()] = {"first": f, "first_upto": u if f not in (SAME, "") else None,
                                       "buyer_upto": b}
    j.db.put(KEY, json.dumps(new))
    j.db.log("approval_rules_changed", person=by, actor=by, old=old, new=new)
    return "Estimate approval rules saved. They apply to the next estimate that comes in."


def _m(x: float | None) -> str:
    return "" if x is None else f"{x:,.0f}"


def describe(j: "Jimmy", r: dict[str, Any], buyer_word: str = "the buyer") -> str:
    lim = f"${_m(r['buyer_upto'])}" if r.get("buyer_upto") is not None else \
        f"their Team tab limit or ${_m(j.cfg.default_manager_limit)}"
    head = (f"{r['first']} approves up to ${_m(r['first_upto'])}; above that {buyer_word}" if r.get("first")
            else f"{buyer_word[0].upper() + buyer_word[1:]} approves")
    return f"{head} up to {lim}; over that Ben, then Marc."


def settings_card(j: "Jimmy", snap: Snapshot) -> str:
    r = load(j)
    d = {"first": "", "first_upto": None, "buyer_upto": None, **r["default"]}
    team = sorted(snap.team, key=lambda p: p.name.lower())

    def opts(sel: str, same: bool) -> str:
        o = (f"<option value='{SAME}'{' selected' if sel == SAME else ''}>Same as all cars</option>" if same else "")
        o += f"<option value=''{' selected' if sel == '' else ''}>Nobody: the buyer approves</option>"
        o += "".join(f"<option value='{escape(p.name, quote=True)}'{' selected' if p.name == sel else ''}>"
                     f"{escape(p.name)}</option>" for p in team)
        return o

    def money_in(name: str, v: float | None, ph: str) -> str:
        return (f"$<input name={name} inputmode=decimal style='width:90px' value='{_m(v)}' "
                f"placeholder='{escape(ph, quote=True)}'>")

    rows = [f"<tr><td><b>All cars</b></td><td><select name=first_default>{opts(d['first'], False)}</select> "
            f"up to {money_in('upto_default', d['first_upto'], '1,000')}</td>"
            f"<td>{money_in('buyer_default', d['buyer_upto'], 'default')}</td>"
            f"<td><small>{escape(describe(j, d))}</small></td></tr>"]
    for i, b in enumerate(buyers(j, snap)):
        own = r["buyers"].get(b.name.lower(), {})
        eff = rule_for(j, b.name)
        rows.append(f"<tr><td>{escape(b.name)}<input type=hidden name=name_{i} value='{escape(b.name, quote=True)}'></td>"
                    f"<td><select name=first_{i}>{opts(own.get('first', SAME), True)}</select> "
                    f"up to {money_in(f'upto_{i}', own.get('first_upto'), 'amount')}</td>"
                    f"<td>{money_in(f'buyer_{i}', own.get('buyer_upto'), 'default')}</td>"
                    f"<td><small>{escape(describe(j, eff, b.name))}</small></td></tr>")
    return ("<div class=card id=approvals><h3 style='margin-top:0'>Estimate approvals</h3>"
            "<p class=muted>Who answers a vendor's estimate. Small estimates can go to one person (for example Joey up "
            "to $1,000); above that the car's buyer approves, up to their limit; over that Ben, then Marc. A buyer's row "
            "replaces the all-cars rule on their cars. Cars with no buyer go to the step's manager instead of the buyer. "
            "Ben still gets anything 10% over book, a car over the recon limit, a flagged vendor or two quotes. Nothing "
            "can be approved until the vendor's before photos are in.</p>"
            "<form method=post action='/dashboard/owner'><input type=hidden name=action value=approval_rules>"
            "<div class=tw><table><tr><th>Cars bought by</th><th>Small estimates</th><th>Buyer approves up to</th>"
            f"<th>What happens</th></tr>{''.join(rows)}</table></div><p><button>Save</button></p></form></div>")
