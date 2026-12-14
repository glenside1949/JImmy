"""Twilio send errors are logged in full, and a Messaging Service problem falls back to the From number."""
import httpx
import pytest

from jimmy.channels import TwilioError, TwilioSms
from jimmy.config import Config


def make(handler, **kw):
    cfg = Config()
    cfg.twilio_account_sid, cfg.twilio_auth_token = "AC1", "tok"
    cfg.twilio_messaging_service_sid, cfg.twilio_from_number = kw.get("mg", "MG1"), kw.get("frm", "+17178999707")
    return TwilioSms(cfg, httpx.Client(base_url="https://api.twilio.com", transport=httpx.MockTransport(handler)))


def test_service_error_falls_back_to_from_number():
    seen = []

    def h(req):
        body = req.content.decode()
        seen.append(body)
        if "MessagingServiceSid" in body:
            return httpx.Response(400, json={"code": 21703, "message": "The Messaging Service Sid MG1 is invalid."})
        return httpx.Response(201, json={"sid": "SM1"})
    assert make(h).send("+16093138042", "hi") == "SM1"
    assert "From=%2B17178999707" in seen[-1]


def test_error_has_code_message_and_hint():
    def h(req):
        return httpx.Response(400, json={"code": 21610, "message": "Attempt to send to unsubscribed recipient"})
    with pytest.raises(TwilioError) as e:
        make(h).send("+16093138042", "hi")
    assert "21610" in str(e.value) and "unsubscribed" in str(e.value) and "START" in str(e.value)


def test_outbox_logs_the_full_error(make):
    j = make()

    class Boom:
        def send(self, to, body):
            raise TwilioError(21610, "Attempt to send to unsubscribed recipient")
    j.out.sms = Boom()
    with pytest.raises(RuntimeError):
        j.out.send(person="Ben Catanese", channel="sms", to="+17175550201", body="x", count_toward_cap=False)
    ev = j.db.events("message_failed")[-1]["data"]
    assert "21610" in ev["error"] and "START" in ev["error"]
