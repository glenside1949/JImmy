import json
from datetime import date
from types import SimpleNamespace

import httpx

from jimmy.brain import ClaudeBrain
from jimmy.channels import twilio_signature_ok
from jimmy.config import Config
from jimmy.kintone import RealKintone


def test_claude_brain_request_and_invented_ids_rejected():
    calls = {}

    class Msgs:
        def create(self, **kw):
            calls.update(kw)
            out = {"actions": [
                {"action": "new_date", "step_id": "s1", "new_date": "2026-12-18", "reason": "Parts", "location": None,
                 "amount": None, "contact_for": None, "phone": None, "email": None, "note": ""},
                {"action": "done", "step_id": "made-up", "new_date": None, "reason": None, "location": None,
                 "amount": None, "contact_for": None, "phone": None, "email": None, "note": ""}],
                "needs_human": False, "summary": "x"}
            return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(out))])

    client = SimpleNamespace(beta=SimpleNamespace(messages=Msgs()))
    b = ClaudeBrain(client=client)
    r = b.read_reply("Shop", "vendor", "parts late, friday", [{"step_id": "s1", "stock": "4821"}], date(2026, 12, 14))
    assert calls["model"] == "claude-opus-5-5"
    assert calls["output_config"]["format"]["type"] == "json_schema"
    assert r.actions[0].new_date == date(2026, 12, 18)
    assert r.actions[1].step_id is None and r.needs_human  # never trust an invented id


def test_twilio_signature():
    import base64, hashlib, hmac
    url, params = "https://x/twilio/sms", {"Body": "yes", "From": "+1"}
    s = url + "Body" + "yes" + "From" + "+1"
    sig = base64.b64encode(hmac.new(b"tok", s.encode(), hashlib.sha1).digest()).decode()
    assert twilio_signature_ok("tok", url, params, sig)
    assert not twilio_signature_ok("tok", url, params, "bad")


def test_kintone_subtable_update_keeps_every_row_and_sends_revision():
    record = {
        "$id": {"type": "__ID__", "value": "7"},
        "$revision": {"type": "__REVISION__", "value": "12"},
        "stock_number": {"type": "SINGLE_LINE_TEXT", "value": "4821"},
        "vin": {"type": "SINGLE_LINE_TEXT", "value": "1HGCV1F30KA004821"},
        "status": {"type": "DROP_DOWN", "value": "IN STOCK"},
        "recon_steps": {"type": "SUBTABLE", "value": [
            {"id": "101", "value": {"Type": {"type": "DROP_DOWN", "value": "BodyShop"},
                                    "Due": {"type": "DATE", "value": "2026-12-15"}}},
            {"id": "102", "value": {"Type": {"type": "DROP_DOWN", "value": "Detail"},
                                    "Due": {"type": "DATE", "value": ""}}},
        ]},
    }
    puts = []

    def handler(req: httpx.Request):
        if req.url.path == "/k/v1/records.json":
            return httpx.Response(200, json={"records": [record]})
        if req.url.path == "/k/v1/record.json" and req.method == "GET":
            return httpx.Response(200, json={"record": record})
        if req.method == "PUT":
            puts.append(json.loads(req.content))
            return httpx.Response(200, json={"revision": "13"})
        return httpx.Response(404)

    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "5", ""
    cfg.kintone_vendors_app = cfg.kintone_team_app = ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://k.example", transport=httpx.MockTransport(handler)))
    snap = k.snapshot()
    assert [s.type for s in snap.cars[0].steps] == ["BodyShop", "Detail"]
    k.update_step("7:101", {"due": date(2026, 12, 18)})
    body = puts[0]
    assert body["revision"] == "12"
    rows = body["record"]["recon_steps"]["value"]
    assert [r["id"] for r in rows] == ["101", "102"]
    assert rows[0]["value"]["Due"]["value"] == "2026-12-18"
