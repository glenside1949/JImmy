"""Daily Manheim Sales exports and NextGear Exportable Inventory files (Marc, Dec 17)."""
import io

from jimmy import askjimmy, auctionsheet, carpage, statements as S, todo
from jimmy.models import SOLD
from tests.test_dashboard import sign_in, site  # noqa: F401

HEAD = ("Vin,Year,Make,Model,Trim,Exterior color,Interior color,Odometer,Odometer Unit,Sale date,Lane,Run,Channel,"
        "Facilitating location,Vehicle location,Pickup location Phone Number,Pickup location address1,Pickup location "
        "address2,Pickup location city,Pickup location state,Pickup location zip code,Title status,PSI status,"
        "Arbitration status,Seller name,Buyer dealership,Buyer contact name,Sale price,Sell fee,Sale invoice balance,"
        "Other charges,Other charges balance,Total vehicle balance,Sale invoice status,Sale invoice paid date\n")


def _row(vin, when="2027/01/04 02:40:40 PM", price="10000.0", arb="", status="PAID", other="37.5", bal="0.0"):
    return (f"{vin},2019,Ford,F-150,XLT,White,Black,50000,mi,{when},8,37,Simulcast,Manheim Pennsylvania,,,1190 LANCASTER "
            f"RD,,MANHEIM,PA,17545,Validated,Passed,{arb},GLENSIDE AUTO SALES COMPANY INC,SOME DEALER INC,PAT BUYER,"
            f"{price},,{bal},{other},{other},{bal},{status},\n")


def _charges(vin, amt):
    return f"{vin},,,,,,,,,,,,,,,,,,,,,,,,,,,,,,{amt},{amt},{amt},,\n"


def _csv(*rows):
    return (HEAD + "".join(rows)).encode()


def _xlsx(units, run="01/04/2027 03:19 PM"):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Exportable Inventory"
    ws.append(["Exportable Inventory"])
    ws.append([f"Date Run:  {run}            Floorplan Status - Approved  "])
    ws.append(["Disclaimer**"])
    ws.append([])
    ws.append(["112045 - Glenside Auto Sales"])
    ws.append(["Flooring Date", "Days on Floor", "Last Paid", "Floorplan Status", "Vehicle Status", "Vehicle Description",
               "Odometer", "VIN", "Stock #", "Title Status", "Due Date", "Source", "Principal + One Day Loan", "Fee",
               "Interest ", "Collateral Protection", "Other", "Total"])
    for vin, stock, principal, status in units:
        ws.append(["05/19/2026", 212, "11/18/2026", "Approved", status, "2022 Ram 3500", 48994.0, vin, stock, "Auction",
                   "01/18/2027", "Manheim Pennsylvania", principal, 40.0, 215.39, 0.0, 0.0, principal + 255.39])
    ws.append([])
    ws.append(["**The content of this report is intended only for the Borrower specified above."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cars(j, snap=None):
    cs = [c for c in (snap or j.k.snapshot()).cars if c.vin and c.stock and c.status != SOLD]
    return cs[0], cs[1]


def test_manheim_sales_update_never_double(make):
    j = make()
    a, b = _cars(j)
    snap = j.k.snapshot()
    f1 = _csv(_row(a.vin, status="UNPAID", bal="-9700.0"), _row(b.vin, when="2027/01/04 03:00:00 PM"),
              _row("1FTEW1E50KFA99999", when="2027/01/05 10:00:00 AM"), _charges(a.vin, "87.5"))
    msg = S.upload(j, snap, "Marc Rubino", "Sales_1_0101_0104.csv", f1)
    assert msg.startswith("Manheim Sales_1_0101_0104.csv: 3 sales from") and "3 new, 0 updated" in msg, msg
    assert S.last_sale_date(j) == "2027-01-05"
    sa = S.sales(j, car_id=a.id)
    assert len(sa) == 1 and sa[0]["invoice_status"] == "UNPAID" and sa[0]["extra_charges"] == 87.5
    assert S.sales(j, vin="1FTEW1E50KFA99999")[0]["car_id"] == ""
    # the same file again: refused
    assert "already uploaded" in S.upload(j, snap, "Bev Billing", "again.csv", f1)
    # the next day's overlapping export: a's invoice is now paid, b sold again after an undone sale
    f2 = _csv(_row(a.vin), _row(b.vin, when="2027/01/04 03:00:00 PM", arb="Buyer withdrew", other="9700.0"),
              _row(b.vin, when="2027/01/11 01:00:00 PM", price="9500.0"))
    msg = S.upload(j, snap, "Marc Rubino", "Sales_1_0104_0111.csv", f2)
    assert "1 new, 2 updated, 0 unchanged" in msg and "undone (buyer withdrew)" in msg, msg
    assert S.sales(j, car_id=a.id)[0]["invoice_status"] == "PAID"
    assert [s["sale_date"] for s in S.sales(j, car_id=b.id)] == ["2027-01-11", "2027-01-04"]
    ev = [e for e in j.db.events(car_id=b.id) if e["kind"] == "statement_undone_sale"]
    assert len(ev) == 1 and ev[0]["data"]["sale_price"] == 10000.0
    ch = [e for e in j.db.events(car_id=a.id) if e["kind"] == "manheim_sale_changed"]
    assert ch and ch[0]["data"]["changes"]["invoice_status"] == ["UNPAID", "PAID"]


def test_unknown_files_are_refused(make):
    j = make()
    assert "doesn't look like any of them" in S.upload(j, j.k.snapshot(), "Marc Rubino", "notes.csv", b"a,b\n1,2\n")


def test_nextgear_principal_and_payoff(make):
    j = make()
    snap = j.k.snapshot()
    a, b = _cars(j, snap)
    sold = next(c for c in snap.cars if c.status == SOLD and c.vin)
    blob = _xlsx([(a.vin, a.stock, 24729.64, "In Stock"), (b.vin, b.stock, 18000.0, "At Auction"),
                  (sold.vin, sold.stock, 9000.0, "Pending Funding Auction"),
                  ("3C63RRGL3NG000001", "99999", 5000.0, "At Auction")])
    j.db.put(auctionsheet.KEY_FIELD + "principal", "principal_code")
    j.cfg.read_only = True
    msg = S.upload(j, snap, "Marc Rubino", "Exportable Inventory.xlsx", blob)
    assert "4 floored cars, report run 2027-01-04 15:19" in msg and "Principal updated on 0 cars (read-only" in msg, msg
    assert "2 to pay off" in msg
    assert {x["why"] for x in S.payoff_list(j, snap) if x["car"] is None} == {"not in Kintone"}
    assert {x["vin"] for x in S.payoff_list(j, snap)} == {sold.vin, "3C63RRGL3NG000001"}
    # after Go live the hourly run writes the principal once
    j.cfg.read_only = False
    S.recheck(j, snap)
    assert a.details["principal_code"] == 24729.64 and b.details["principal_code"] == 18000.0
    assert "principal_code" not in (sold.details or {})
    n = len([e for e in j.db.events() if e["kind"] == "ng_principal_written"])
    assert n == 2 and S.sync_principal(j, snap)[0] == 0
    # same report again: refused; a newer report replaces "current"; an older one is history only
    assert "already uploaded" in S.upload(j, snap, "Marc Rubino", "x.xlsx", blob)
    newer = _xlsx([(a.vin, a.stock, 20000.0, "In Stock")], run="01/05/2027 09:00 AM")
    assert "Principal updated on 1 cars" in S.upload(j, snap, "Marc Rubino", "n.xlsx", newer)
    assert [u["vin"] for u in S.current_units(j)] == [a.vin] and S.payoff_list(j, snap) == []
    older = _xlsx([(b.vin, b.stock, 1.0, "In Stock")], run="01/02/2027 09:00 AM")
    assert "Kept for history" in S.upload(j, snap, "Marc Rubino", "o.xlsx", older)
    assert a.details["principal_code"] == 20000.0


def test_daily_task_weekdays_until_all_files(make, clock):
    from jimmy.models import Person
    j = make()
    k = j.k
    while hasattr(k, "inner") or hasattr(k, "k"):
        k = getattr(k, "inner", None) or getattr(k, "k")
    k.team.append(Person(id="xbev", name="Bev Billing", kind="team", mobile="+17175550241", email="bev@example.com",
                         role="Billing", tags={"Billing": ["All"]}))
    snap = j.k.snapshot()
    bev = snap.person("Bev Billing")
    assert [p.name for p in S.assignees(j, snap)] == ["Bev Billing"]
    clock.set(2027, 1, 4, 9)  # Monday 9 AM ET
    t = S.tasks(j, snap, bev)
    assert len(t) == 1 and "Manheim sales, Manheim Payment History, NextGear inventory and NextGear Disbursement Detail" in t[0].detail and not t[0].urgent
    assert any(x.id == t[0].id for x in todo.team_tasks(j, snap, bev))
    a, _ = _cars(j)
    S.upload(j, snap, "Bev Billing", "s.csv", _csv(_row(a.vin)))
    assert "Still needed: Manheim Payment History, NextGear inventory and NextGear Disbursement Detail." in S.tasks(j, snap, bev)[0].detail
    clock.set(2027, 1, 4, 12)  # noon ET: urgent, and one text
    assert S.tasks(j, snap, bev)[0].urgent
    assert S.nudge(j, snap) == 1 and S.nudge(j, snap) == 0
    S.upload(j, snap, "Bev Billing", "n.xlsx", _xlsx([(a.vin, a.stock, 1.0, "In Stock")]))
    assert "Still needed: Manheim Payment History and NextGear Disbursement Detail." in S.tasks(j, snap, bev)[0].detail
    from tests.test_paymatch import HIST, _disb
    S.upload(j, snap, "Bev Billing", "Payment_History.xlsx", HIST)
    assert "Still needed: NextGear Disbursement Detail." in S.tasks(j, snap, bev)[0].detail
    assert "counts as today's file" in S.upload(j, snap, "Bev Billing", "d.xlsx", _disb())  # no money sent today
    assert S.tasks(j, snap, bev) == []
    clock.set(2027, 1, 5, 9)  # Tuesday: back, until "No files today"
    t = S.tasks(j, snap, bev)
    assert t and "OK" in S.todo_act(j, bev, t[0].id.split(":", 1)[1], "skip") and S.tasks(j, snap, bev) == []
    S.upload(j, snap, "Bev Billing", "d2.xlsx", _disb(("[Paid from Unapplied Funds]", None, 500.0, None)))
    clock.set(2027, 1, 6, 9)  # Wednesday: says where the next export starts; the same lines again still count as today's
    assert "Disbursement Detail from Mon 12/21/2026 on" in S.tasks(j, snap, bev)[0].detail, S.tasks(j, snap, bev)[0].detail
    S.upload(j, snap, "Bev Billing", "d3.xlsx", _disb(("[Paid from Unapplied Funds]", None, 500.0, None), ("Void", None, 9.0, "X")))
    assert "Disbursement" not in S.tasks(j, snap, bev)[0].detail.split(". ")[0]
    clock.set(2027, 1, 9, 9)  # Saturday: nothing
    assert S.tasks(j, snap, bev) == []
    # Owners can give it to someone else
    S.save_settings(j, "Marc Rubino", [snap.team[0].name])
    assert [p.name for p in S.assignees(j, snap)] == [snap.team[0].name]


def test_owner_only_in_ask_jimmy():
    for t in ("manheim_sales", "ng_units", "stmt_files"):
        assert t in askjimmy.tables_for(True) and t not in askjimmy.tables_for(False)
    assert askjimmy.check_sql("SELECT sum(principal) FROM ng_units", False, "sqlite")
    assert askjimmy.check_sql("SELECT sum(principal) FROM ng_units WHERE current", True, "sqlite") is None


def test_dashboard_page_and_car_card(site):
    j, c, roles = site
    a, _ = _cars(j)
    sign_in(j, c, roles["manager"].email)
    assert c.get("/dashboard/statements").status_code == 404
    assert "Auction &amp; NextGear" not in c.get("/dashboard/search?q=x").text
    c.cookies.clear()
    sign_in(j, c, roles["owner"].email)
    r = c.post("/dashboard/statements/upload",
               files=[("file", ("Sales.csv", _csv(_row(a.vin, price="43210.0")), "text/csv")),
                      ("file", ("Exportable Inventory.xlsx", _xlsx([(a.vin, a.stock, 30000.0, "In Stock")]),
                                "application/octet-stream"))], follow_redirects=False)
    assert r.status_code == 303 and "1%20new" in r.headers["location"] and "NextGear" in r.headers["location"]
    page = c.get("/dashboard/statements").text
    assert "Latest Manheim sale date in Jimmy" in page and "Sales.csv" in page
    assert c.get("/dashboard/statements/1/file").content.startswith(b"Vin,")
    car = c.get("/dashboard" + carpage.path(j.cfg, a)).text
    assert "Manheim and NextGear" in car and "$43,210.00" in car and "$30,000.00" in car
    assert S.car_section(j, a, roles["manager"]) == "" and S.car_section(j, a, None) == ""
    r = c.post("/dashboard/statements/settings", data={"who": roles["manager"].name}, follow_redirects=False)
    assert r.status_code == 303 and "#statements" in r.headers["location"]
    assert "Daily Manheim and NextGear upload" in c.get("/dashboard/settings/reports").text
