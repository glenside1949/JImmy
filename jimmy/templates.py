"""Every message Jimmy sends, in plain English, in one place, so Marc and Ben
can review and change the wording without touching the rules.

Each function returns the message body. Texts are short; one vendor's cars
are grouped into one message.
"""
from __future__ import annotations

from .models import Car, Step
from .util import fmt_date, step_name

SIGN = "Jimmy at Glenside Auto Sales"
STOP = "Reply STOP to opt out."


# Vendors who use email instead of texts (Marc, Dec 18): the same message, worded for email. Jimmy reads email
# replies (with photos attached) the same way as texts, so only the words change.
_EMAIL_WORDS = [
    ("You can also reply by text. Reply STOP to opt out.", "You can also just reply to this email."),
    ("You can also reply by text.", "You can also just reply to this email."),
    ("Put the stock number in the text.", "Put the stock number in your reply."),
    ("please text a few BEFORE photos", "please reply with a few BEFORE photos"),
    ("text COMPLETED photos", "reply with COMPLETED photos"),
    ("Text the photos and a photo of the invoice with the stock number, or email them to jimmy@glensideauto.com.",
     "Reply with the photos and the invoice attached, with the stock number."),
    ("Reply with a photo of each invoice, or email it to jimmy@glensideauto.com.",
     "Reply with each invoice attached (PDF or photo), with the stock number."),
    ("Text a photo of the estimate", "Reply with the estimate attached"),
    ("until we text the approval", "until we send the approval"),
    ("reply to the text", "reply to this email"),
]


def for_email(body: str) -> str:
    """A vendor message that goes by email: no STOP line, and "reply" instead of "text"."""
    for a, b in _EMAIL_WORDS:
        body = body.replace(a, b)
    body = body.replace(f" {STOP}", "").replace(f"\n{STOP}", "").replace(STOP, "")
    return body.strip()


def _line(car: Car, step: Step, extra: str = "") -> str:
    s = f"- {car.label}, {step_name(step.type)}"
    return s + (f", {extra}" if extra else "")


def vendor_checkin(items: list[tuple[Car, Step]]) -> str:
    if len(items) == 1:
        car, step = items[0]
        return (f"{SIGN}: {car.label} ({step_name(step.type)}) is due back from you {fmt_date(step.due)}. "
                f"Still on track? Reply YES or a new date and reason. {STOP}")
    lines = "\n".join(_line(c, s, f"due {fmt_date(s.due)}") for c, s in items)
    return (f"{SIGN}: these cars are coming due with you:\n{lines}\n"
            f"Still on track? Reply YES, or the car and a new date and reason. {STOP}")


def vendor_nudge(items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s, f"due {fmt_date(s.due)}") for c, s in items)
    return (f"{SIGN}: following up, we didn't hear back on:\n{lines}\n"
            f"Reply YES if on track, or a new date and reason. {STOP}")


def vendor_late(items: list[tuple[Car, Step, int]]) -> str:
    worst = max(d for _, _, d in items)
    lines = "\n".join(_line(c, s, f"{d} day{'s' if d != 1 else ''} late (due {fmt_date(s.due)})")
                      for c, s, d in items)
    if worst >= 5:
        head = "These cars are well past due and the owners have been told:"
    elif worst >= 3:
        head = "These cars are past due. We need a firm date today:"
    else:
        head = "These cars are past due:"
    return (f"{SIGN}: {head}\n{lines}\n"
            f"Reply DONE, or a new date and reason (parts, waiting on Glenside, backlog, other). {STOP}")


def vendor_invoice_request(items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s, f"done {fmt_date(s.completed)}") for c, s in items)
    return (f"{SIGN}: we have these marked done but no invoice yet:\n{lines}\n"
            f"Reply with a photo of each invoice, or email it to jimmy@glensideauto.com. {STOP}")


def vendor_before_photos(items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s) for c, s in items)
    return (f"{SIGN}: please text a few BEFORE photos of the damage/work area before you start on:\n{lines}\n"
            f"Put the stock number in the text. We keep them as proof of the repair. {STOP}")


def vendor_closeout(items) -> str:
    """items: (car, step, need_invoice, need_after_photos)"""
    lines = []
    for c, s, inv, pics in items:
        need = " and ".join(x for x, f in (("AFTER photos", pics), ("invoice", inv)) if f)
        lines.append(_line(c, s, f"done {fmt_date(s.completed)}: need {need}"))
    body = "\n".join(lines)
    return (f"{SIGN}: to close out these cars we still need:\n{body}\n"
            f"Text the photos and a photo of the invoice with the stock number, or email them to "
            f"jimmy@glensideauto.com. {STOP}")


def photo_which_car() -> str:
    return (f"{SIGN}: thanks for the photos. Which car are they for? Please resend with the stock number "
            f"and BEFORE or AFTER.")


def combine(bodies: list[str]) -> str:
    """One text per vendor per run: join the parts, sign once, STOP once."""
    if len(bodies) == 1:
        return bodies[0]
    parts = []
    for i, b in enumerate(bodies):
        b = b.replace(f" {STOP}", "").replace(STOP, "").strip()
        if i:
            b = b.removeprefix(f"{SIGN}: ")
            b = b[:1].upper() + b[1:]
        parts.append(b)
    return "\n\n".join(parts) + f"\n{STOP}"


def vendor_estimate_request(items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s) for c, s in items)
    return (f"{SIGN}: before starting, please send your ESTIMATE and a few BEFORE photos for:\n{lines}\n"
            f"Text a photo of the estimate (or the amount and the work), with the stock number. "
            f"No work until we text the approval. {STOP}")


def vendor_completed_photos(items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s) for c, s in items)
    return (f"{SIGN}: please text COMPLETED photos of the finished work for:\n{lines}\n"
            f"The job is closed out and your payment terms start once we have them. {STOP}")


def second_quote_request(car: Car, step: Step, description: str, photos_link: str) -> str:
    return (f"{SIGN}: can you quote this job? {car.label}, {step_name(step.type)}: {description or 'see photos'}. "
            f"Photos: {photos_link}\nReply with your price and how many days it would take. {STOP}")


def approval_request(car: Car, step: Step, ests: list[dict], book, recon_so_far: float, reasons: list[str],
                     note: str, already_approved: float, photos_link: str) -> str:
    def m(x):
        return f"${float(x):,.0f}"
    head = f"{SIGN}: "
    if note:
        head += f"({note}) "
    if reasons:
        head += "Owner approval needed (" + "; ".join(reasons) + "). "
    else:
        head += "Estimate to approve. "
    if len(ests) == 1:
        e = ests[0]
        sup = e["kind"] == "supplement"
        what = "Extra work on approved job" if sup else "Estimate"
        total = float(e["amount"]) + (already_approved if sup else 0)
        extra = f" Step total would be {m(total)} ({m(already_approved)} already approved)." if sup else ""
        diff = ""
        if book:
            d = total - book
            diff = f" Book {m(book)} ({'+' if d >= 0 else '-'}{m(abs(d))}, {abs(d) / book * 100:.0f}% {'over' if d >= 0 else 'under'})."
        return (head + f"{car.label}, {step.type}. {what}: {e['vendor']} {m(e['amount'])}"
                f"{' for ' + e['description'] if e['description'] else ''}.{extra}{diff} "
                f"Car recon so far {m(recon_so_far)}. Photos: {photos_link}\nReply Y{e['id']} to approve, "
                f"N{e['id']} to decline, CALL{e['id']} to talk, Q{e['id']} for a second quote.")
    a, b = ests[0], ests[1]
    return (head + f"{car.label}, {step.type}. A: {a['vendor']} {m(a['amount'])}. B: {b['vendor']} {m(b['amount'])}."
            f"{' Book ' + m(book) + '.' if book else ''} Car recon so far {m(recon_so_far)}. Photos: {photos_link}\n"
            f"Reply A{a['id']} or B{a['id']}, N{a['id']} to decline both, CALL{a['id']} to talk.")


def vendor_approved(car: Car, step: Step, amount: float, kind: str, due) -> str:
    what = "the extra work" if kind == "supplement" else step_name(step.type)
    return (f"{SIGN}: approved, ${amount:,.0f} for {what} on {car.label}. Please start. "
            f"Due {fmt_date(due)}. When finished, text COMPLETED photos. Any change to the work needs "
            f"approval first. {STOP}")


def vendor_hold(car: Car, step: Step) -> str:
    return (f"{SIGN}: please hold off on {car.label} ({step_name(step.type)}). Not approved yet; our manager will "
            f"call you today. {STOP}")


def vendor_not_chosen(car: Car, step: Step) -> str:
    return (f"{SIGN}: thanks for the estimate on {car.label} ({step_name(step.type)}). We're sending this job elsewhere; "
            f"please don't start. Our driver will pick the car up. {STOP}")


def manager_call_vendor(vendor: str, phone: str, items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s, f"due {fmt_date(s.due)}") for c, s in items)
    return (f"{SIGN}: {vendor} hasn't answered about cars due today. Please call them"
            f"{' at ' + phone if phone else ''}:\n{lines}")


def owner_escalation(vendor: str, manager: str, items: list[tuple[Car, Step, int]]) -> str:
    lines = "\n".join(_line(c, s, f"{d} days late, manager {manager or '?'}") for c, s, d in items)
    return f"{SIGN}: escalation. {vendor} is 5+ days late on:\n{lines}"


def manager_invoice_overdue(vendor: str, items: list[tuple[Car, Step]]) -> str:
    lines = "\n".join(_line(c, s, f"done {fmt_date(s.completed)}") for c, s in items)
    return f"{SIGN}: {vendor} still hasn't sent invoices for:\n{lines}\nPlease follow up with them."


def manager_new_date(car: Car, step: Step, old, new, reason: str, vendor: str) -> str:
    return (f"{SIGN}: {vendor} moved {car.label} ({step.type}) from {fmt_date(old)} to "
            f"{fmt_date(new)}. Reason: {reason or 'none given'}.")


def morning_list(name: str, sections: dict[str, list[str]]) -> str:
    parts = [f"{SIGN}: good morning {name.split()[0]}. Cars that need you today:"]
    for title, lines in sections.items():
        if lines:
            parts.append(f"{title}:")
            parts.extend(f"- {x}" for x in lines)
    return "\n".join(parts)


def friday_slip(car: Car, old, new, cause: str) -> str:
    return (f"{SIGN}: {car.label} won't make Friday {fmt_date(old)}. New target {fmt_date(new)}. "
            f"Holding it up: {cause}.")


def off_track(car: Car, run, cutoff, reasons: list[str]) -> str:
    return (f"{SIGN}: OFF TRACK: {car.label} won't make its Target Run Date {fmt_date(run)} "
            f"(done by {fmt_date(cutoff)} 6 PM) unless something changes. "
            + "; ".join(reasons[:3]) + ".")


def needs_run_date(car: Car, old, suggest) -> str:
    if old:
        return (f"{SIGN}: OFF TRACK: {car.label} missed its Target Run Date {fmt_date(old)}. Please enter a new "
                f"Target Run Date in Kintone. Earliest it can make: {fmt_date(suggest)}.")
    return (f"{SIGN}: {car.label} was checked in without a Target Run Date. Please enter one in Kintone. "
            f"Earliest it can make: {fmt_date(suggest)}.")


def friday_second_slip(car: Car, open_steps: list[Step]) -> str:
    lines = "\n".join(f"- {s.type} at {s.vendor or 'no vendor'}, due {fmt_date(s.due)}" for s in open_steps)
    return (f"{SIGN}: {car.label} has missed {car.friday_slips} run dates. "
            f"Now aimed at {fmt_date(car.target_sale)}. Open steps:\n{lines}")


def date_watch_flag(vendor: str, reasons: list[str]) -> str:
    return f"{SIGN}: date-change watch on {vendor}: " + "; ".join(reasons) + "."


def no_response_other_channel(name: str, original: str) -> str:
    return (f"Hi {name}, this is Jimmy at Glenside Auto Sales. We texted you and didn't hear back. "
            f"Here is what we need:\n\n{original}\n\nPlease reply to this email or text us back.")


def no_response_manager(name: str, kind: str, phone: str, email: str) -> str:
    return (f"{SIGN}: {name} ({kind}) hasn't answered texts or email for over a business day. "
            f"Please call them and check their number ({phone or 'none'}) and email ({email or 'none'}). "
            f"Reply with the new number or email and I'll update it.")


def ack(summary: list[str]) -> str:
    if not summary:
        return f"{SIGN}: thanks, got it."
    return f"{SIGN}: thanks, got it:\n" + "\n".join(f"- {s}" for s in summary)


def unclear_reply() -> str:
    return (f"{SIGN}: sorry, I couldn't tell which car that was about. "
            f"Please include the stock number or last 6 of the VIN.")


def help_text(support: str) -> str:
    return (f"{SIGN}: operational texts about vehicles you work on. Msg frequency varies. "
            f"Msg & data rates may apply. {support}. Reply STOP to opt out.")


def stop_confirm() -> str:
    return f"{SIGN}: you're opted out and won't get more texts. Reply START to opt back in."


def health_alert(reason: str) -> str:
    return f"{SIGN} HEALTH ALERT: {reason}. Sending is paused until you reply RESUME."


def new_moves(items) -> str:
    lines = "\n".join(f"- {c.label}: {jb['from_loc']} to {jb['to_loc']}" for c, jb in items)
    return (f"{SIGN}: new car moves:\n{lines}\n"
            f"Reply 'picked up <stock>' and 'dropped <stock>' as you go.")


def auction_run(friday, items) -> str:
    lines = "\n".join(f"- {c.label}, now at {jb['from_loc']}" for c, jb in items)
    return (f"{SIGN}: {len(items)} car(s) to take to the auction for Friday {friday.month}/{friday.day}:\n{lines}\n"
            f"Reply 'dropped <stock>' when each is at the auction.")


def department_list(dept: str, name: str, sections: dict[str, list[str]]) -> str:
    parts = [f"{SIGN}: good morning {name.split()[0]}. {dept} today:"]
    for title, lines in sections.items():
        if lines:
            parts.append(f"{title}:")
            parts.extend(f"- {x}" for x in lines)
    return "\n".join(parts)

