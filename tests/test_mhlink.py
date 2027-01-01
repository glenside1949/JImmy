"""Manheim's nightly email that links to the Payment History file (Marc, Dec 26). Cars, amounts and numbers are made up."""
from datetime import timedelta

import httpx
import pytest

from jimmy import automail as M, dealjacket as D, inbox as I, mhlink as L, paymatch as P, statements as S
from tests.test_automail import _mail
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inbox import _in
from tests.test_paymatch import CASH, HIST, OLD, _loaded

FROM = "donotreply@manheim.com"
URL = "https://reports.manheim.com/files/Payment_History.csv?sig=SECRET"
HEAD = "Payment Date,Account #,Account Name,Payment #,Type of Payment,Invoice #,Invoice Date,Location,VIN,Year,Make,Model,Trim,Charges,Credits,Title Status\n"
MAPPING = "https://coxautoinc-my.sharepoint.com/:f:/p/someone/abc"


def line(vin, credit, inv, day, n="19900936", kind="Deposit - ACH", acct="5048500", charge="", paid="12/22/2026"):
    return f'{paid},{acct},GLENSIDE,{n},{kind},{inv},{day},MANHEIM PENNSYLVANIA,{vin},2013,Ford,F-150,STX,{charge},"{credit}",Validated\n'


CSV = ("Payment History\n" + HEAD + line(CASH, "-$14,005.00", "111119080", "12/18/2026") + line(OLD, "($14,740.00)", "109914238", "11/13/2026")
       + ',,,,,,,,,,,,Subtotal,,"-$28,745.00",\n')


def html(url=URL, name="Payment_History.csv"):
    return (f"<p>Click the link/s below to access the [Weekly Manheim Report] report.</p><p><a href=\"{url}\">{name}</a></p>"
            f"<p>Coming Soon: Formatting Updates</p><a href='{MAPPING}'>View Column Mapping Files</a>")


@pytest.fixture
def web(monkeypatch):
    """The download, faked: web.blob is a file, or a NoFile to raise. web.got = the addresses asked for."""
    class Web:
        blob: object = CSV.encode()
        got: list = []

    w = Web()
    w.got = []

    def fake(url):
        w.got.append(url)
        if isinstance(w.blob, Exception):
            raise w.blob
        return w.blob
    monkeypatch.setattr(L, "download", fake)
    return w


def night(j, mid="n1", **k):
    return _in(j, _mail("Weekly Manheim Report", "", FROM, mid, html=html(**k)))


def _by(j):
    return {s["vin"]: s for s in D.sales(j)}


@pytest.mark.parametrize("ro", [False, True])
def test_the_nightly_report_loads_itself(make, web, ro):
    j = make(read_only=ro)
    _loaded(j)
    assert "payments" not in S.uploaded_today(j)
    assert night(j) == []
    assert web.got == [URL]  # not the column mapping link
    s = _by(j)
    assert s[CASH]["owed"] == 0 and s[OLD]["owed"] == 0
    e = I.rows(j)[0]
    assert e["status"] == I.AUTO and e["why"] == M.WHY and "2 matched to a sale" in e["result"]
    assert "payments" in S.uploaded_today(j)  # off the daily to-do
    assert not j.sms.sent and not j.email.sent
    r = L.rows(j)[0]
    assert r["status"] == L.DONE and r["url"] == ""
    assert not any("SECRET" in str(x) for x in j.db.events())


def test_the_next_nights_overlap_counts_once(make, web):
    j = make()
    _loaded(j)
    night(j)
    web.blob = (CSV + line(CASH, "-$1.00", "5", "12/18/2026", n="777")).encode()
    night(j, "n2")
    assert len([p for p in _by(j)[CASH]["payments"] if "19900936" in p["reference"]]) == 1
    D.upload(j, j.k.snapshot(), "Bev Billing", "Payment History.xlsx", HIST)  # by hand as Excel too
    assert len([p for p in _by(j)[CASH]["payments"] if "19900936" in p["reference"]]) == 1


def test_the_same_file_again_is_still_todays_report(make, web, clock):
    j = make()
    night(j)
    clock.dt += timedelta(days=1)
    assert "payments" not in S.uploaded_today(j)
    night(j, "n2")
    assert "payments" in S.uploaded_today(j)


@pytest.mark.parametrize("blob,why", [
    (b"<!doctype html><title>Sign in</title>", "sign-in"),
    (CSV.replace("Type of Payment", "Payment Method").encode(), "layout"),
    (CSV.replace("Payment #", "Reference").encode(), "Payment #"),
    (CSV.replace("-$14,005.00", "$14,005.00").replace("($14,740.00)", "$14,740.00").encode(), "minus"),
    (CSV.replace("12/22/2026", "22-Dec-26").encode(), "no date"),
    (CSV.replace("5048500", "999").encode(), "account"),
    (CSV.replace("-$14,005.00", "14005 CR").encode(), "amount"),
    (b"", "empty"),
])
def test_a_file_he_is_not_sure_of_goes_to_a_person_and_records_nothing(make, web, blob, why):
    j = make()
    _loaded(j)
    web.blob = blob
    night(j)
    e = I.rows(j, status=I.NEW)[0]
    assert e["why"].startswith(M.NEED) and why in e["why"] + e["reading"]["summary"]
    assert not any("19900936" in p["reference"] for s in D.sales(j) for p in s["payments"])
    assert "payments" not in S.uploaded_today(j)


def test_a_failed_download_is_tried_again_then_goes_to_a_person(make, web):
    j = make()
    web.blob = L.NoFile("Manheim's download answered with error 503", again=True)
    night(j)
    assert not I.rows(j, status=I.NEW) and L.rows(j)[0]["status"] == L.RETRY
    web.blob = CSV.encode()
    assert L.again(j, j.k.snapshot()) == 1 and "2 lines" in I.rows(j)[0]["result"]
    web.blob = L.NoFile("Manheim's download answered with error 503", again=True)
    night(j, "n2")
    for _ in range(L.TRIES):
        L.again(j, j.k.snapshot())
    assert len(web.got) == 2 + L.TRIES and "503" in I.rows(j, status=I.NEW)[0]["why"]


def test_a_new_address_waits_for_an_owner(site, web):  # noqa: F811
    j, c, people = site
    other = "https://some-bucket.s3.amazonaws.com/x/Payment_History.csv?sig=SECRET"
    night(j, url=other)
    assert not web.got and "some-bucket.s3.amazonaws.com" in I.rows(j, status=I.NEW)[0]["why"]
    sign_in(j, c, people["owner"].email)
    page = c.get("/dashboard/statements").text
    assert "Yes, download from there" in page and "SECRET" not in page
    c.post("/dashboard/statements/allow", data={"host": "some-bucket.s3.amazonaws.com"})
    assert web.got == [other] and not I.rows(j, status=I.NEW)
    assert "Loaded" in c.get("/dashboard/statements").text
    night(j, "n2", url=other)  # known from now on
    assert len(web.got) == 2


def test_only_from_manheim(make, web):
    j = make()
    _in(j, _mail("Weekly Manheim Report", "", "donotreply@manheim.com.evil.example", "x", html=html()))
    assert not web.got and not L.rows(j)


def test_links():
    assert L.links({"html": html(url="https://r.manheim.com/d?a=1&amp;b=2")}) == [("Payment_History.csv", "https://r.manheim.com/d?a=1&b=2")]
    assert L.links({"html": html(url="http://r.manheim.com/x.csv")}) == []
    # Manheim's real email (Dec 31): no quotes around the address, and none of the nightly files loaded because of it
    real = "https://reports.example.manheim.com/r/1/Payment_History_0600-0.csv?Expires=18&Signature=eH6z~x-__&Key-Pair-Id=K1"
    assert L.links({"html": f"<p><a href={real}>Payment_History.csv</a></p><a href='{MAPPING}'>View</a>"}) == [("Payment_History.csv", real)]
    assert L.links({"text": f"Payment_History.csv <{URL}>\nView Column Mapping Files <{MAPPING}>"}) == [("Payment_History.csv", URL)]
    assert L.place("https://s3.us-east-1.amazonaws.com/bucket-a/f.csv") == "s3.us-east-1.amazonaws.com/bucket-a"


REAL = httpx.Client


def _client(monkeypatch, handler, ips=("93.184.216.34",)):
    monkeypatch.setattr(L.httpx, "Client", lambda **k: REAL(transport=httpx.MockTransport(handler), **k))
    monkeypatch.setattr(L.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443)) for ip in ips])


def test_download_follows_redirects_and_says_why_not(monkeypatch):
    def web(req):
        if req.url.path == "/go":
            return httpx.Response(302, headers={"location": "/file"})
        if req.url.path == "/plain":
            return httpx.Response(302, headers={"location": "http://r.manheim.com/file"})
        return httpx.Response(200, content=b"abc") if req.url.path == "/file" else httpx.Response(403)
    _client(monkeypatch, web)
    assert L.download("https://r.manheim.com/go") == b"abc"
    for path, why in (("/plain", "won't open"), ("/no", "expired")):
        with pytest.raises(L.NoFile, match=why):
            L.download("https://r.manheim.com" + path)
    _client(monkeypatch, web, ips=("10.0.0.5",))
    with pytest.raises(L.NoFile, match="won't open"):
        L.download("https://r.manheim.com/file")


def test_csv_reads_the_same_as_excel():
    a = P.parse_history(CSV.encode())
    assert [(x["vin"], x["credit"], x["paid_date"], x["invoice_date"]) for x in a] == [
        (CASH, -14005.0, "2026-12-22", "2026-12-18"), (OLD, -14740.0, "2026-12-22", "2026-11-13")]
    assert P.unsure(HIST, "5048500") == ""


def test_manheims_new_column_names_read_the_same():
    """Manheim's Payment_History_ColumnMap.pdf: new names, new order, a subtotal under each payment."""
    old = P._csv(CSV.encode())[1:]
    names = {"Payment Date": "Date (Paid)", "Type of Payment": "Payment Type", "Invoice Date": "Date (Invoiced)",
             "Account #": "Account # (Payer)", "Account Name": "Account Name (Payer)"}
    new = [[names.get(x, x) for x in reversed(r)] for r in old]
    import csv
    import io
    b = io.StringIO()
    csv.writer(b).writerows(new)
    blob = b.getvalue().encode()
    assert P.kind_of(blob) == "history" and P.unsure(blob, "5048500") == ""
    assert P.parse_history(blob) == P.parse_history(CSV.encode())


def test_the_real_files_total_rows_and_short_dates():
    """The layout of the first real file (Dec 26): a title row, 12/22/26 dates, total rows with words in them."""
    a = "GLENSIDE AUTO SALES COMPANY INC"
    blob = ('Payment History,,,,,"someone  |  Saturday 26, December 2026 4:00 AM EST",,,,,,,,,,\n' + HEAD
            + f'12/22/26,5048500,{a},19900936,Deposit - ACH,111119080,12/18/26,MANHEIM PENNSYLVANIA,{CASH},2013,Ford,F-150,STX,,"($14,005.00) ",Absent\n'
            + f'12/22/26,5048500,{a},10568,Check Received,,,,,,,,,$95.00,,\n'
            + 'Payment #,10568,,,,,,Paid to Manheim,Total,,,,,$95.00,,\nAccount #,5048500,,,,,,,Total,,,,,$95.00,"($14,005.00)",\n'
            + 'Payment Date,12/22/26,Number of Payments,2,,,,,Total,,,,,$95.00,"($14,005.00)",\n').encode()
    assert P.unsure(blob, "5048500") == ""
    assert [(x["paid_date"], x["invoice_date"], x["charge"], x["credit"]) for x in P.parse_history(blob)] == [
        ("2026-12-22", "2026-12-18", 0.0, -14005.0), ("2026-12-22", "", 95.0, 0.0)]


def test_several_past_files_dropped_on_the_page_at_once(make):
    """Marc, Dec 26: past Payment History CSVs uploaded by hand."""
    j = make()
    _loaded(j)
    snap = j.k.snapshot()
    past = ("Payment History\n" + HEAD + line(OLD, "($14,740.00)", "109914238", "11/13/2026")).encode()
    assert "1 matched to a sale" in D.upload(j, snap, "Marc", "a.csv", past)
    assert "already uploaded" in D.upload(j, snap, "Marc", "a (1).csv", past)
    said = S.upload(j, snap, "Marc", "b.csv", CSV.encode())
    assert "1 matched to a sale" in said and "1 already counted" in said
    odd = CSV.replace("Type of Payment", "Something New").encode()
    assert "Nothing changed" in D.upload(j, snap, "Marc", "c.csv", odd)
    assert "minus" in D.upload(j, snap, "Marc", "d.csv", CSV.replace("-$14,005.00", "$14,005.00").replace("($14,740.00)", "$14,740.00").encode())


def test_the_reader_sends_the_payments_form(make):
    from jimmy import brain
    got = []
    b = object.__new__(brain.ClaudeBrain)
    b._call = lambda content, schema, system, **k: got.append((schema, system)) or {"lines": []}
    b.read_payments(b"a,b", "text/csv")
    schema, system = got[0]
    assert {"kind", "vin", "stock", "amount", "unapplied_funds", "paid_date", "reference", "description"} == set(
        schema["properties"]["lines"]["items"]["properties"]) and "Manheim" in system
