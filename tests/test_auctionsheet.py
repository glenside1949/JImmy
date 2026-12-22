"""Thursday 8 PM auction sheet email (Marc, Dec 13): last week's sheet, recreated."""
from datetime import date

from pypdf import PdfReader
import io

from jimmy import auction, auctionsheet, pulled
from jimmy.models import Person


def _setup(j):
    snap = j.k.snapshot()
    for c in snap.cars:
        c.details = {}
    c1 = snap.car("c1")
    c1.details = {"cr": "4.8", "purchase_price": "13570", "date_we_paid": "2026-12-10", "arb": "1000",
                  "total_recon": "38", "estimates": "755", "principal": "13,570", "title_status": "Yes"}
    c1.miles, c1.source, c1.buyer = 75305, "Northeast PAA", "Kevin"
    j.k.snapshot = lambda: snap  # keep the details on every read
    return snap


def test_columns_order_and_numbers(make, clock):
    clock.set(2026, 12, 17, 20, 5)
    j = make()
    snap = _setup(j)
    sh = auctionsheet.build(j, snap)
    assert sh.sale == date(2026, 12, 18) and sh.filename == "12-18-26 Auction Sheet.pdf"
    assert [lbl for _k, lbl in auctionsheet.COLUMNS][:3] == ["Run #", "DAYS", "IN STOCK"]
    stocks = [r["stock"] for r in sh.rows]
    r = next(r for r in sh.rows if r["_car"] == "c1")
    assert r["days"] == "14" and r["in_stock"] == "12/04/2026" and r["cr"] == "4.8"
    assert r["paid"] == "$13,570" and r["date_paid"] == "12/10/2026" and r["arb"] == "$1,000"
    assert r["recon"] == "$38" and r["estimates"] == "$755" and r["principal"] == "$13,570"
    assert r["floor"] == "$13,363"  # 13,570 - 1,000 + 38 + 755
    assert r["title"] == "YES" and r["make"] == "HONDA" and r["source"] == "NORTHEAST PAA" and r["sold"] == ""
    assert all(x["run"] == "" for x in sh.rows)  # no Run # in Kintone: never a made-up one (test_runnum.py)


def test_same_cars_as_the_auction_list_and_makes_grouped(make, clock):
    clock.set(2026, 12, 17, 20)
    j = make()
    snap = _setup(j)
    sale = date(2026, 12, 18)
    later = snap.cars[1]
    later.target_sale = date(2026, 12, 25)
    none = snap.cars[2]
    none.target_sale = None
    ids = [c.id for c in auctionsheet.cars_for(snap, sale)]
    assert later.id not in ids and none.id not in ids  # no Target Run Date: not on this sale
    missed = snap.cars[3]
    missed.target_sale = date(2026, 12, 11)
    ids = [c.id for c in auctionsheet.cars_for(snap, sale)]
    assert missed.id not in ids and ids
    assert sorted(ids) == sorted(c.id for c in auction.cars_for(snap, sale))
    none.target_sale = sale
    snap.cars[0].make, snap.cars[2].make = "Volkswagen", "Chevy"
    makes = [auctionsheet._make(c.make) for c in auctionsheet.cars_for(snap, sale)]
    order = [m for m in auctionsheet.MAKE_ORDER if m in makes]
    assert [m for m in dict.fromkeys(makes) if m in order] == order


def test_finds_fields_by_kintone_name_and_owner_pick_wins(make):
    j = make()
    snap = _setup(j)
    for c in snap.cars:
        c.details = {}

    class Raw:
        codes = ["Text_3", "Number_7", "Number_8", "Date_2", "Drop_down_1", "floored_date"]

        def labels(self):
            return {"Text_3": "CR", "Number_7": "PAID", "Number_8": "Principal", "Date_2": "Date We Paid",
                    "Drop_down_1": "Title", "floored_date": "Floored Date"}
    j.kintone_raw = Raw()
    codes = auctionsheet.field_codes(j, snap)
    assert codes["cr"] == "Text_3" and codes["paid"] == "Number_7" and codes["date_paid"] == "Date_2"
    assert codes["principal"] == "Number_8" and codes["title"] == "Drop_down_1"
    j.db.put(auctionsheet.KEY_FIELD + "paid", "Number_8")
    assert auctionsheet.field_codes(j, snap)["paid"] == "Number_8"


def test_falls_back_to_jimmys_recon_numbers(make):
    j = make()
    snap = _setup(j)
    sh = auctionsheet.build(j, snap, date(2026, 12, 18))
    c1 = next(r for r in sh.rows if r["_car"] == "c1")
    assert c1["recon"] == "$38"  # Inventory field wins when there is one
    for c in snap.cars:
        c.details = {}
    sh = auctionsheet.build(j, snap, date(2026, 12, 18))
    c1 = next(r for r in sh.rows if r["_car"] == "c1")
    assert c1["estimates"] == "$900"  # its open body shop step's estimate


def test_pdf_has_every_car(make):
    j = make()
    snap = _setup(j)
    sh = auctionsheet.build(j, snap, date(2026, 12, 18))
    data = auctionsheet.pdf(sh, j.cfg)
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
    assert "Run" in text and "Sold" in text and "Floor" in text
    for r in sh.rows:
        assert r["stock"] in text


def test_thursday_8pm_email_once_to_owners_with_pdf(make, clock):
    j = make(test_mode=True)  # owners chose the list: test mode doesn't reroute it
    _setup(j)
    owners = [p.email for p in j.k.snapshot().team if p.role == "Owner" and p.email]
    clock.set(2026, 12, 17, 19, 45)
    assert auctionsheet.tick(j) == 0
    clock.set(2026, 12, 17, 20, 0)
    n = auctionsheet.tick(j)
    assert n == len(owners) and n > 0
    assert auctionsheet.tick(j) == 0  # once per sale
    i = next(i for i, (to, subj, _b) in enumerate(j.email.sent) if "Auction sheet" in subj)
    to, subj, body = j.email.sent[i]
    assert subj.startswith("Auction sheet for Fri 12/18/2026") and to in owners
    ex = j.email.extras[i]
    assert ex["attachments"][0]["Name"] == "12-18-26 Auction Sheet.pdf"
    assert ex["attachments"][0]["Content"][:4] == b"%PDF" and "<table" in ex["html"]


def test_not_on_other_days_and_custom_list(make, clock):
    j = make()
    _setup(j)
    clock.set(2026, 12, 16, 20, 30)  # Wednesday
    assert auctionsheet.tick(j) == 0
    assert "Not saved" in auctionsheet.save_recipients(j, "bad-address", "Marc")
    auctionsheet.save_recipients(j, "a@example.com; b@example.com", "Marc")
    clock.set(2026, 12, 17, 21)
    assert auctionsheet.tick(j) == 2
    assert {to for to, s, _ in j.email.sent if "Auction sheet" in s} == {"a@example.com", "b@example.com"}


def test_read_only_sends_unless_owner_said_wait(make, clock):
    j = make()
    _setup(j)
    j.cfg.read_only = True
    clock.set(2026, 12, 17, 20)
    j.db.put(auctionsheet.KEY_READ_ONLY, "0")
    assert auctionsheet.tick(j) == 0
    j.db.put(auctionsheet.KEY_READ_ONLY, "1")
    assert auctionsheet.tick(j) > 0  # allowed later the same night: still goes out


def test_holiday_tuesday_sale_matches_the_auction_list_through_sale_day(make, clock):
    j = make()
    snap = _setup(j)
    for c in snap.cars:
        c.target_sale = None
    snap.cars[0].target_sale = date(2026, 12, 22)
    snap.cars[1].target_sale = date(2026, 12, 25)  # still on the moved Friday
    snap.cars[2].target_sale = date(2026, 12, 29)
    want = {snap.cars[0].id, snap.cars[1].id}
    for day, hour in ((21, 20), (22, 9)):  # cutoff night, then sale day itself
        clock.set(2026, 12, day, hour)
        sh = auctionsheet.build(j, snap)
        assert sh.sale == auction.sale_for(j) == date(2026, 12, 22)
        assert {r["_car"] for r in sh.rows} == want == {c.id for c in auction.cars_for(snap, sh.sale)}
    clock.set(2026, 12, 23, 9)
    assert auctionsheet.sale_for(j) == auction.sale_for(j) == date(2026, 12, 29)


def test_pulled_car_stays_on_the_sheet_marked_pulled(make, clock):
    clock.set(2026, 12, 17, 20)
    j = make()
    snap = _setup(j)
    sale = date(2026, 12, 18)
    before = len(auctionsheet.build(j, snap, sale).rows)
    pulled.pull(j, snap, snap.car("c1"), sale, "Title or paperwork", "", "Sam Manager", "by hand", tell=False)
    sh = auctionsheet.build(j, snap, sale)
    r = next(r for r in sh.rows if r["_car"] == "c1")
    assert len(sh.rows) == before and r["sold"] == "PULLED"
    assert "(1 PULLED from this run)" in auctionsheet.summary(sh)
    assert "PULLED: Title or paperwork" in auctionsheet.html_table(sh)
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(auctionsheet.pdf(sh, j.cfg))).pages)
    assert "PULLED" in text


def test_pdf_is_landscape_with_the_header_on_every_page(make):
    j = make()
    sh = auctionsheet.build(j, _setup(j), date(2026, 12, 18))
    sh.rows = [dict(sh.rows[0], run=str(i), stock=f"S{i:04d}") for i in range(1, 51)]
    pages = PdfReader(io.BytesIO(auctionsheet.pdf(sh, j.cfg))).pages
    assert len(pages) == 3  # 22 cars on the first page, like Marc's printout
    for p in pages:
        assert p.mediabox.width > p.mediabox.height
        text = p.extract_text()
        assert "Run #" in text and "MODEL & TRIM" in text and "Sold Price" in text
        assert "Date We Paid" not in text
    assert "S0022" in pages[0].extract_text() and "S0023" not in pages[0].extract_text()
