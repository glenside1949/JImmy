"""NextGear's and Manheim's fixed emails, filed with no person (Marc, Dec 25). Cars, amounts and numbers are made up."""
import io

import pytest
from sqlalchemy import insert

from jimmy import arbmail, automail as M, carmoney, dealjacket as D, inbox as I, mhmail as H, salearb as S, statements as ST, titles, todo
from jimmy.models import SOLD
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inbox import _in

NGC, NG, MAN = "ngc.customerservice@coxautoinc.com", "no-reply@nextgearcapital.com", "do-not-reply@manheim.com"
GONE = "3C63RRGL3NG000001"  # not in Kintone


def _mail(subject, text, sender, mid, html=""):
    return {"MessageID": mid, "From": sender, "FromFull": {"Email": sender, "Name": "Sender"}, "Subject": subject, "TextBody": text,
            "HtmlBody": html, "StrippedTextReply": "", "Attachments": []}


def receipt(no, *lines, subtotal=None, dealer="112045", day="Dec 14, 2026"):
    tot = sum(a for _, a in lines) if subtotal is None else subtotal
    body = "\n".join(f" {v}  2008 Ford F150 168{i} ${a:.2f}" for i, (v, a) in enumerate(lines))
    return (f"From: NextGear Capital - Payment Confirmation\nSent: {day}\nTo: Glenside Auto Sales\nSubject: ACH Payment Confirmation\n\n"
            f"Dealer Number: {dealer}\n\nDear Glenside Auto Sales,\n\nA payment has been initiated and/or received and applied to your "
            f"NextGear Capital account.\n\nReceipt Number: {no}\n\nDate Initiated/Received: {day}\n\n VIN Year Make Model Stock No. Amount\n"
            f"{body}\n Subtotal: ${tot:.2f}\n\nVisit your Account Portal for more details.\n")


def pay(j, text, mid="p1", **k):
    return _in(j, _mail("ACH Payment Initiated & Received", text, NGC, mid, **k))


def notice(*vins, due="2027-01-11"):
    return (f"Good Morning, Glenside Auto Sales (#112045):\n\nA vehicle previously floor planned on your NextGear Capital line of credit, "
            f"VIN {', '.join(vins)} (the \"Unit\"), has been arbitrated at a Manheim auction location. As a result, the proceeds have been "
            f"reversed and returned to Manheim.\nwe are now reflooring this Unit on your account with NextGear Capital.\nyou will be required to "
            f"pay the balance of the Liability as an Account Level Charge no later than {due} .The flooring request")


def alert(vin, stock="4821"):
    return (f"Attention Valued NextGear Capital Client:\n\nNextGear Capital is unable to ship the title referenced below to the requested "
            f"auction due to title correction(s). The title is being released to you, the client, directly.\n\nBuyer No.:112045\nBuyer Name:Glenside "
            f"Auto Sales\nStock No.:{stock}\nVIN:{vin}\nNon-negotiable title reason: The dealer must place the title in their name because the "
            f"20-day title\ntransfer period has expired. Please review.\n\n\nIf we do not receive either (1) the corrected certificate")


def activity(rows, arb=(), links=True):
    def tr(i, day, desc, amt):
        a = f"<a href=\"https://account.manheim.com/customer/payment_detail?customerNumber=5048500&amp;{i}\">{desc}</a>" if links and i else desc
        return f"<tr><td>{day}</td><td>{a}</td><td>{amt}</td></tr>"
    html = ("<h1>Your Daily Manheim Payment Activity</h1><p>You can save time with automatic payments</p><div>GLENSIDE AUTO SALES COMPANY INC<br>"
            "5048500</div><a href='https://account.manheim.com/customer/payment_history?customerNumber=5048500'>View all payments</a><table>"
            "<tr><th>Date</th><th>Description</th><th>(Credits)/Charges</th></tr>" + "".join(tr(*r) for r in rows) + "</table>")
    if arb:
        html += ("<div>NEXT GEAR CAPITAL - SELLER SIDE ON BEHALF OF: GLENSIDE AUTO SALES COMPANY INC<br>5048500</div><table>"
                 + "".join(tr(*r) for r in arb) + "</table>")
    return html + "<p>Thank you for doing business with us.</p>"


def daily(j, html, mid="m1"):
    return _in(j, _mail("Your Daily Manheim Payment Activity Dec 13, 2026", "", MAN, mid, html=html))


def _car(j, i=0):
    return [c for c in j.k.snapshot().cars if c.vin][i]


def _unit(j, vin, principal, run="2026-12-13 15:00", floored="2026-10-01"):
    with j.db.engine.begin() as c:
        c.execute(insert(ST.ng_units).values(vin=vin, stock="", car_id="", description="", principal=principal, total=principal + 100,
                                             report_run=run, current=True, flooring_date=floored, due_date="2026-12-30", vehicle_status=""))


def _sold(j, vin, owed, stock="S1", day="2026-12-11"):
    with j.db.engine.begin() as c:
        return c.execute(insert(D.dj_sales).values(vin=vin, stock=stock, car_id="", ymm="2010 Jeep", sold_date=day, sold_price=owed, expected=owed,
                                                   origin="kintone", status="open", created=j.now(), updated=j.now())).inserted_primary_key[0]


# ---- payment receipts ----
@pytest.mark.parametrize("ro", [False, True])
def test_payment_receipt_goes_on_the_car_with_no_person(make, ro):
    j = make(read_only=ro)
    a, b = _car(j), _car(j, 1)
    assert pay(j, receipt("149752133", (a.vin, 1305.42), (b.vin, 293.29))) == []
    assert [(p["vin"], p["amount"], p["paid_date"], p["receipt"]) for p in sorted(M.payments(j), key=lambda p: p["id"])] == [
        (a.vin, 1305.42, "2026-12-14", "149752133"), (b.vin, 293.29, "2026-12-14", "149752133")]
    e = I.rows(j)[0]
    assert e["status"] == I.AUTO and e["why"] == M.WHY and a.stock in e["result"] and not I.rows(j, status=I.NEW)
    assert not j.sms.sent and not j.email.sent
    html = carmoney.car_section(j, a, "/car/x", j.k.snapshot().person("Ben Catanese"), "")
    assert "Paid to NextGear" in html and "$1,305.42" in html
    # the same receipt forwarded by hand later: once
    pay(j, "---------- Forwarded message ---------\nFrom: x <ngc.customerservice@coxautoinc.com>\n\n"
        + "\n".join("> " + x for x in receipt("149752133", (a.vin, 1305.42), (b.vin, 293.29)).splitlines()), mid="p2")
    assert len(M.payments(j)) == 2


def test_receipt_from_the_page_when_the_text_part_is_missing(make):
    j = make()
    a = _car(j)
    html = ("<p>Dealer Number: 112045</p><p>A payment has been initiated and/or received and applied to your NextGear Capital account.</p>"
            "<p>Receipt Number: 77001</p><p>Date Initiated/Received: Dec 14, 2026</p><table><tr><th>VIN</th><th>Amount</th></tr>"
            f"<tr><td>{a.vin}</td><td>2008 Ford F150</td><td>16809</td><td>$10.00</td></tr></table><p>Subtotal: $10.00</p>")
    pay(j, "", html=html)
    assert [p["amount"] for p in M.payments(j)] == [10.0] and M.payments(j)[0]["description"] == "2008 Ford F150 16809"


@pytest.mark.parametrize("text,why", [
    (receipt("1234567", (GONE, 5.0), subtotal=9.0), "add up"),
    (receipt("1234567", (GONE, 5.0), dealer="999999"), "dealer number"),
    (receipt("1234567", (GONE, 5.0)).replace("$5.00\n Sub", "-$5.00\n Sub"), "every car"),
])
def test_a_receipt_that_does_not_add_up_goes_to_a_person(make, text, why):
    j = make()
    pay(j, text)
    e = I.rows(j)[0]
    assert e["status"] == I.NEW and why in e["why"] and not M.payments(j)


def test_changed_receipt_goes_to_a_person(make):
    j = make()
    pay(j, receipt("55555", (GONE, 5.0)))
    pay(j, receipt("55555", (GONE, 6.0)), mid="p2")
    assert [p["amount"] for p in M.payments(j)] == [5.0] and "other amounts" in I.rows(j, status=I.NEW)[0]["why"]


def test_paid_car_leaves_the_pay_off_list(make):
    j = make()
    _unit(j, GONE, 15310.91)
    snap = j.k.snapshot()
    assert not ST.payoff_list(j, snap)[0]["paid"]
    pay(j, receipt("88888", (GONE, 1000.0)))
    assert not ST.payoff_list(j, snap)[0]["paid"]  # a part payment doesn't cover it
    pay(j, receipt("88889", (GONE, 14489.02)), mid="p2")
    assert ST.payoff_list(j, snap)[0]["paid"]
    page = ST.render_body(j, snap, "", lambda c: "/c")
    assert "Paid, waiting to drop off NextGear (1)" in page and "Pay off NextGear (" not in page


# ---- arbitration notices ----
def test_arbitration_notice_undoes_the_sales(make):
    j = make()
    snap = j.k.snapshot()
    other = "1GCWGAFG7L1000001"
    S.put(j, GONE, {"outcome": S.PENDING, "arb_on": "2026-12-10"}, "Kintone")
    text = notice(GONE, other)
    _in(j, _mail("Manheim Arbitration Adjustment", text, NG, "a1"))
    assert [r["outcome"] for r in S.rows(j, GONE)] == [S.WITHDREW] and [r["outcome"] for r in S.rows(j, other)] == [S.WITHDREW]
    assert not arbmail.unchecked(j, "sale", S.rows(j, other)[0]["id"])
    assert [(r["vin"], r["due_date"]) for r in M.refloors(j)] == [(GONE, "2027-01-11"), (other, "2027-01-11")]
    assert not I.rows(j, status=I.NEW)
    page = ST.render_body(j, snap, "", lambda c: "/c")
    assert "going back on NextGear (2)" in page and "Not on a NextGear report since" in page
    _unit(j, other, 9000.0, run="2026-12-16 09:00")
    assert "Back on NextGear: principal $9,000.00" in ST.render_body(j, snap, "", lambda c: "/c")
    _in(j, _mail("Fwd: Manheim Arbitration Adjustment", text, NG, "a2"))
    assert len(M.refloors(j)) == 2 and len(S.rows(j, other)) == 1


def test_notice_against_a_sale_that_stands_goes_to_a_person(make):
    j = make()
    S.put(j, GONE, {"outcome": S.ADJUSTED, "arb_on": "2026-12-10"}, "Kintone")
    _in(j, _mail("Manheim Arbitration Adjustment", notice(GONE), NG, "a1"))
    assert S.rows(j, GONE)[0]["outcome"] == S.ADJUSTED and not M.refloors(j)
    assert "stands" in I.rows(j, status=I.NEW)[0]["why"]


# ---- titles ----
def test_title_alert_sets_problem_and_goes_on_the_title_list(make):
    j = make()
    snap = j.k.snapshot()
    a = _car(j)
    _in(j, _mail("Non-Negotiable Title Alert", alert(a.vin), "Lynn.Someone@coxautoinc.com", "t1"))
    r = next(r for r in titles.rows(j, snap)[0] if r["vin"] == a.vin)
    assert r["vals"]["title_status"] == "PROBLEM" and "20-day title transfer period" in r["vals"]["notes_diane"]
    assert "12/21/2026" in r["vals"]["notes_diane"] and not I.rows(j, status=I.NEW)
    ben = snap.person(j.cfg.escalation_owner)  # nobody has the Titles role in the sample
    t = [t for t in titles.tasks(j, snap, ben) if t.id == "titles:nextgear"]
    assert len(t) == 1 and "Fix 1 title" in t[0].title and "by 12/21" in t[0].detail and not t[0].urgent
    titles.save_cell(j, snap, ben, {"vin": a.vin, "field": "title_status", "value": "YES", "was": "PROBLEM"})
    assert not [t for t in titles.tasks(j, snap, ben) if t.id == "titles:nextgear"]


def test_title_alert_for_a_car_not_on_titles_goes_to_a_person(make):
    j = make()
    _in(j, _mail("Non-Negotiable Title Alert", alert(GONE), "Lynn.Someone@coxautoinc.com", "t1"))
    assert "isn't on Titles" in I.rows(j, status=I.NEW)[0]["why"]


# ---- Manheim's daily payments ----
DAY = [("receiptId=1", "Dec 14", "Floor plan - NEXT GEAR CAPITAL", "$4,865.00"), ("paymentId=9", "Dec 14", "Deposit - ACH - #19915649", "($3,875.00)"),
       ("paymentId=8", "Dec 13", "Credit Applied #3923337", "$0.00"), ("receiptId=3", "Dec 13", "Check Received - #10569", "$475.00")]
ARB = [("", "Dec 13", "NextGear Seller Arb I/C", "$16,390.00")]


def test_deposit_matched_by_amount_then_the_report_replaces_it(make):
    j = make()
    snap = j.k.snapshot()
    a = _car(j)
    sid, right = _sold(j, GONE, 3875.0), _sold(j, "1GCWGAFG7L1000001", 2000.0, "S2")
    a.purchase_price, a.purchase_date = 4865.0, j.today()
    H.match(j, snap)
    daily(j, activity(DAY, ARB))
    assert not I.rows(j, status=I.NEW)
    got = {r["description"]: r for r in H.rows(j)}
    assert len(got) == 5 and got["NextGear Seller Arb I/C"]["section"] == "nextgear"
    assert D.sale(j, sid)["status"] == "closed" and got["Deposit - ACH - #19915649"]["vin"] == GONE
    # tomorrow's email repeats today's lines
    daily(j, activity([("receiptId=5", "Dec 15", "Check Received - #10570", "$5.00"), *DAY], ARB), mid="m2")
    assert len(H.rows(j)) == 6 and D.sale(j, sid)["received"] == 3875.0
    # the report says that deposit was really two other cars
    n = {"number": "19915649", "type": "Deposit - ACH", "invoice": "1", "invoice_date": "2026-12-11", "location": "", "ymm": "", "charge": 0.0,
         "paid_date": "2026-12-14"}
    lines = [{**n, "vin": "1GCWGAFG7L1000001", "credit": -2000.0}, {**n, "vin": "1GCWGAFG7L1000002", "credit": -1875.0, "invoice": "2"}]
    _sold(j, "1GCWGAFG7L1000002", 1875.0, "S3")
    blob = _history(lines)
    assert "2 matched" in D.upload(j, snap, "Eleanor", "ph.xlsx", blob)
    assert D.sale(j, sid)["status"] == "open" and D.sale(j, sid)["received"] == 0 and D.sale(j, right)["status"] == "closed"
    r = next(r for r in H.rows(j) if r["kind"] == "deposit")
    assert r["how"] == "report" and r["vin"] == ""


def _history(lines):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Payment History"])
    ws.append(["Payment Date", "Account #", "Account Name", "Payment #", "Type of Payment", "Invoice #", "Invoice Date", "Location", "VIN", "Year", "Make",
               "Model", "Trim", "Charges", "Credits", "Title Status"])
    for x in lines:
        ws.append([x["paid_date"], "5048500", "G", x["number"], x["type"], x["invoice"], x["invoice_date"], "", x["vin"], "", "", "", "", None, x["credit"], ""])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_two_cars_owed_the_same_is_not_a_match_and_waits(make):
    j = make()
    s = [_sold(j, GONE, 3875.0), _sold(j, "1GCWGAFG7L1000001", 3875.0, "S2")]
    daily(j, activity(DAY))
    assert all(D.sale(j, x)["status"] == "open" for x in s)
    assert "Waiting for the Payment History" in ST.render_body(j, j.k.snapshot(), "", lambda c: "/c")
    # a person settles one: the next hourly run finds the other
    D.record_payment(j, s[0], "Eleanor", "3875", "Check", "2026-12-01", "", "")
    H.match(j, j.k.snapshot())
    assert D.sale(j, s[1])["status"] == "closed"


def test_email_after_the_report_counts_once(make):
    j = make()
    sid, other = _sold(j, GONE, 3875.0), _sold(j, "1GCWGAFG7L1000001", 3875.0, "S2")
    D.upload(j, j.k.snapshot(), "Eleanor", "ph.xlsx", _history([{"number": "19915649", "type": "Deposit - ACH", "invoice": "1",
             "invoice_date": "2026-12-11", "vin": GONE, "credit": -3875.0, "paid_date": "2026-12-14"}]))
    daily(j, activity(DAY))
    assert D.sale(j, sid)["received"] == 3875.0 and D.sale(j, other)["status"] == "open"


def test_december_lines_in_a_january_email():
    from datetime import date
    text = I.html_to_text(H.with_ids(activity([("receiptId=1", "Dec 31", "Check Received - #1", "$5.00"), ("receiptId=2", "Jan 2", "Check Received - #2", "$6.00")])))
    got, why = H.parse(text, date(2027, 1, 2), "5048500")
    assert not why and [x["day"] for x in got] == ["2026-12-31", "2027-01-02"] and [x["line_id"] for x in got] == ["1", "2"]


# ---- the copy, who sees it, the old ones ----
def test_copy_of_the_email_on_the_car_and_who_opens_it(make):
    from fastapi import HTTPException
    j = make()
    snap = j.k.snapshot()
    a, ben, sam, dan = _car(j), snap.person("Ben Catanese"), snap.person("Sam Manager"), snap.person("Dan Driver")
    pay(j, receipt("1000001", (a.vin, 1305.42)), html="<b>Hello</b><script>alert(1)</script>")
    _in(j, _mail("Non-Negotiable Title Alert", alert(a.vin), "Lynn.Someone@coxautoinc.com", "t1"))
    pid, tid = [e["id"] for e in sorted(I.rows(j), key=lambda e: e["id"])]
    assert {r["id"] for r in M.emails_for(j, a.vin, ben)} == {pid, tid}
    assert [r["id"] for r in M.emails_for(j, a.vin, sam)] == [tid]  # no amounts for managers
    assert not M.emails_for(j, a.vin, dan) and not M.emails_for(j, a.vin, None) and not M.car_section(j, a.vin, snap.vendors[0], "/x")
    r = M.email_page(j, a.vin, ben, pid)
    body = r.body.decode()
    assert "iframe sandbox" in body and "<script>" not in body and "default-src 'none'" in r.headers["content-security-policy"]
    assert "20-day title" in M.email_page(j, a.vin, sam, tid).body.decode()
    for who, vin, e in ((sam, a.vin, pid), (dan, a.vin, tid), (ben, _car(j, 1).vin, pid)):
        with pytest.raises(HTTPException):
            M.email_page(j, vin, who, e)
    # the Inbox shows the money ones to Owners and Billing only
    page = lambda p: I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f", viewer=p)  # noqa: E731
    assert "NextGear and Manheim emails (2)" in page(ben) and "1,305.42" not in page(sam)


def test_dashboard_opens_the_copy(site):  # noqa: F811
    j, c, _ = site
    a = _car(j)
    pay(j, receipt("1000001", (a.vin, 1305.42)))
    sign_in(j, c, "boss@example.com")
    from jimmy import carpage
    p = "/dashboard" + carpage.path(j.cfg, a)
    html = c.get(p).text
    assert "NextGear payment receipt" in html and "id=autoemails" in html
    r = c.get(f"{p}/email/{I.rows(j)[0]['id']}")
    assert r.status_code == 200 and "Receipt Number: 1000001" in r.text


def test_emails_already_in_the_inbox_are_caught_up(make, monkeypatch):
    j = make()
    a = _car(j)
    take = M.take
    monkeypatch.setattr(M, "take", lambda *x: None)  # before this was built
    pay(j, receipt("1000001", (a.vin, 10.0)))
    pay(j, receipt("1000002", (a.vin, 20.0)), mid="p2")
    _in(j, _mail("Non-Negotiable Title Alert", alert(a.vin), "Lynn.Someone@coxautoinc.com", "t1"))
    monkeypatch.setattr(M, "take", take)
    es = {e["message_id"]: e for e in I.rows(j)}
    I._upd(j, es["p2"]["id"], status=I.DONE, handled_by="Connor")
    snap = j.k.snapshot()
    assert M.catch_up(j, snap) == 3 and M.catch_up(j, snap) == 0
    assert {p["receipt"] for p in M.payments(j)} == {"1000001", "1000002"} and not I.rows(j, status=I.NEW)
    assert I.get(j, es["p2"]["id"])["handled_by"] == "Connor"


def test_other_cox_emails_are_left_alone(make):
    j = make()
    _in(j, _mail("S--2013 Ram 1500", "I have a 2013 Ram 1500, VIN# 3C6JR7DT7DG509227 being arbitrated for structural damage.",
                 "Stephen.Hish@coxautoinc.com", "x1"))
    assert I.rows(j)[0]["why"] != M.WHY and I.rows(j, status=I.NEW)


def test_look_alike_senders_are_not_ours():
    for a, ok in (("x@nextgearcapital.com", True), ("x@mail.manheim.com", True), ("x@manheim.com.evil.com", False),
                  ("x@manheim.community", False), ("x@notmanheim.com", False)):
        assert M.ours({"from_addr": a}, None) is ok, a
