"""Jimmy's reading: turns a free-text reply (or an invoice photo) into
structured actions. Claude does the reading; the rules engine decides what
to do. Claude never sends anything and never approves anything.

`ClaudeBrain` calls the Claude API. `FakeBrain` is a simple rule-based reader
for tests and for running without an API key.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

ACTIONS = [
    "on_track",        # vendor confirms the due date
    "new_date",        # vendor gives a new due date
    "done",            # work finished
    "problem",         # something wrong, needs a person
    "picked_up",       # car picked up / left a place
    "dropped_off",     # car arrived at a vendor or the lot
    "location",        # says where the car is
    "waiting_on_glenside",  # vendor is waiting on us (approval, part, pickup)
    "invoice_info",    # mentions invoice / amount
    "estimate",        # vendor quotes a price for the work (amount + what the work is)
    "contact_update",  # a manager sends a new phone/email for someone
    "other",
]
REASONS = ["Parts", "Glenside approval", "Backlog", "Other"]


@dataclass
class Action:
    action: str
    step_id: str | None = None
    new_date: date | None = None
    reason: str | None = None
    location: str | None = None
    amount: float | None = None
    contact_for: str | None = None
    phone: str | None = None
    email: str | None = None
    note: str = ""


@dataclass
class Reading:
    actions: list[Action] = field(default_factory=list)
    needs_human: bool = False
    summary: str = ""


@dataclass
class InvoiceReading:
    vendor: str | None = None
    amount: float | None = None
    stock: str | None = None
    vin_last6: str | None = None
    invoice_date: date | None = None
    confidence: str = "low"
    description: str = ""


class Brain(Protocol):
    def read_reply(self, sender: str, sender_kind: str, text: str, items: list[dict], today: date) -> Reading: ...
    def read_invoice(self, image: bytes, media_type: str, items: list[dict]) -> InvoiceReading: ...
    def classify_image(self, image: bytes, media_type: str) -> str: ...


# ---------------------------------------------------------------------------
SYSTEM = """You are the reading module of Jimmy, the inventory and process manager at Glenside Auto Sales, a used-car dealer.
Vendors (body shops, mechanics, detailers, transporters) and staff reply to Jimmy's texts and emails about recon steps on specific cars.
Your only job is to turn one reply into structured actions. You do not write replies and you never approve anything.

Rules:
- Only refer to step_ids from the list of open items you are given. Never invent one.
- Match cars by stock number, last digits of the VIN, year/make/model, or the step type. If the reply covers every listed item (for example a bare "YES" or "all good"), give one action per item.
- If the reply clearly refers to one car but you cannot tell which listed item, or it could be more than one, set needs_human true and leave step_id null.
- Dates: resolve relative dates ("Thursday", "tomorrow", "end of next week") against today's date, always to a future or today's date, and give them as YYYY-MM-DD.
- A new date needs a reason. Map it to one of: Parts, Glenside approval, Backlog, Other. Use null if none was given.
- "waiting on you/your approval/the part you're sending/your pickup" means waiting_on_glenside.
- A price quote for work ("bumper repaint $640", "needs 2 more panels, another $300") is action estimate with amount and a short note describing the work. Extra work found after a job started is also an estimate.
- Anything angry, about money disputes, damage, injury, or that asks for a person: action problem and needs_human true.
- summary: one short plain-English line saying what you understood.
"""

_ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS},
        "step_id": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "new_date": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "reason": {"anyOf": [{"type": "string", "enum": REASONS}, {"type": "null"}]},
        "location": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "amount": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "contact_for": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "phone": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "email": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "note": {"type": "string"},
    },
    "required": ["action", "step_id", "new_date", "reason", "location", "amount", "contact_for", "phone",
                 "email", "note"],
    "additionalProperties": False,
}
READING_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {"type": "array", "items": _ACTION_SCHEMA},
        "needs_human": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": ["actions", "needs_human", "summary"],
    "additionalProperties": False,
}
CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {"kind": {"type": "string", "enum": ["estimate", "invoice", "vehicle", "other"]}},
    "required": ["kind"],
    "additionalProperties": False,
}
INVOICE_SCHEMA = {
    "type": "object",
    "properties": {
        "vendor": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "amount": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "stock": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "vin_last6": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "invoice_date": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "description": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["vendor", "amount", "stock", "vin_last6", "invoice_date", "description", "confidence"],
    "additionalProperties": False,
}


FIND_SYSTEM = """You help staff at Glenside Auto Sales, a used-car dealer, find a car in their inventory list.
Someone typed or said a description, often loose or misheard by speech to text ("blue Chevy truck I bought at JL Freed
last Tuesday"). Pick the cars from the list that best fit it, best first, at most 5. Allow for spelling and speech
mistakes, model nicknames (Silverado and Sierra are trucks, Equinox is an SUV), and approximate dates. A blank detail
in the list means unknown, not a mismatch. Only return stock numbers that are in the list. If nothing fits, return
no matches. For each, give a short reason in plain words (under 15 words)."""
FIND_SCHEMA = {
    "type": "object",
    "properties": {"matches": {"type": "array", "items": {
        "type": "object",
        "properties": {"stock": {"type": "string"}, "why": {"type": "string"}},
        "required": ["stock", "why"], "additionalProperties": False}}},
    "required": ["matches"],
    "additionalProperties": False,
}


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None


def _to_reading(data: dict, valid_ids: set[str]) -> Reading:
    out = Reading(needs_human=bool(data.get("needs_human")), summary=data.get("summary", ""))
    for a in data.get("actions", []):
        sid = a.get("step_id")
        if sid and sid not in valid_ids:  # never trust an invented id
            out.needs_human = True
            sid = None
        out.actions.append(Action(
            action=a["action"], step_id=sid, new_date=_date(a.get("new_date")), reason=a.get("reason"),
            location=a.get("location"), amount=a.get("amount"), contact_for=a.get("contact_for"),
            phone=a.get("phone"), email=a.get("email"), note=a.get("note", ""),
        ))
    return out


class ClaudeBrain:
    def __init__(self, model: str = "claude-opus-5-5", client: Any = None):
        import anthropic

        self.model = model
        self.client = client or anthropic.Anthropic()  # reads ANTHROPIC_API_KEY

    def _call(self, content: list[dict], schema: dict, system: str, effort: str = "medium") -> dict:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            # if a safety classifier declines, the API retries on a fallback model
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude declined to read this message")
        text = next(b.text for b in resp.content if b.type == "text")
        return json.loads(text)

    @staticmethod
    def _media_block(image: bytes, media_type: str) -> dict:
        b64 = base64.standard_b64encode(image).decode()
        if media_type == "application/pdf":
            return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
        return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}

    def classify_image(self, image: bytes, media_type: str) -> str:
        data = self._call([self._media_block(image, media_type),
                           {"type": "text", "text": "Is this a repair estimate or quote (estimate), a final invoice "
                                                    "or bill (invoice), a photo of a vehicle or vehicle part "
                                                    "(vehicle), or something else (other)?"}],
                          CLASSIFY_SCHEMA, "You sort images sent to a car dealer's recon team.")
        return data["kind"]

    def read_reply(self, sender: str, sender_kind: str, text: str, items: list[dict], today: date) -> Reading:
        prompt = (
            f"Today is {today.strftime('%A')} {today.isoformat()}.\n"
            f"Reply from {sender} ({sender_kind}).\n\n"
            f"Open items Jimmy has with this person:\n{json.dumps(items, indent=1, default=str)}\n\n"
            f"<reply>\n{text}\n</reply>"
        )
        data = self._call([{"type": "text", "text": prompt}], READING_SCHEMA, SYSTEM)
        return _to_reading(data, {i["step_id"] for i in items})

    def find_cars(self, query: str, cars: list[dict], today: date) -> list[dict]:
        """Car search fallback: which of these cars does a plain-language
        description mean? Returns [{"stock", "why"}], best first, only stock
        numbers from the list."""
        prompt = (f"Today is {today.strftime('%A')} {today.isoformat()}.\n"
                  f"Cars (stock, VIN end, year, make, Model & Trim, color, body, bought from, buyer, "
                  f"in stock date, where it is, vendors):\n{json.dumps(cars, default=str)}\n\n"
                  f"<search>\n{query}\n</search>")
        data = self._call([{"type": "text", "text": prompt}], FIND_SCHEMA, FIND_SYSTEM, effort="low")
        valid = {str(c["stock"]) for c in cars}
        return [m for m in data.get("matches", []) if str(m.get("stock")) in valid][:5]

    def read_invoice(self, image: bytes, media_type: str, items: list[dict]) -> InvoiceReading:
        block = self._media_block(image, media_type)
        prompt = ("Read this vendor estimate or invoice for a car repair or recon job. Give the vendor name, the "
                  "total amount, the car's stock number and last 6 of the VIN if shown, the date, and a short "
                  "description of the work. "
                  "Use null for anything not shown. Cars this vendor has open:\n"
                  + json.dumps(items, default=str))
        data = self._call([block, {"type": "text", "text": prompt}], INVOICE_SCHEMA,
                          "You read vendor invoices for Glenside Auto Sales. Report only what is printed.")
        return InvoiceReading(
            vendor=data["vendor"], amount=data["amount"], stock=data["stock"], vin_last6=data["vin_last6"],
            invoice_date=_date(data["invoice_date"]), confidence=data["confidence"],
            description=data.get("description", ""),
        )


# ---------------------------------------------------------------------------
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class FakeBrain:
    """Good-enough reader for tests: YES, DONE, a date, a stock number."""

    def find_cars(self, query: str, cars: list[dict], today: date) -> list[dict]:
        """No AI here: the closest cars by shared words."""
        ws = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored = []
        for c in cars:
            hay = set(re.findall(r"[a-z0-9]+", " ".join(str(v) for v in c.values()).lower()))
            n = len(ws & hay)
            if n:
                scored.append((n, c["stock"]))
        scored.sort(reverse=True)
        return [{"stock": s, "why": "shares words with your search"} for _, s in scored[:3]]

    def read_reply(self, sender: str, sender_kind: str, text: str, items: list[dict], today: date) -> Reading:
        t = text.lower()
        target = [i for i in items if i.get("stock") and re.search(rf"\b{re.escape(str(i['stock']))}\b", t)]
        target = target or (items if len(items) == 1 or re.fullmatch(r"\s*(yes|y|done|all good)\W*", t) else [])
        if not target:
            return Reading(needs_human=True, summary="could not tell which car")
        d = _parse_date(t, today)
        reason = ("Parts" if "part" in t else "Backlog" if "backlog" in t or "busy" in t
                  else "Glenside approval" if "approv" in t else "Other" if d else None)
        acts = []
        money = re.search(r"\$\s*([\d,]+(?:\.\d\d)?)", t)
        for i in target:
            if money:
                acts.append(Action("estimate", i["step_id"], amount=float(money.group(1).replace(",", "")),
                                   note=re.sub(r"\$\s*[\d,.]+", "", text).strip()))
            elif "done" in t or "finished" in t or "ready" in t or "arrived" in t:
                acts.append(Action("done", i["step_id"]))
            elif "waiting on you" in t or "your approval" in t:
                acts.append(Action("waiting_on_glenside", i["step_id"]))
            elif d:
                acts.append(Action("new_date", i["step_id"], new_date=d, reason=reason))
            elif "picked up" in t or "picked" in t:
                acts.append(Action("picked_up", i["step_id"]))
            elif "dropped" in t or "delivered" in t:
                acts.append(Action("dropped_off", i["step_id"]))
            elif re.search(r"\b(yes|y|on track|good)\b", t):
                acts.append(Action("on_track", i["step_id"]))
            elif "problem" in t or "issue" in t:
                acts.append(Action("problem", i["step_id"], note=text))
        if not acts:
            return Reading(needs_human=True, summary="unclear")
        return Reading(actions=acts, summary=f"{len(acts)} update(s)")

    def classify_image(self, image: bytes, media_type: str) -> str:
        up = image.upper()
        return "estimate" if b"ESTIMATE" in up else "invoice" if b"INVOICE" in up else "vehicle"

    def read_invoice(self, image: bytes, media_type: str, items: list[dict]) -> InvoiceReading:
        txt = image.decode(errors="ignore")
        m = re.search(r"total\D*([\d,]+\.?\d*)", txt, re.I)
        s = re.search(r"stock\D*(\w+)", txt, re.I)
        d = re.search(r"work:\s*([^\n]+)", txt, re.I)
        return InvoiceReading(amount=float(m.group(1).replace(",", "")) if m else None,
                              stock=s.group(1) if s else None, confidence="high" if m and s else "low",
                              description=d.group(1).strip() if d else "")


def _parse_date(t: str, today: date) -> date | None:
    m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", t)
    if m:
        mo, dy = int(m.group(1)), int(m.group(2))
        y = today.year if (mo, dy) >= (today.month, today.day) else today.year + 1
        try:
            return date(y, mo, dy)
        except ValueError:
            return None
    if "tomorrow" in t:
        return today + timedelta(days=1)
    for i, wd in enumerate(_WEEKDAYS):
        if wd in t:
            return today + timedelta(days=(i - today.weekday()) % 7 or 7)
    return None
