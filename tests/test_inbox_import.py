"""Emails that never reached Jimmy (Marc, Dec 22): what a teammate's own email does, and bringing old ones in."""
import io
import mailbox
import zipfile
from email.message import EmailMessage

from jimmy import inbox as I, inboximport as M
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inbox import _email, _in


def _msg(subject, text, sender, mid, date="Mon, 21 Dec 2026 10:25:00 -0500", labels="Inbox", pdf=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"], m["Message-ID"] = sender, "jimmy@glensideauto.com", subject, date, f"<{mid}>"
    m["X-Gmail-Labels"] = labels
    m.set_content(text)
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="bill.pdf")
    return m


def _zip(tmp_path, msgs):
    box = mailbox.mbox(str(tmp_path / "b.mbox"))
    for m in msgs:
        box.add(m)
    box.close()
    z = tmp_path / "takeout.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.write(tmp_path / "b.mbox", "Takeout/Mail/All mail.mbox")
    return z


def _team(j):
    return next(p for p in j.k.snapshot().team if p.email)


def _transport(j):
    c = next(c for c in j.k.snapshot().cars if c.id == "c2")
    return c, f"2 vehicles transport. Move Manheim to Salem\n$165 per vehicle.\n20 {c.model} {c.vin[-6:]}\n"


def test_teammates_own_email_goes_to_the_inbox_and_moves_nothing(make):
    j = make()
    p = _team(j)
    car, text = _transport(j)
    was = car.current_location
    _in(j, _email("2 vehicles transport", text, sender=p.email, name=p.name))
    r = I.rows(j, status=I.NEW)[0]
    assert r["why"] == f"from {p.name}" and "c2" in r["car_ids"]
    assert next(c for c in j.k.snapshot().cars if c.id == "c2").current_location == was
    assert not j.db.events("location_text_move")


def test_bare_number_needs_the_model_on_the_same_line(make):
    j = make()
    snap = j.k.snapshot()
    c = next(c for c in snap.cars if c.id == "c2")
    assert "c2" in I.match_cars(snap, f"20 {c.model} {c.vin[-6:]}")
    assert I.match_cars(snap, f"{c.model}\n{c.vin[-6:]}") == {}


def test_import_files_each_once_with_its_date_and_does_nothing(make, tmp_path):
    j = make()
    p = _team(j)
    _, text = _transport(j)
    _in(j, dict(_email("Already live", "hello", mid="pm-1"), Headers=[{"Name": "Message-ID", "Value": "<live@x>"}]))
    n_sms, n_mail = len(j.sms.sent), len(j.email.sent)
    z = _zip(tmp_path, [
        _msg("2 vehicles transport", text, p.email, "a@x"),
        _msg("Arbitration", "The buyer arbitrated VIN 1FMCU0F79JUA04790 URGENT", "Steve <steve@cox.example>", "b@x"),
        _msg("Invoice", "attached", "shop@vendor.example", "c@x", pdf=b"%PDF-1.4 INVOICE"),
        _msg("Already live", "hello", "ops@manheim.example", "live@x"),
        _msg("Your list", "from jimmy", "jimmy@glensideauto.com", "d@x"),
        _msg("Win", "a prize", "x@spam.example", "e@x", labels="Spam,Unread")])
    got = M.run(j, str(z), "takeout.zip", "Marc")
    assert (len(got["filed"]), got["already"], got["skipped"], got["bad"]) == (3, 1, 2, 0)
    M.read_all(j, got["filed"])
    r = I.get(j, got["filed"][0])
    assert r["status"] == I.NEW and r["ts"].isoformat().startswith("2026-12-21T15:25") and "c2" in r["car_ids"]
    assert I.get(j, got["filed"][2])["files"][0]["name"] == "bill.pdf"
    assert len(j.sms.sent) == n_sms and len(j.email.sent) == n_mail and not j.db.events("bill_received")
    assert not [e for i in got["filed"] for e in [I.get(j, i)] if (e["reading"] or {}).get("arb_done")]
    again = M.run(j, str(z), "takeout.zip", "Marc")
    assert not again["filed"] and again["already"] == 4 and len(I.rows(j)) == 4


def test_a_person_sends_an_old_bill_to_invoices(make, tmp_path):
    from jimmy import bills
    j = make()
    z = _zip(tmp_path, [_msg("Invoice", "attached", "shop@vendor.example", "c@x", pdf=b"%PDF-1.4 INVOICE")])
    eid = M.run(j, str(z), "takeout.zip", "Marc")["filed"][0]
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    assert "Invoices" in I.act(j, snap, sam, {"id": str(eid), "action": "bill"})
    assert len(bills.docs(j)) == 1 and I.get(j, eid)["status"] == I.NEW
    I.act(j, snap, sam, {"id": str(eid), "action": "bill"})
    assert len([d for d in bills.docs(j) if d["status"] != "duplicate"]) == 1


def test_owner_uploads_on_the_inbox_page(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    assert "Bring in old emails" in c.get("/dashboard/emails").text
    raw = io.BytesIO(bytes(_msg("Pickup", "Gate pass", "ops@manheim.example", "z@x")))
    r = c.post("/dashboard/emails/import", files={"file": ("one.eml", raw, "message/rfc822")}, follow_redirects=True)
    assert "1 email brought in" in r.text and I.rows(j)[0]["subject"] == "Pickup"


def test_photo_with_the_cars_only_in_the_email_is_there_to_check(make):
    from jimmy.brain import BillLine, BillReading
    j = make()
    p = _team(j)
    _, text = _transport(j)
    for mid, cars, status in (("k1", "", I.NEW), ("k2", "4821", I.AUTO)):
        j.brain.read_bill = lambda *a, cars=cars, **k: BillReading(
            doc_type="invoice", total=330.0, lines=[BillLine(car_id=cars, amount=330.0)])
        em = I.from_postmark(_email("2 vehicles transport", text, sender=p.email, name=p.name, mid=mid))
        j.handle_inbound("email", p.email, text, [(f"photo {mid}".encode(), "image/png")], email=em)
        r = I.rows(j)[0]
        assert r["status"] == status and "c2" in r["car_ids"]


def test_an_emailed_answer_with_a_signature_names_the_vendor(make):
    from jimmy import bills
    from jimmy.brain import BillLine, BillReading
    j = make()
    p = _team(j)
    j.brain.read_bill = lambda *a, **k: BillReading(doc_type="invoice", total=78.56, lines=[BillLine(car_id="4821", amount=78.56)])
    j.handle_inbound("email", p.email, "", [(b"bill", "image/png")], email=I.from_postmark(
        _email("Bill", "", sender=p.email, mid="n1")))
    assert bills.docs(j)[0]["status"] == "need_vendor"
    sig = "\n\n*Kevin R. Haslup*\n*Inventory Coordinator*\n*GLENSIDE*\n*Established 1949*\n*m* 813 508 0064\nkevin@glensideauto.com"
    # a new email about something else isn't the answer
    j.handle_inbound("email", p.email, "Gate code changed", [], email=I.from_postmark(
        _email("Gate", "Gate code changed", sender=p.email, mid="n2")))
    assert bills.docs(j)[0]["status"] == "need_vendor"
    j.handle_inbound("email", p.email, "Napa" + sig, [], email=I.from_postmark(
        _email("Re: Glenside Auto Sales", "Napa" + sig, sender=p.email, mid="n3")))
    assert bills.docs(j)[0]["vendor"] == "Napa"


def test_import_skips_one_already_forwarded_by_hand(make, tmp_path):
    j = make()
    fwd = ("---------- Forwarded message ---------\nFrom: Kevin Haslup <kevin@g.example>\nDate: Tue, Dec 22\n"
           "Subject: 2 vehicles transport\n\n2 vehicles transport. Manheim to Salem\n$165 per vehicle.")
    _in(j, _email("Fwd: 2 vehicles transport", fwd, sender="jimmy@glensideauto.com", mid="f1"))
    z = _zip(tmp_path, [
        _msg("2 vehicles transport", "2 vehicles transport. Manheim to Salem\n$165 per vehicle.", "kevin@g.example", "o1"),
        _msg("2 vehicles transport", "Two different cars, Salem to Manheim", "kevin@g.example", "o2")])
    got = M.run(j, str(z), "t.zip", "Marc")
    assert len(got["filed"]) == 1 and got["already"] == 1
