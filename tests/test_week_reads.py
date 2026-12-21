"""Owner week numbers read one week of texts and missed runs from the database, not every
text Jimmy ever sent (nightly tune-up, Dec 19). Counts must not change."""
from datetime import date, datetime, timezone


def test_week_numbers_count_only_that_week(make):
    from jimmy import owner
    j = make()
    utc = timezone.utc
    for ts in (datetime(2026, 12, 6, 23, 59, tzinfo=utc),   # Sunday before: not counted
               datetime(2026, 12, 7, 0, 0, tzinfo=utc),     # Monday 00:00 UTC: counted
               datetime(2026, 12, 10, 15, 0, tzinfo=utc),
               datetime(2026, 12, 13, 23, 59, tzinfo=utc),  # Sunday end: counted
               datetime(2026, 12, 14, 0, 0, tzinfo=utc)):   # next week: not counted
        j.db.add_message(direction="out", person="Pat", channel="sms", body="hi", ts=ts)
    j.db.add_message(direction="in", person="Pat", channel="sms", body="ok", ts=datetime(2026, 12, 9, tzinfo=utc))
    for ts in (datetime(2026, 11, 30, 12, tzinfo=utc), datetime(2026, 12, 8, 12, tzinfo=utc)):
        j.db.log("missed_run", ts=ts)
    snap = j.k.snapshot()
    asked = []
    real = j.db.messages

    def spy(*a, **kw):
        asked.append(kw.get("since"))
        return real(*a, **kw)

    j.db.messages = spy
    w = owner.week_numbers(j, snap, [], date(2026, 12, 7))
    assert w.texts == 3
    assert w.slips == 1
    assert asked == [datetime(2026, 12, 7, tzinfo=utc)]


def test_messages_since_and_person(make):
    j = make()
    utc = timezone.utc
    j.db.add_message(direction="out", person="Pat", channel="sms", body="old", ts=datetime(2026, 1, 1, tzinfo=utc))
    j.db.add_message(direction="out", person="Pat", channel="sms", body="new", ts=datetime(2026, 12, 1, tzinfo=utc))
    j.db.add_message(direction="out", person="Lee", channel="sms", body="lee", ts=datetime(2026, 12, 1, tzinfo=utc))
    got = j.db.messages("out", since=datetime(2026, 6, 1, tzinfo=utc))
    assert [m["body"] for m in got] == ["new", "lee"]
    assert [m["body"] for m in j.db.messages("out", person="Pat")] == ["old", "new"]
