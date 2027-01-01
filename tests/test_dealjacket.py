"""Deal Jacket Closing: money owed on sold cars until it's $0 (Marc, Dec 21)."""
import json

from jimmy import askjimmy, dealjacket as D
from jimmy.models import SOLD
from tests.test_dashboard import sign_in, site  # noqa: F401

KHEAD = ('"Days","IN STOCK","Stock Number","YEAR","MAKE","MODEL & TRIM","PURCHASE TYPE","Source","Buyer","VIN",'
         '"PURCHASE PRICE","Miles","Sold Price","Net Profit Calculated","Sold Date","Title Turned In","Date We Paid",'
         '"ETF or Check","Unapplied Funds","Owed","Date We Got Paid","Deal Jacket Closed[YES]","Deal Jacket Closed[NO]",'
         '"Deal Jacket Notes"\n')


def _k(stock, vin, sold, date, owed, unapplied="", ptype="CASH", notes=""):
    return (f'"5","12/01/2026","{stock}","2019","FORD","F-150 XLT","{ptype}","TOM SAWYER","Ben","{vin}","9000","50000",'
            f'"{sold}","100","{date}","","","","{unapplied}","{owed}","",,"1","{notes}"\n')


RHEAD = ('Seller Payment Remittance Detail with Pricing,,,,,,,"someone  |  Saturday 19, December 2026",,,,,,,,,,,,,,,,,,,,,,,,,,,,\n'
         "Payment Date,Payment #,Payment Type,Invoice #,Sold Date,Sale Location,Payment Location,VIN,Year,Make,Model,Trim,"
         "Sale #,Lane #,Run #,Purch Pr,Sale Fees,Parts,Labor,Sublet,Appear,Insp,Trans,Disc/ Promo,Other,Sub-Total,"
         "AR Deduct, Payment Amount ,Bill To Account #,Bill To Account Name,Sale Channel,Sale Type,Lease Account #,"
         "Arb Status,PSI Status,Title Status\n")


def _r(vin, sold, price, fee, sub, ar="$0.00", pay=None, pnum="19865048", inv="109655564", arb="", date="12/15/26"):
    pay = pay or sub
    return (f'{date},{pnum},Deposit - ACH,{inv},{sold},MANHEIM PENNSYLVANIA,MANHEIM US,{vin},2019,Ford,F-150,XLT,67,8,51,'
            f'"{price}",{fee},,,,,,,,,"{sub}",{ar},"{pay}",5048500,GLENSIDE AUTO SALES,Simulcast,Open,,{arb},Passed,SHIPPED\n')


def _total(pnum, amt):
    return f',,,,,,,,,,,,,,,,,,,,,,,,,,Total For {pnum},"{amt}",,,,,,,,\n'


V1, V2, V3 = "1FTNE1EW3CDB33651", "1GCZGTCF3F1281377", "5GAERCKWXRJ135087"


def _load(j):
    snap = j.k.snapshot()
    blob = (KHEAD + _k("B33651", V1, "12250", "11/06/2026", "11965")
            + _k("281377", V2, "15100", "11/13/2026", "14740")
            + _k("135087", V3, "27000", "11/17/2025", "0", unapplied="1500.25", ptype="FLOORED")).encode()
    return snap, D.upload(j, snap, "Marc Rubino", "Inventory.csv", blob)


def test_kintone_list_and_remittance_close_cars(make):
    j = make()
    snap, msg = _load(j)
    assert "3 cars. 3 added. 2 cars on the list still owe money" in msg, msg
    by = {s["stock"]: s for s in D.sales(j)}
    assert by["B33651"]["owed"] == 11965.0 and by["B33651"]["fees"] == 285.0
    # paid in Kintone; NextGear unapplied funds shown but NOT owed (Marc, Dec 21)
    assert by["135087"]["owed"] == 0 and by["135087"]["unapplied_total"] == 1500.25 and by["135087"]["status"] == "closed"
    rem = (RHEAD + _r(V1, "11/6/26", "$12,250.00", "$285.00", "$11,965.00", ar="($37.50) ", pay="$11,927.50")
           + _r(V2, "11/13/26", "$15,100.00", "$310.00", "$14,000.00", inv="109914238") + _total("19865048", "$25,927.50")
           + _r("1C4AJWAGXHL713840", "12/18/26", "", "", "$195.00", pnum="19894571", inv="689302", arb="BUYER WITHDREW")
           + _total("19894571", "$195.00")).encode()
    msg = D.upload(j, snap, "Bev Billing", "Seller_Payment_Remittance.csv", rem)
    assert "3 car payments. 2 matched, 1 deal jackets now at $0, 1 arbitration payments" in msg, msg
    by = {s["stock"]: s for s in D.sales(j)}
    assert by["B33651"]["status"] == "closed" and by["B33651"]["owed"] == 0  # AR deduct doesn't leave the car owing
    assert "AR deduct" in by["B33651"]["payments"][0]["note"]
    assert by["281377"]["owed"] == 740.0 and by["281377"]["status"] == "open"
    assert D.unmatched(j) == []
    # an overlapping report the next day: nothing counted twice
    msg = D.upload(j, snap, "Bev Billing", "again.csv", rem + b"\n")
    assert "0 matched, 3 already counted" in msg, msg
    assert "already uploaded" in D.upload(j, snap, "Bev Billing", "x.csv", rem)
    # unapplied funds used or withdrawn: no longer shown, still closed
    assert "withdrawn" in D.unapplied_received(j, by["135087"]["id"], "Marc Rubino", "")
    s = D.sale(j, by["135087"]["id"])
    assert s["status"] == "closed" and s["unapplied_total"] == 0
    # the rest of 281377 by hand, then voided: reopens
    msg = D.pay_rest(j, by["281377"]["id"], "Marc Rubino", "Check", "2026-12-21", "4411")
    assert "deal jacket closed" in msg, msg
    pid = D.sale(j, by["281377"]["id"])["payments"][-1]["id"]
    D.void_payment(j, pid, "Marc Rubino")
    assert D.sale(j, by["281377"]["id"])["status"] == "open"
    kinds = {e["kind"] for e in j.db.events()}
    assert {"deal_jacket_closed", "deal_jacket_reopened", "deal_jacket_kintone_import", "deal_jacket_receipt"} <= kinds


def test_kintone_reimport_fills_and_closes(make):
    j = make()
    snap, _ = _load(j)
    again = (KHEAD + _k("B33651", V1, "12250", "11/06/2026", "0", notes="paid by ACH")
             + _k("135087", V3, "27000", "11/17/2025", "0")).encode()
    msg = D.upload(j, snap, "Marc Rubino", "Inventory2.csv", again)
    assert "0 added" in msg, msg
    by = {s["stock"]: s for s in D.sales(j)}
    assert by["B33651"]["status"] == "closed" and "paid by ACH" in by["B33651"]["notes"]
    assert by["135087"]["status"] == "closed" and by["135087"]["unapplied_total"] == 0  # Kintone no longer shows them
    assert len(D.sales(j)) == 3


def test_claude_read_receipt_and_needs_a_car(make):
    j = make()
    snap, _ = _load(j)
    reading = {"source": "nextgear", "doc_date": "2026-12-18", "reference": "ST-1", "notes": "", "lines": [
        {"vin": "CDB33651", "stock": None, "description": "", "amount": 11965, "unapplied_funds": None,
         "paid_date": "2026-12-18", "reference": None, "kind": "payment"},
        {"vin": None, "stock": "77777", "description": "", "amount": 500, "unapplied_funds": None,
         "paid_date": "2026-12-18", "reference": None, "kind": "payment"},
        {"vin": V2, "stock": None, "description": "interest", "amount": 40, "unapplied_funds": None,
         "paid_date": "2026-12-18", "reference": None, "kind": "other"}]}
    msg = D.upload(j, snap, "Marc Rubino", "statement.pdf", b"%PDF PAYMENTS" + json.dumps(reading).encode())
    assert msg.startswith("NextGear statement.pdf: 2 car payments. 1 matched, 1 deal jackets now at $0, 1 need a car"), msg
    [line] = D.unmatched(j)
    assert "No sold car" in D.match_line(j, snap, line["id"], "Marc Rubino", "99999")
    assert D.match_line(j, snap, line["id"], "Marc Rubino", "281377").startswith("Matched to 281377")
    assert {s["stock"]: s for s in D.sales(j)}["281377"]["received"] == 500.0


def test_manheim_sales_export_adds_and_undone(make):
    from jimmy import statements as S
    from tests.test_statements import _csv, _row
    j = make()
    snap = j.k.snapshot()
    car = next(c for c in snap.cars if c.vin and c.status != SOLD)
    D.upload(j, snap, "Marc Rubino", "Sales.csv", _csv(_row(car.vin, price="10000.0", other="37.5")))
    [s] = D.sales(j, car_id=car.id)
    assert s["expected"] == 10000.0 and s["status"] == "open" and s["origin"] == "manheim"
    S.upload(j, snap, "Marc Rubino", "Sales2.csv", _csv(_row(car.vin, arb="Buyer withdrew", other="40.0")))
    D.sync_manheim(j, snap)
    [s] = D.sales(j, car_id=car.id)
    assert s["status"] == "undone" and s["owed"] == 0


def test_owner_only_in_ask_jimmy():
    for t in ("dj_sales", "dj_payments", "dj_files"):
        assert t in askjimmy.tables_for(True) and t not in askjimmy.tables_for(False)


def test_page_owners_and_billing_only(site):
    j, c, roles = site
    sign_in(j, c, roles["manager"].email)
    assert c.get("/dashboard/dealjacket").status_code == 404
    assert "Deal Jacket Closing" not in c.get("/dashboard/search?q=x").text
    c.cookies.clear()
    sign_in(j, c, roles["owner"].email)
    blob = (KHEAD + _k("B33651", V1, "12250", "11/06/2026", "11965")).encode()
    r = c.post("/dashboard/dealjacket/upload", files=[("file", ("Inventory.csv", blob, "text/csv"))],
               follow_redirects=False)
    assert r.status_code == 303 and "1%20added" in r.headers["location"]
    page = c.get("/dashboard/dealjacket").text
    assert "Manheim still owes us" in page and "$11,965.00" in page and "B33651" in page
    sid = D.sales(j)[0]["id"]
    r = c.post(f"/dashboard/dealjacket/{sid}/pay", data={"amount": "11965", "kind": "ETF", "paid_date": "2026-12-21"},
               follow_redirects=False)
    assert r.status_code == 303 and "closed" in r.headers["location"]
    assert "Closed (owed $0)" in c.get(f"/dashboard/dealjacket/{sid}").text
    assert "B33651" in c.get("/dashboard/dealjacket?show=closed").text
    car = next((x for x in j.k.snapshot().cars if x.vin), None)
    assert D.car_section(j, car, roles["manager"]) == "" and D.car_section(j, car, None) == ""


NHEAD = ('"Date Floored","Date We Paid","YEAR","MAKE","MODEL & TRIM","Stock Number","PURCHASE TYPE","Source","Sold Date",'
         '"Net Sold For","ETF or Check","Floorplan Payoff","Unapplied Funds","Sold/Title Notes (Diane)","Title Status","Owed"\n')


def test_kintone_owed_export_with_net_sold_for(make):
    """Marc's Dec 21 "Owed" export: stock numbers only, Net Sold For, Floorplan Payoff, Title Status."""
    j = make()
    snap = j.k.snapshot()
    blob = (NHEAD
            + '"","","2015","CHEVROLET","EXPRESS 3500","281377","CASH","TOM SAWYER","11/13/2026","14740","","","","","NO","14740"\n'
            + '"10/21/2026","12/14/2026","2018","FORD","EXPLORER BASE","B14912","FLOORED","MANHEIM","12/11/2026","9680","",'
              '"9660","0","waiting on title","VALIDATED","20"\n').encode()
    msg = D.upload(j, snap, "Marc Rubino", "Inventory_owed.csv", blob)
    assert "2 cars. 2 added. 2 cars on the list still owe money" in msg, msg
    by = {s["stock"]: s for s in D.sales(j)}
    assert by["281377"]["owed"] == 14740.0 and by["281377"]["title_status"] == "NO"
    b = by["B14912"]
    assert b["expected"] == 9680.0 and b["received"] == 9660.0 and b["owed"] == 20.0 and b["unapplied_total"] == 0
    assert "floor plan payoff $9,660.00" in b["payments"][0]["note"] and "waiting on title" in b["notes"]
    # next week's export: B14912 paid, 281377's title validated
    again = (NHEAD
             + '"","","2015","CHEVROLET","EXPRESS 3500","281377","CASH","TOM SAWYER","11/13/2026","14740","","","","","VALIDATED","14740"\n'
             + '"","","2018","FORD","EXPLORER BASE","B14912","FLOORED","MANHEIM","12/11/2026","9680","","9660","","","VALIDATED","0"\n'
             ).encode()
    D.upload(j, snap, "Marc Rubino", "Inventory_owed2.csv", again)
    by = {s["stock"]: s for s in D.sales(j)}
    assert by["B14912"]["status"] == "closed" and by["281377"]["title_status"] == "VALIDATED"
    assert len(D.sales(j)) == 2


def test_stock_only_list_and_vin_list_are_the_same_cars(make):
    j = make()
    snap = j.k.snapshot()
    D.upload(j, snap, "Marc Rubino", "owed.csv", (NHEAD + '"","","2012","FORD","E-150","B33651","CASH","TOM SAWYER",'
                                                  '"11/06/2026","11965","","","","","VALIDATED","11965"\n').encode())
    msg = D.upload(j, snap, "Marc Rubino", "Inventory.csv", (KHEAD + _k("B33651", V1, "12250", "11/06/2026", "11965")).encode())
    assert "0 added" in msg, msg
    [s] = D.sales(j)
    assert s["vin"] == V1 and s["owed"] == 11965.0


def test_stock_only_cars_are_tied_to_manheims_sale(make):
    """Live Dec 31: 11 cars of the 12/22 sale were on the list twice, once from Kintone by stock number and once from Manheim."""
    from jimmy import statements as S
    from tests.test_statements import HEAD
    from tests.test_paymatch import _sale
    j = make()
    snap = j.k.snapshot()
    owed = "".join(f'"","","2020","FORD","X","{st}","FLOORED","MANHEIM","12/22/2026","13705","","","","","NO","13705"\n'
                   for st in ("281377", "B33651", "135087", "999999"))
    day = "2026/12/22 01:00:00 PM"
    S.upload(j, snap, "Marc", "s.csv", (HEAD + _sale(V2, day, "14000.0", "") + _sale(V3, day, "13000.0", "", arb="Buyer withdrew")).encode())
    D.sync_manheim(j, snap)
    D.upload(j, snap, "Marc", "owed.csv", (NHEAD + owed).encode())
    D.sync_manheim(j, snap)
    S.upload(j, snap, "Marc", "s2.csv", (HEAD + _sale(V1, day, "14000.0", "295.0", "-13705.0", "UNPAID")).encode())
    D.sync_manheim(j, snap)
    by = {(s["stock"], s["origin"]): s for s in D.sales(j)}
    two, one = by[("281377", "kintone")], by[("281377", "manheim")]
    assert two["status"] == "void" and V2 in two["notes"]  # the second copy is off
    assert one["status"] == "open" and one["title_status"] == "NO" and one["owed"] == 14000.0
    assert by[("135087", "kintone")]["status"] == "undone"  # the buyer backed out
    assert by[("B33651", "kintone")]["vin"] == V1 and by[("B33651", "kintone")]["manheim_ts"] and len(D.sales(j)) == 5
    assert by[("999999", "kintone")]["status"] == "open"  # not on Manheim's file: still due
    D.put_back(j, two["id"], "Marc")
    D.sync_manheim(j, snap)
    assert D.sale(j, two["id"])["status"] == "open"  # a person's word stays


def test_remove_stays_off_after_reupload(site):
    j, c, roles = site
    snap = j.k.snapshot()
    blob = (NHEAD + '"","","2012","FORD","E-150","B33651","CASH","TOM SAWYER","11/06/2026","11965","","","","","NO","11965"\n'
            + '"","","2015","CHEVROLET","EXPRESS","281377","CASH","TOM SAWYER","11/13/2026","14740","","","","","NO","14740"\n').encode()
    D.upload(j, snap, "Marc Rubino", "owed.csv", blob)
    sid = {s["stock"]: s for s in D.sales(j)}["B33651"]["id"]
    sign_in(j, c, roles["owner"].email)
    assert "Say why" in c.post(f"/dashboard/dealjacket/{sid}/remove", data={"why": ""}).text
    r = c.post(f"/dashboard/dealjacket/{sid}/remove", data={"why": "wrong car"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/dashboard/dealjacket?msg=")
    assert D.sale(j, sid)["status"] == "void" and D.sale(j, sid)["owed"] == 0
    assert "B33651" not in c.get("/dashboard/dealjacket").text.split("Sold cars")[1]
    assert "B33651" in c.get("/dashboard/dealjacket?show=removed").text
    D.upload(j, snap, "Marc Rubino", "owed again.csv", blob + b"\n")
    assert D.sale(j, sid)["status"] == "void" and len(D.sales(j)) == 2
    c.post(f"/dashboard/dealjacket/{sid}/putback")
    assert D.sale(j, sid)["status"] == "open"
    assert {"deal_jacket_removed", "deal_jacket_put_back"} <= {e["kind"] for e in j.db.events()}
