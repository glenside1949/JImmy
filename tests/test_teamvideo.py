"""The one-time training video send to the whole team, Wed Dec 23, 2026 (jimmy/teamvideo.py)."""
import pytest

from jimmy import cover, teamvideo, training
from jimmy import teamtexts as TT


@pytest.fixture
def j(make, monkeypatch):
    monkeypatch.setitem(training.VIDEOS, "drivers", {**training.VIDEOS["team"], "length": "2 min"})
    j = make(team_batching=True)
    j.cfg.public_base_url = "https://jimmy.example.com"
    return j


def got(j, name):
    """Every message with the video that went to this person."""
    return [m for m in j.db.messages("out", person=name) if "/training/process" in m["body"]]


def run(j, clock, day, *hours):
    for h in hours:
        clock.set(2026, 12, day, h, 5)
        j.run()


def test_everyone_on_the_team_gets_it_once_and_vendors_never(j, clock):
    run(j, clock, 22, 8, 16)
    assert not j.db.events("team_video_sent")  # not before the day
    run(j, clock, 23, 6, 7)
    assert not j.db.events("team_video_sent")
    run(j, clock, 23, 8, 9, 11, 14, 16)
    run(j, clock, 24, 8, 9)
    snap = j.k.snapshot()
    for p in snap.team:
        assert len(got(j, p.name)) == 1, p.name
    assert not any(got(j, v.name) for v in snap.vendors)
    sent = {e["person"]: e for e in j.db.events("team_video_sent")}
    assert set(sent) == {p.name for p in snap.team}
    # nobody got it as a second text on top of their list text
    for p in snap.team:
        morning = [m["body"] for m in j.db.messages("out", person=p.name) if m["body"].startswith("Jimmy at Glenside")
                   and ("on your list today" in m["body"] or "good morning" in m["body"]) and m["ts"].day == 23]
        assert len(morning) == 1, (p.name, morning)


def test_drivers_get_both_links_in_one_text(j, clock):
    run(j, clock, 23, 8)
    dan = got(j, "Dan Driver")
    assert len(dan) == 1
    b = dan[0]["body"]
    assert b.index("/training/drivers?w=") < b.index("/training/process?w=")
    assert b.isascii()  # one odd character makes a text cost three times as much
    assert "/training/drivers" not in got(j, "Sam Manager")[0]["body"]


def test_driver_waits_until_the_drivers_video_is_live(j, clock, monkeypatch):
    monkeypatch.delitem(training.VIDEOS, "drivers")
    run(j, clock, 23, 8)
    assert not got(j, "Dan Driver") and got(j, "Sam Manager")


def test_picked_hour_stop_and_out_today(j, clock):
    snap = j.k.snapshot()
    marc = snap.person("Marc Rubino")
    TT.set_morning(j, snap.person("Ben Catanese"), marc, "7")
    j.db.set_contact("Sam Manager", opted_out=1)
    run(j, clock, 23, 7)
    assert got(j, "Ben Catanese") and len(j.db.events("team_video_sent")) == 1
    run(j, clock, 23, 8)
    assert [e["channel"] for e in got(j, "Sam Manager")] == ["email"]  # texted STOP: by email


def test_someone_out_today_gets_it_when_back(j, clock, monkeypatch):
    real = cover.stand_in
    monkeypatch.setattr(cover, "stand_in", lambda j, name, day=None: "Sam Manager" if name == "Joey Parts" and
                        j.today().day == 23 else real(j, name, day))
    run(j, clock, 23, 8, 9)
    assert not got(j, "Joey Parts")
    run(j, clock, 24, 8)
    assert len(got(j, "Joey Parts")) == 1


def test_read_only_sends_nothing_and_marks_nothing(j, clock):
    j.db.put("setting:read_only", "1")
    j.cfg.read_only = True
    run(j, clock, 23, 8)
    assert not j.db.events("team_video_sent") and not j.sms.sent
