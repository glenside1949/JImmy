"""Morning text time per person (Marc, Dec 21): 8 AM default, Ben at 7."""
from jimmy import teamtexts as TT



def page_texts(j, suffix):
    return [b for to, b in j.sms.sent if to.endswith(suffix) and "on your list" in b]


def test_default_is_8_and_picked_hour_replaces_first_text(make):
    j = make(team_batching=True)
    snap = j.k.snapshot()
    ben, sam = snap.person("Ben Catanese"), snap.person("Sam Manager")
    marc = snap.person("Marc Rubino")
    assert TT.digest_hours(j, sam, 0)[0] == 8
    assert "now goes at 7 AM" in TT.set_morning(j, ben, marc, "7")
    assert TT.digest_hours(j, ben, 0) == [7, 16]
    assert TT.set_morning(j, ben, marc, "7").startswith("Nothing changed")
    assert "Pick a time" in TT.set_morning(j, ben, marc, "5")
    assert "default" in TT.set_morning(j, ben, marc, "")
    assert TT.digest_hours(j, ben, 0) == [8, 16]
    TT.set_morning(j, ben, marc, "10")
    assert TT.digest_hours(j, ben, 0) == [10, 16]
    assert j.db.events("morning_time_edit")
    vendor = snap.person("Sample Body Shop")
    assert "Only Glenside team" in TT.set_morning(j, vendor, marc, "7")


def test_picked_7am_text_goes_at_7_and_only_to_them(make, clock):
    # Sam stands in for Ben here: Sam has items on his list in the sample data
    j = make(team_batching=True)
    snap = j.k.snapshot()
    TT.set_morning(j, snap.person("Sam Manager"), snap.person("Marc Rubino"), "7")
    clock.set(2026, 12, 14, 7, 5)  # Monday 7:05 AM
    j.run()
    sam = page_texts(j, "0203")
    assert len(sam) == 1 and "/t/" in sam[0]
    assert [to for to, _ in j.sms.sent if not to.endswith("0203")] == []  # nobody else, no vendors
    assert len(j.sms.sent) == 1  # nothing else to Sam before 8 either
    clock.set(2026, 12, 14, 8, 5)
    j.run()
    assert len(page_texts(j, "0203")) == 1  # no second morning text at 8
    assert page_texts(j, "0204") or page_texts(j, "0205") or page_texts(j, "0201")  # others still get theirs at 8
    for h in (9, 10, 11, 12, 13, 14, 15, 16):
        clock.set(2026, 12, 14, h, 5)
        j.run()
    assert all("new item" in b for b in page_texts(j, "0203")[1:])


def test_no_early_text_on_weekends(make, clock):
    j = make(team_batching=True)
    snap = j.k.snapshot()
    TT.set_morning(j, snap.person("Ben Catanese"), snap.person("Marc Rubino"), "7")
    clock.set(2026, 12, 19, 7, 5)  # Saturday
    j.run()
    assert j.sms.sent == []


def test_people_page_shows_the_picker(make):
    from jimmy import people
    j = make(team_batching=True)
    snap = j.k.snapshot()
    html = people.render(j, snap, snap.person("Marc Rubino"), "/t/x", owner=True)
    assert "Morning text" in html and "Default (8 AM)" in html and "<option value='7'>7 AM" in html
    assert "Morning text" not in people.render(j, snap, None, "/t/x")
