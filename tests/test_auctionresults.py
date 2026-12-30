"""The auction results email (Marc, Dec 22), checked against his own spreadsheet of the 12/22 sale."""
import io
from datetime import date

import openpyxl
import pytest

from jimmy import auctionresults as ar
from jimmy.models import IN_STOCK, PENDING, SOLD, Car

SALE = date(2026, 12, 22)
# Marc's 12 rows: Days, Run #, model, stock, PURCHASE PRICE, Total Recon, Estimates, Sold Price, Floor, Estimated Profit, PAAR
ROWS = [
    (19, "", "TRAX LT", "318251", 5890, 37.5, 355, 6300, 6282.5, 17.5, -972),
    (15, "6", "TRAVERSE LS", "229396", 2360, 3522.26, 355, 6800, 6237.26, 562.74, 3058),
    (5, "7", "TRAVERSE", "270484", 11570, 37.5, 755, 13000, 12362.5, 637.5, 48),
    (55, "8", "COLORADO 4WD ZR2", "129066", 19540, 1087.5, 355, 21200, 20982.5, 217.5, 278),
    (14, "9", "SILVERADO 1500 LT", "147549", 20425, 836.5, 355, 22400, 21616.5, 783.5, 593),
    (14, "13", "HORNET R/T", "A21645", 12860, 286.6, 555, 14000, 13701.6, 298.4, -242),
    (15, "15", "RAM 1500 SLT", "159525", 4913, 1937.5, 355, 9100, 7205.5, 1894.5, 2805),
    (4, "16", "TOWN & COUNTRY TOURING", "254955", 4435, 37.5, 355, 8700, 4827.5, 3872.5, 2883),
    (4, "17", "CHEROKEE SPORT", "150915", 4435, 37.5, 355, 6900, 4827.5, 2072.5, 1083),
    (231, "27", "ESCAPE SE", "A98079", 6865, 3556.9, 355, 8300, 10776.9, -2476.9, 53),
    (5, "28", "BRONCO SPORT BASE", "D04279", 10120, 0, 355, 13400, 10475, 2925, 1898),
    (5, "32", "HR-V EX", "712735", 9920, 37.5, 1155, 14000, 11112.5, 2887.5, 2698)]
LABELS = {"days_in_stock": "Days", "run": "Run #", "PURCHASEPRICE": "PURCHASE PRICE", "Recon": "Total Recon", "Estimates": "Estimates",
          "Floor": "Floor", "SoldPrice": "Sold Price", "Drop_down_0": "Sold To", "Text_6": "Sold To Dealership", "PAAR": "PAAR",
          "ns": "N/S", "mmr": "MMR", "Date_7": "MMR Date", "run_date": "RUN DATE", "Drop_down_3": "PURCHASE TYPE"}


@pytest.fixture(autouse=True)
def _first_sale(monkeypatch):
    monkeypatch.setattr(ar, "FIRST_SALE", ar.FIRST_SALE)  # on() moves it back to Marc's sale; put it back after


class Raw:
    codes, form_codes, sample, used, form_types = sorted(LABELS), sorted(LABELS), {}, {}, {}

    def labels(self):
        return LABELS


def kintone(j):
    """The Kintone store under Jimmy's lean wrapper (production always wraps it; JIMMY_TEST_LEAN=1 does too)."""
    return getattr(j.k, "inner", j.k)


def setup(j):
    kintone(j).cars = []
    for i, (days, run, model, stock, paid, recon, est, sold, floor, _p, paar) in enumerate(ROWS):
        kintone(j).cars.append(Car(id=f"s{i}", stock=stock, vin=f"VIN{stock:0>14}", model=model, status=SOLD, sold_date=SALE, target_sale=SALE, details={
            "days_in_stock": str(days), "run": run, "PURCHASEPRICE": str(paid), "Recon": str(recon), "Estimates": str(est), "Floor": str(floor),
            "SoldPrice": str(sold), "Drop_down_0": "Manheim", "Text_6": "SOME DEALER", "PAAR": str(paar), "mmr": "5000", "run_date": "2026-12-22"}))
    j.kintone_raw = Raw()


def stay(j, cid, **over):
    c = Car(id=cid, stock=cid.upper(), vin=f"V{cid}", model="ACCORD", status=IN_STOCK, target_sale=SALE, details={"PURCHASEPRICE": "9000"})
    for k, v in over.items():
        setattr(c, k, v)
    kintone(j).cars.append(c)
    return c


def on(j, to="owner@example.com"):
    ar.FIRST_SALE = SALE
    j.db.put(ar.KEY_ON, "1")
    j.db.put(ar.KEY_TO, to)


def mails(j):
    return [e for e in j.db.events("auction_results_sent")]


def test_matches_marcs_spreadsheet_to_the_cent(make, clock):
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    res = ar.build(j, j.k.snapshot(), SALE)
    assert [(r["days"], r["run"], r["model"], r["stock"], r["paid"], r["recon"], r["estimates"], r["sold"], r["floor"], r["profit"], r["paar"])
            for r in res.sold] == [tuple(x) for x in ROWS]
    assert (res.top("profit"), res.top("paar"), res.top("estimates")) == (13692.24, 14183, 471.67)
    assert round(res.top("recon"), 1) == 951.2 and round(res.top("days"), 1) == 32.2
    assert res.complete and not res.floors and res.sold[0]["sold_to"] == "Manheim"
    wb = openpyxl.load_workbook(io.BytesIO(ar.xlsx(res)))
    ws = wb.worksheets[0]
    assert [c.value for c in ws[2]] == [lbl for _k, lbl, _ in ar.COLUMNS]
    assert ws["W1"].value == "=SUM(W3:W14)" and ws["M1"].value == "=AVERAGE(M3:M14)" and ws["X14"].value == 2698
    saved = openpyxl.load_workbook(io.BytesIO(ar.xlsx(res)), data_only=True).worksheets[0]
    assert saved["W1"].value == 13692.24 and saved["X1"].value == 14183  # a phone preview shows the totals
    assert "$6,283" in ar.html_table(res)  # 6,282.50 the way Excel shows it
    assert "$13,692" in ar.html_table(res) and "-$2,477" in ar.html_table(res)


def test_every_kind_of_result(make, clock):
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    stay(j, "wait")
    stay(j, "pend", status=PENDING)
    stay(j, "ns", details={"ns": "2026-12-22"})
    stay(j, "oldns", details={"ns": "2026-12-18"})  # last week's no-sale isn't this sale's result
    stay(j, "early", status=SOLD, sold_date=date(2026, 12, 19))
    stay(j, "retail", status=SOLD, sold_date=SALE, target_sale=None)  # never on this run
    stay(j, "noprice", status=SOLD, sold_date=SALE)
    stay(j, "void", status="VOIDED", sold_date=SALE)
    moved = stay(j, "moved")
    ar.keep_run(j, j.k.snapshot(), SALE)
    moved.target_sale = date(2026, 12, 29)
    res = ar.build(j, j.k.snapshot(), SALE)
    assert {w["id"] for w in res.waiting} == {"wait", "oldns", "noprice"}
    assert [p["id"] for p in res.pending] == ["pend"]
    why = {u["id"]: u["why"] for u in res.unsold}
    assert set(why) == {"ns", "early", "moved", "void"} and why["moved"] == "No-sale, moved to Tue 12/29"
    assert "retail" not in {r["id"] for r in res.sold} and not res.complete
    assert res.on_run == 12 + 8


def test_sold_at_a_later_sale_counts_there_only(make, clock):
    """Dec 30: the LaCrosse no-saled on 12/22 and sold on 12/29, and the 12/22 page counted it as sold too."""
    clock.set(2026, 12, 30, 10)
    j = make()
    setup(j)
    stay(j, "lacrosse")
    stay(j, "ove")
    ar.keep_run(j, j.k.snapshot(), SALE)
    later = {c.id: c for c in kintone(j).cars}
    for cid, day in (("lacrosse", date(2026, 12, 29)), ("ove", date(2026, 12, 23))):  # OVE: sold the day after, still this sale's
        later[cid].status, later[cid].sold_date, later[cid].target_sale = SOLD, day, day
        later[cid].details["SoldPrice"] = "9500"
    res = ar.build(j, j.k.snapshot(), SALE)
    assert {u["id"]: u["why"] for u in res.unsold} == {"lacrosse": "No-sale, sold Tue 12/29"}
    assert "ove" in {r["id"] for r in res.sold} and len(res.sold) == 13
    assert "lacrosse" in {r["id"] for r in ar.build(j, j.k.snapshot(), date(2026, 12, 29)).sold}


def test_waits_for_every_car_then_sends_once(make, clock):
    clock.set(2026, 12, 22, 11)
    j = make()
    setup(j)
    c = stay(j, "wait")
    assert ar.tick(j) == 0  # nothing before the 12/29 sale
    on(j)
    clock.set(2026, 12, 22, 16)
    assert ar.tick(j) == 0
    c.status = PENDING
    assert ar.tick(j) == 1 and ar.tick(j) == 0
    clock.set(2026, 12, 23, 11)
    assert ar.tick(j) == 0
    assert len(mails(j)) == 1


def test_a_car_nobody_updates_cant_hold_it(make, clock):
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    c = stay(j, "wait")
    on(j)
    assert ar.tick(j) == 0
    clock.set(2026, 12, 23, 9)
    assert ar.tick(j) == 0
    clock.set(2026, 12, 23, 10, 5)
    assert ar.tick(j) == 1 and ar.tick(j) == 0
    c.details["ns"] = "2026-12-22"
    clock.set(2026, 12, 24, 9)
    assert ar.tick(j) == 1 and ar.tick(j) == 0  # the complete copy, once


def test_one_tap_no_sale_and_manheim_check(make, clock):
    from sqlalchemy import insert

    from jimmy.salesreport import manheim_report
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    a, b = stay(j, "aa"), stay(j, "bb")
    with j.db.engine.begin() as x:
        x.execute(insert(manheim_report).values(vin="VBB", sale_ts="2026-12-22 10:05:00", sale_price=9900.0))
    b.vin = "VBB"
    snap = j.k.snapshot()
    ar.act(j, snap, SALE, {"action": "nosale_rest"}, "Rob", "")
    res = ar.build(j, j.k.snapshot(), SALE)
    assert [w["id"] for w in res.waiting] == ["bb"] and "$9,900" in res.waiting[0]["why"]  # sold at Manheim: never swept to No-sale
    assert res.unsold[0]["why"] == "No-sale (marked by Rob)"
    ar.act(j, snap, SALE, {"action": "undo"}, "Rob", "")
    assert len(ar.build(j, j.k.snapshot(), SALE).waiting) == 2


def test_cost_only_in_jimmy_lowers_the_profit_and_is_named(make, clock):
    from jimmy import costs
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    for c in kintone(j).cars:  # Kintone's cost boxes are what Total Recon adds up
        c.details["S"] = c.details["Recon"]
    old = dict(LABELS)
    LABELS["S"] = "SERVICE"
    try:
        with j.db.engine.begin() as x:
            x.execute(costs.cost_lines.insert().values(ts=j.now(), car_id="s2", written_car="270484", kind="Service", paid_by="", paid_to="J&I",
                                                       amount=656.98, note="", source="page", added_by="Eleanor", status="active"))
        res = ar.build(j, j.k.snapshot(), SALE)
    finally:
        LABELS.clear(), LABELS.update(old)
    r = next(r for r in res.sold if r["id"] == "s2")
    assert r["recon"] == 694.48 and r["profit"] == -19.48
    assert [(f["id"], f["ours"], f["kintone"]) for f in res.floors] == [("s2", 13019.48, 12362.5)]


def test_starts_with_the_1229_sale_and_goes_to_every_owner(make, clock):
    from jimmy.models import Person
    clock.set(2026, 12, 23, 14)
    j = make()
    setup(j)
    j.cfg.owner_emails = ["render-only@example.com"]
    j.k.team = [Person(id="1", name="Marc", kind="team", role="Owner", email="marc@example.com"),
                Person(id="2", name="Ben", kind="team", role="Buyer", email="Ben@example.com", tags={"Owner": ["All"]}),
                Person(id="3", name="Dee", kind="team", role="Billing", email="dee@example.com"),
                Person(id="4", name="Old", kind="team", role="Owner", email="old@example.com", contact_status="Inactive")]
    assert ar.is_on(j) and ar.tick(j) == 0 and not mails(j)  # 12/22 is never emailed
    for c in kintone(j).cars:
        c.sold_date = c.target_sale = date(2026, 12, 29)
        c.details["run_date"] = "2026-12-29"
    clock.set(2026, 12, 29, 16)
    assert ar.tick(j) == 2
    assert {to for to, s, _ in j.email.sent if "Auction results" in s} == {"marc@example.com", "ben@example.com"}


def test_turned_off_stays_off_and_back_on_skips_old_sales(make, clock):
    clock.set(2026, 12, 29, 16)
    j = make()
    ar.act(j, j.k.snapshot(), SALE, {"action": "settings", "to": "a@example.com"}, "Marc", "")
    assert not ar.is_on(j)
    clock.set(2026, 12, 30, 9)
    ar.act(j, j.k.snapshot(), SALE, {"action": "settings", "on": "1", "to": "a@example.com"}, "Marc", "")
    assert ar.is_on(j) and ar._too_old(j, date(2026, 12, 29)) and not ar._too_old(j, date(2027, 1, 8))


def test_page_excel_settings_and_owners_only(make, clock):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jimmy import dashboard
    from tests.test_dashboard import sign_in
    clock.set(2026, 12, 22, 16)
    j = make()
    setup(j)
    stay(j, "wait")
    j.cfg.public_base_url, j.cfg.owner_emails = "https://jimmy.example.com", ["boss@example.com"]
    mgr = next(p for p in j.k.team if p.role == "Manager")
    mgr.email = "mgr@example.com"
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/auction-results?sale=2026-12-22").text
    assert "Auction results for Tue 12/22/2026" in page and "HR-V EX" in page and "Still missing a result (1)" in page
    assert "Jimmy emails this to" not in page and "starts with the Tue 12/29 sale" in page
    x = c.get("/dashboard/auction-results.xlsx?sale=2026-12-22")
    assert x.content[:2] == b"PK" and "12-22-26 Auction Results.xlsx" in x.headers["content-disposition"]
    c.post("/dashboard/auction-results", data={"action": "send_me", "sale": "2026-12-22"})
    assert any(to == "boss@example.com" and "Auction results" in s for to, s, _ in j.email.sent)
    c.post("/dashboard/auction-results", data={"action": "nosale", "sale": "2026-12-22", "car": "wait"})
    assert "Still missing a result" not in c.get("/dashboard/auction-results?sale=2026-12-22").text
    assert "Auction results email" in c.get("/dashboard/settings/reports").text
    c.post("/dashboard/logout")
    c.cookies.clear()
    sign_in(j, c, "mgr@example.com")
    assert c.get("/dashboard/auction-results").status_code == 404
    assert c.get("/dashboard/auction-results.xlsx").status_code == 404


def test_the_missing_cars_are_one_item_on_the_follow_up_owners_list(make, clock):
    from jimmy.models import Person
    clock.set(2026, 12, 22, 14)
    j = make()
    setup(j)
    stay(j, "wait")
    rob = Person(id="r", name="Rob Florig", kind="team", role="Owner")
    j.k.team.append(rob)
    on(j)
    assert ar.tasks(j, j.k.snapshot(), rob) == []
    clock.set(2026, 12, 22, 15, 5)
    t = ar.tasks(j, j.k.snapshot(), rob)
    assert [x.title for x in t] == ["1 car from the Tue 12/22 sale needs a result"]


def test_real_kintone_query():
    import httpx

    from jimmy.config import Config
    from jimmy.kintone import RealKintone
    asked = []

    def answer(req):
        if req.url.path.endswith("fields.json"):
            return httpx.Response(200, json={"properties": {
                "run_date": {"label": "RUN DATE", "type": "DATE"}, "target_run_date": {"label": "Target Run Date", "type": "DATE"},
                "sold_date": {"label": "Sold Date", "type": "DATE"}, "PAAR": {"label": "PAAR", "type": "CALC"}}})
        asked.append(req.url.params["query"])
        return httpx.Response(200, json={"records": [{"$id": {"value": "7"}, "status": {"value": "SOLD", "type": "DROP_DOWN"},
                                                      "sold_date": {"value": "2026-12-22", "type": "DATE"}, "PAAR": {"value": "53", "type": "CALC"}}]})
    cfg = Config()
    cfg.kintone_domain, cfg.kintone_car_app = "x.kintone.com", "1"
    k = RealKintone(cfg, httpx.Client(base_url="https://x.kintone.com", transport=httpx.MockTransport(answer)))
    cars = k.sale_cars([SALE, date(2026, 12, 25)], SALE, ["7", "8"])
    q = asked[0]
    assert 'run_date = "2026-12-22"' in q and 'target_run_date = "2026-12-25"' in q and 'sold_date = "2026-12-22"' in q
    assert '$id in ("7", "8")' in q and "status" not in q
    assert cars[0].status == "SOLD" and cars[0].sold_date == SALE and cars[0].details["PAAR"] == "53"
