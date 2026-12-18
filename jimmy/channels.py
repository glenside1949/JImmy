"""Text and email senders (Twilio, Postmark) plus fakes for tests.

The `Outbox` sits in front of both and enforces the safety rules:
  * read-only mode: nothing is sent at all (kept in the log as "held");
  * test mode: everything goes to Marc, labelled with the real recipient;
  * pilot allow-list;
  * opted-out contacts are never texted;
  * per-run send cap (health check);
  * every message is stored in Jimmy's DB, logged as an event and copied to
    the Kintone Message Log.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .config import Config
from .db import DB
from .util import norm_phone, utcnow


class SmsSender(Protocol):
    def send(self, to: str, body: str) -> str: ...


class EmailSender(Protocol):
    # html and attachments are optional extras (the auction sheet uses them);
    # attachments: [{"Name": ..., "Content": bytes, "ContentType": ...}]
    def send(self, to: str, subject: str, body: str, html: str = "", attachments: list[dict] | None = None) -> str: ...


@dataclass
class FakeSms:
    sent: list[tuple[str, str]] = field(default_factory=list)

    def send(self, to: str, body: str) -> str:
        self.sent.append((to, body))
        return f"SMfake{len(self.sent)}"


@dataclass
class FakeEmail:
    sent: list[tuple[str, str, str]] = field(default_factory=list)
    extras: list[dict] = field(default_factory=list)  # html + attachments, same order as sent

    def send(self, to: str, subject: str, body: str, html: str = "", attachments: list[dict] | None = None) -> str:
        self.sent.append((to, subject, body))
        self.extras.append({"html": html, "attachments": attachments or []})
        return f"email-fake-{len(self.sent)}"


class TwilioSms:
    def __init__(self, cfg: Config, client: httpx.Client | None = None):
        self.cfg = cfg
        self.http = client or httpx.Client(
            base_url="https://api.twilio.com",
            auth=(cfg.twilio_account_sid, cfg.twilio_auth_token),
            timeout=30,
        )

    # Twilio errors that mean the Messaging Service itself is the problem: try the plain From number
    SERVICE_CODES = {21701, 21702, 21703, 21704, 21705, 21706, 21707, 21709, 21710, 21711, 21712, 21714, 21606}

    def _post(self, data: dict) -> httpx.Response:
        return self.http.post(f"/2010-04-01/Accounts/{self.cfg.twilio_account_sid}/Messages.json", data=data)

    def send(self, to: str, body: str) -> str:
        data = {"To": to, "Body": body}
        if self.cfg.twilio_messaging_service_sid:
            data["MessagingServiceSid"] = self.cfg.twilio_messaging_service_sid
        else:
            data["From"] = self.cfg.twilio_from_number
        r = self._post(data)
        if r.status_code >= 400 and "MessagingServiceSid" in data and self.cfg.twilio_from_number \
                and twilio_error(r)[0] in self.SERVICE_CODES:
            first = twilio_error(r)
            data.pop("MessagingServiceSid")
            data["From"] = self.cfg.twilio_from_number
            r = self._post(data)
            if r.status_code < 400:
                return r.json()["sid"]
            raise TwilioError(*twilio_error(r), extra=f"(Messaging Service first: {first[0]} {first[1]})")
        if r.status_code >= 400:
            raise TwilioError(*twilio_error(r))
        return r.json()["sid"]


class TwilioError(RuntimeError):
    HINTS = {21610: "this phone texted STOP: text START to (717) 899-9707 to turn texts back on",
             21211: "the To phone number isn't valid", 21614: "the To number can't get texts (landline?)",
             21408: "texting this country isn't enabled in Twilio", 21617: "the text was too long",
             21703: "TWILIO_MESSAGING_SERVICE_SID in Render isn't right (copy the MG... SID again)",
             21704: "the Messaging Service has no phone number: add (717) 899-9707 to its Sender Pool",
             21606: "the From number isn't a number on this Twilio account",
             20003: "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN don't match"}

    def __init__(self, code: int, message: str, extra: str = ""):
        self.code = code
        hint = self.HINTS.get(code, "")
        super().__init__(f"Twilio {code or ''}: {message}" + (f" — {hint}" if hint else "") + (f" {extra}" if extra else ""))


def twilio_error(r: httpx.Response) -> tuple[int, str]:
    try:
        j = r.json()
        return int(j.get("code") or 0), str(j.get("message") or r.text)[:300]
    except Exception:  # noqa: BLE001
        return 0, f"HTTP {r.status_code}: {r.text[:300]}"


def twilio_signature_ok(auth_token: str, url: str, params: dict[str, str], signature: str) -> bool:
    """Twilio request validation: HMAC-SHA1 of URL + sorted POST params."""
    s = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), s.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature or "")


# Postmark's ErrorCode (in the JSON of a 4xx answer) in plain words, with the fix (Dec 16).
# https://postmarkapp.com/developer/api/overview#error-codes
POSTMARK_CODES = {
    10: "Postmark didn't accept Jimmy's server token. Check POSTMARK_SERVER_TOKEN in Render.",
    300: ("Postmark says the email is invalid: usually the From address (JIMMY_EMAIL_FROM) isn't a verified "
          "sender or domain in Postmark, or the To address isn't a real email."),
    400: ("The From address isn't a sender Postmark knows. In Postmark, add and verify jimmy@glensideauto.com "
          "(Sender Signatures) or verify the glensideauto.com domain."),
    401: ("The From address's sender signature isn't confirmed yet in Postmark. Click the link in Postmark's "
          "confirmation email, or verify the glensideauto.com domain."),
    406: ("Postmark has turned this address off (it bounced before or marked an email as spam). In Postmark, "
          "open Suppressions (or Activity), find the address and reactivate it, then resend."),
    412: ("Postmark's account is still pending approval, so it only sends to addresses on the sender's own "
          "domain (@glensideauto.com). Ask Postmark to approve the account (Account > Request approval)."),
    413: "Postmark hasn't approved this account to send yet. Ask Postmark to approve it.",
}


class PostmarkError(httpx.HTTPStatusError):
    """Postmark refused an email. str() is Postmark's reason in plain words, with its ErrorCode."""

    def __init__(self, r: httpx.Response):
        try:
            data = r.json()
        except ValueError:
            data = {}
        self.code = int(data.get("ErrorCode") or 0) if str(data.get("ErrorCode") or "0").isdigit() else 0
        self.postmark_message = str(data.get("Message") or r.text or "")[:300]
        plain = POSTMARK_CODES.get(self.code, "")
        words = (f"{plain} (Postmark {r.status_code}, ErrorCode {self.code}: {self.postmark_message})" if plain
                 else f"Postmark refused it ({r.status_code}, ErrorCode {self.code}): {self.postmark_message}")
        super().__init__(words, request=r.request, response=r)

    @property
    def recipient(self) -> bool:
        """About this one address (not Jimmy's Postmark setup)."""
        return self.code == 406 or (self.code == 300 and "from" not in self.postmark_message.lower())


class PostmarkEmail:
    def __init__(self, cfg: Config, client: httpx.Client | None = None):
        self.cfg = cfg
        self.http = client or httpx.Client(
            base_url="https://api.postmarkapp.com",
            headers={"X-Postmark-Server-Token": cfg.postmark_token, "Accept": "application/json"},
            timeout=30,
        )

    def send(self, to: str, subject: str, body: str, html: str = "", attachments: list[dict] | None = None) -> str:
        msg = {"From": self.cfg.email_from, "To": to, "Subject": subject, "TextBody": body, "MessageStream": "outbound"}
        if html:
            msg["HtmlBody"] = html
        if attachments:
            msg["Attachments"] = [{"Name": a["Name"], "ContentType": a.get("ContentType", "application/octet-stream"),
                                   "Content": base64.b64encode(a["Content"]).decode()
                                   if isinstance(a["Content"], bytes) else a["Content"]} for a in attachments]
        r = self.http.post("/email", json=msg)
        if 400 <= r.status_code < 500:
            raise PostmarkError(r)
        r.raise_for_status()
        return r.json().get("MessageID", "")


class SendCapReached(Exception):
    pass


class SendFailed(RuntimeError):
    """A message the provider (Twilio / Postmark) didn't take."""


def why_blocked(ob: Any, first: str, channel: str = "email") -> str:
    """A plain sentence for the person who pressed the button: why Outbox.send() returned False."""
    what = "texts" if channel == "sms" else "emails"
    return {
        "test mode: no test email": (f"Jimmy is in test mode, so {what} to staff and vendors go to the test email "
                                     f"instead of to {first}, and no test email is set. On Settings > Texting & consent > "
                                     "Test mode and pilot list, add a test email, or turn test mode off and check "
                                     f"{first} on the pilot list."),
        "test mode: no test phone": (f"Jimmy is in test mode, so {what} to staff and vendors go to the test phone "
                                     f"instead of to {first}, and no test phone is set. On Settings > Texting & consent > "
                                     "Test mode and pilot list, add a test phone, or turn test mode off and check "
                                     f"{first} on the pilot list."),
        "not on pilot list": (f"{first} isn't on the pilot list. Check them on Settings > Texting & consent > "
                              "Test mode and pilot list."),
        "no address": f"Jimmy has no address for {first}.",
        "opted out": f"{first} texted STOP, so Jimmy can't text them.",
        "test phone opted out": "The test phone texted STOP, so test texts can't go out.",
        "read-only mode": "Jimmy is in read-only mode, so it sends nothing yet.",
    }.get(getattr(ob, "last_block", ""), "Jimmy didn't send it.")


class RecipientRejected(SendFailed):
    """The provider refused this one recipient (bad number, landline, texted STOP, bad email).
    The rest of the run carries on: one bad number must not stop everyone else's texts."""


# Twilio codes that are about the To number, not about Jimmy's account or Twilio being down
RECIPIENT_CODES = {21211, 21217, 21265, 21401, 21407, 21408, 21610, 21612, 21614, 30003, 30004, 30005, 30006}


def _recipient_problem(channel: str, e: Exception) -> bool:
    if channel == "sms":
        return isinstance(e, TwilioError) and e.code in RECIPIENT_CODES
    # Postmark answers 422 for a bad or inactive (bounced / spam-complaint) address, but also for
    # account problems (pending approval, unverified sender) that are not about this one address
    if isinstance(e, PostmarkError):
        return e.recipient
    return isinstance(e, httpx.HTTPStatusError) and e.response is not None and e.response.status_code == 422


class Outbox:
    def __init__(self, cfg: Config, db: DB, sms: SmsSender, email: EmailSender, kintone: Any | None = None):
        self.cfg, self.db, self.sms, self.email, self.kintone = cfg, db, sms, email, kintone
        self.count = 0
        self.clock = utcnow
        self.last_block = ""  # why the last send() returned False (see why_blocked)

    def _allowed(self, addr: str) -> bool:
        if not self.cfg.allow_list:
            return True
        a = norm_phone(addr) or addr.lower()
        return any((norm_phone(x) or x.lower()) == a for x in self.cfg.allow_list)

    def send(
        self,
        *,
        person: str,
        channel: str,
        to: str,
        body: str,
        subject: str = "Glenside Auto Sales",
        car_ids: list[str] | None = None,
        step_ids: list[str] | None = None,
        kind: str = "",
        count_toward_cap: bool = True,
        html: str = "",
        attachments: list[dict] | None = None,
    ) -> bool:
        """Send one message. Returns False if it was blocked (opt-out, allow-list, read-only);
        self.last_block then says why (why_blocked turns it into a sentence)."""
        self.last_block = ""
        if self.cfg.read_only and kind != "alert":  # health alerts to Marc still go out (Dec 18 outage)
            self.last_block = "read-only mode"
            # JIMMY_READ_ONLY=1: keep it in the History log, send nothing, mark nothing as sent.
            self.db.add_message(
                ts=self.clock(), direction="out", channel=channel, person=person, intended_to=to, actual_to="",
                from_addr="jimmy", subject=subject if channel == "email" else None, body=body,
                status="held (read-only)", provider_id="", car_ids=car_ids or [], step_ids=step_ids or [],
            )
            self.db.log("message_held", person=person, channel=channel, to=to, body=body, kind=kind,
                        car_ids=car_ids or [], step_ids=step_ids or [], reason="read-only mode")
            return False
        if count_toward_cap and self.count >= self.cfg.max_messages_per_run:
            raise SendCapReached(f"over {self.cfg.max_messages_per_run} messages in one run")
        state = self.db.contact(person)
        if channel == "sms" and (state.get("opted_out") or self._phone_opted_out(to)):
            self.last_block = "opted out"
            self.db.log("message_blocked", person=person, channel=channel, reason="opted out", body=body)
            return False
        actual = to
        out_body = body
        if self.cfg.test_mode:
            actual = self.cfg.test_phone if channel == "sms" else (self.cfg.test_email or self.cfg.alert_email)
            out_body = f"[TEST to {person}] {body}" if channel == "sms" else body
            subject = f"[TEST to {person} <{to}>] {subject}"
            # so Marc's reply is read as coming from this person
            self.db.put("test_last_recipient", person)
        if not actual:
            # In test mode the message goes to the test phone/email instead of the person, so a missing
            # JIMMY_TEST_PHONE / JIMMY_TEST_EMAIL (Render) blocks it even when the person has an address (Dec 16).
            self.last_block = ("test mode: no test " + ("phone" if channel == "sms" else "email")) if self.cfg.test_mode \
                else "no address"
            self.db.log("message_blocked", person=person, channel=channel, reason=self.last_block, to=to, body=body)
            return False
        if channel == "sms" and self.cfg.test_mode and self._phone_opted_out(actual):
            self.last_block = "test phone opted out"
            self.db.log("message_blocked", person=person, channel=channel, reason="test phone opted out", body=body)
            return False
        if not self.cfg.test_mode and not self._allowed(actual):
            self.last_block = "not on pilot list"
            self.db.log("message_blocked", person=person, channel=channel, reason="not on pilot list", to=to, body=body)
            return False
        status, err, rejected = "sent", "", False
        try:
            if channel == "sms":
                pid = self.sms.send(actual, out_body)
            else:
                extra = {k: v for k, v in (("html", html), ("attachments", attachments)) if v}
                pid = self.email.send(actual, subject, out_body, **extra)
        except Exception as e:  # noqa: BLE001
            pid, status, err = "", "failed", str(e)[:600]
            rejected = _recipient_problem(channel, e)
            if channel == "sms" and isinstance(e, TwilioError) and e.code == 21610:
                # this phone texted STOP to Twilio: remember it so Jimmy stops trying
                self.db.set_contact(norm_phone(actual) or actual, opted_out=1)
                if not self.cfg.test_mode:
                    self.db.set_contact(person, opted_out=1)
                self.db.log("opt_out", person=person, from_addr=actual, reason="Twilio 21610 (texted STOP)")
        if count_toward_cap:
            self.count += 1
        now = self.clock()
        self.db.add_message(
            ts=now, direction="out", channel=channel, person=person, intended_to=to, actual_to=actual,
            from_addr="jimmy", subject=subject if channel == "email" else None, body=out_body,
            status=status, provider_id=pid, car_ids=car_ids or [], step_ids=step_ids or [],
        )
        self.db.log("message_sent" if status == "sent" else "message_failed", person=person, channel=channel,
                    to=to, actual_to=actual, body=out_body, kind=kind, car_ids=car_ids or [],
                    step_ids=step_ids or [], provider_id=pid, status=status, **({"error": err} if err else {}))
        self.db.set_contact(person, last_out_ts=now)
        if self.kintone is not None:
            try:
                self.kintone.add_message_log({
                    "date_time": now, "direction": "Sent", "phone": to, "person": person,
                    "car": ",".join(car_ids or []), "step_type": kind, "message_text": out_body,
                })
            except Exception as e:  # noqa: BLE001
                self.db.log("kintone_error", where="message_log", error=str(e))
        if status != "sent":
            raise (RecipientRejected if rejected else SendFailed)(err or status)
        return True

    def _phone_opted_out(self, addr: str) -> bool:
        """STOP is also kept by phone number (engine.handle_inbound), so a STOP from a number
        that isn't on the lists yet, or that moves to another person, still counts."""
        ph = norm_phone(addr)
        return bool(ph) and bool(self.db.contact(ph).get("opted_out"))
