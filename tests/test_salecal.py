"""Holiday sale days (Marc, Dec 21: auction Tue 12/22 and Tue 12/29 instead of Fridays)."""
from datetime import date

from jimmy import salecal as S


def test_holiday_weeks_move_to_tuesday():
    assert S.sale_for(date(2026, 12, 17)) == date(2026, 12, 18)  # normal Friday, Thursday cutoff
    assert S.sale_for(date(2026, 12, 18)) == date(2026, 12, 22)
    assert S.sale_for(date(2026, 12, 21)) == date(2026, 12, 22)  # Monday is the cutoff
    assert S.sale_for(date(2026, 12, 22)) == date(2026, 12, 29)
    assert S.sale_for(date(2026, 12, 28)) == date(2026, 12, 29)
    assert S.sale_for(date(2026, 12, 29)) == date(2027, 1, 8)
    assert S.sale_for(date(2027, 1, 5)) == date(2027, 1, 8)


def test_cutoffs():
    assert S.cutoff_for(date(2026, 12, 18)) == date(2026, 12, 17)
    assert S.cutoff_for(date(2026, 12, 22)) == date(2026, 12, 21)
    assert S.cutoff_for(date(2026, 12, 25)) == date(2026, 12, 21)  # a car still set to the Friday
    assert S.cutoff_for(date(2026, 12, 29)) == date(2026, 12, 28)


def test_targets():
    assert S.effective(date(2026, 12, 25)) == date(2026, 12, 22)
    assert S.effective(date(2027, 1, 1)) == date(2026, 12, 29)
    assert S.bad_target(date(2026, 12, 22)) == ""
    assert S.bad_target(date(2027, 1, 8)) == ""
    assert "Tue 12/22" in S.bad_target(date(2026, 12, 25))
    assert S.bad_target(date(2027, 1, 5))  # a plain Tuesday


def test_parse():
    mv, err = S.parse("12/25/2026 = 12/22/2026\n2027-01-01 = 2026-12-29\n")
    assert not err and mv == S.DEFAULT_MOVES
    assert S.parse("12/24/2026 = 12/22/2026")[1]  # not a Friday
    assert S.parse("12/25/2026 = 12/26/2026")[1]  # weekend


def test_moved_sale_runs_the_whole_week(make, clock):
    """Fixture cars are aimed at Fri 12/18. Move that sale to Tue 12/15: Monday is the cutoff day."""
    from jimmy import auction, auctionsheet
    from tests.conftest import texts_to
    DAN = "+17175550206"
    clock.set(2026, 12, 14, 9)
    j = make()
    try:
        S.save(j, {date(2026, 12, 18): date(2026, 12, 15)}, "Marc")
        assert j.friday_for(date(2026, 12, 14)) == date(2026, 12, 15)
        assert j.cutoff_for(date(2026, 12, 18)) == date(2026, 12, 14)
        clock.set(2026, 12, 14, 12, 5)  # Monday noon: the preview list
        j.run()
        snap = j.k.snapshot()
        html = auction.render(j, snap)
        assert "Tue 12/15" in html and "moved from Fri 12/18" in html and "4821" in html
        assert any("auction list" in b for b in texts_to(j, DAN))
        assert any(x["kind"] == "auction_run" for x in j.db.jobs())  # driver moves set up Monday
        sheet = auctionsheet.build(j, snap, date(2026, 12, 15))
        assert "Tue 12/15" in sheet.title
        assert "Monday 12/14 at 8 PM" in auctionsheet.page_body(j, snap, sheet, True)
    finally:
        S.save(j, dict(S.DEFAULT_MOVES), "test")


def test_owner_saves_moved_days(make):
    j = make()
    try:
        msg = S.act(j, {"sale_moves": "12/24/2026 = 12/22/2026"}, "Marc")
        assert msg.startswith("Not saved")
        msg = S.act(j, {"sale_moves": "1/8/2027 = 1/6/2027"}, "Marc")
        assert msg.startswith("Saved") and S.moves(j) == {date(2027, 1, 8): date(2027, 1, 6)}
        assert "Moved sale days" in S.settings_card(j)
    finally:
        S.save(j, dict(S.DEFAULT_MOVES), "test")
