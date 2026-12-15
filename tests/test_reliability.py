"""Audit fixes (Dec 15): one bad number doesn't stop the run, STOP is kept even when the lists
can't be read, Marc's own STOP in test mode, Claude errors don't lose a reply, full DB backup."""
import gzip
import json

from jimmy.backup import run_backup
from jimmy.channels import TwilioError
from tests.conftest import texts_to
from tests.test_core import BODY


class Rejects:
    """Twilio fake: refuses one number, sends the rest."""
    def __init__(self, bad, code=21211):
        self.bad, self.code, self.sent = bad, code, []

    def send(self, to, body):
        if to == self.bad:
            raise TwilioError(self.code, "bad number")
        self.sent.append((to, body))
        return f"SM{len(self.sent)}"


def test_one_bad_number_does_not_stop_the_run(make):
    j = make()
    fake = Rejects(BODY)
    j.out.sms = fake
    r = j.run()
    assert r.errors == [] and not r.halted
    # everyone else still got their texts (the vendor list fixture has several numbers)
    assert len({to for to, _ in fake.sent} - {BODY, "+17175559999"}) >= 4
    assert j.db.events("recipient_rejected")
    assert any("couldn't text" in e["data"]["reason"] for e in j.db.events("health_alert"))


def test_twilio_21610_marks_the_number_opted_out(make):
    j = make()
    j.out.sms = Rejects(BODY, code=21610)
    j.run()
    assert j.db.contact(BODY).get("opted_out")


def test_stop_kept_by_phone_when_lists_are_down(make):
    j = make()
    real = j.k.snapshot

    def down():
        raise RuntimeError("Kintone down")
    j.k.snapshot = down
    assert j.handle_inbound("sms", BODY, "STOP") == []
    j.k.snapshot = real
    j.run()
    assert texts_to(j, BODY) == []


def test_marc_stop_in_test_mode_is_about_his_phone(make):
    j = make(test_mode=True)
    j.run()
    last = j.db.get("test_last_recipient")
    assert last
    j.handle_inbound("sms", "+17175559999", "STOP")
    assert not j.db.contact(last).get("opted_out")
    assert j.db.contact("+17175559999").get("opted_out")


def test_claude_down_sends_reply_to_a_person(make):
    j = make()
    j.run()

    def boom(*a, **k):
        raise RuntimeError("overloaded")
    j.brain.read_reply = boom
    j.handle_inbound("sms", BODY, "the bumper on 4821 will be done thursday")
    assert j.db.events("reply_read_failed")
    assert any("couldn't fully read" in b for _, b in j.sms.sent)


def test_backup_has_jimmy_tables(make, tmp_path):
    j = make()
    j.db.put("consent_test", "x")
    run_backup(j.cfg, j.db, j.k)
    day = next((tmp_path / "backups").iterdir())
    data = json.loads(gzip.decompress((day / "jimmy-db.json.gz").read_bytes()))
    assert "estimates" in data and "kv" in data and "events" not in data
    assert any(r["key"] == "consent_test" for r in data["kv"])
