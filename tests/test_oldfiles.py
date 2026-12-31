"""Files from before Jimmy could read every kind (Marc, Dec 30): read again, and only the plain ones applied, once."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from jimmy import billcom, bills, carmoney, costs, inboximport, oldfiles, papers
from jimmy import inbox as I

from .test_bills import BODY, DAN, _billing, sheet
from .test_dashboard import sign_in, site  # noqa: F401

WHEN = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
ACCORD = [("2019", "Honda", "Accord", "4821", 84.17, "high")]


def paper(kind="invoice", lines=ACCORD, tag="", vendor="eBay", when="2026-12-20", pad=True, **kw):
    d = json.loads(sheet(vendor=vendor, lines=lines, doc_type=kind, total=lines[0][4] if lines else None).split(b"BILLSHEET")[1])
    d.update(doc_date=when, handwritten=False, **kw)
    return (tag + ("." * oldfiles.SMALL if pad else "") + "BILLSHEET" + json.dumps(d)).encode()


@pytest.fixture
def j(make, clock):
    j = make()
    ready(j, clock)
    return j


def ready(j, clock):
    clock.set(2026, 12, 30, 12)
    j.db.put(billcom.KEY_ON, "1")
    j.db.put(billcom.KEY_ADDR, "bills@example.com") if hasattr(billcom, "KEY_ADDR") else None
    _billing(j)


def mail(j, *files, who="Dan Driver", subject="", body="", when=WHEN, mid="m1", why="forwarded"):
    p = j.k.snapshot().person(who)
    em = {"message_id": mid, "from_addr": f"{who}@example.com", "from_name": who, "subject": subject, "text": body, "ts": when,
          "files": [{"name": n, "ctype": c, "blob": b} for n, c, b in files]}
    return I.file(j, j.k.snapshot(), email=em, from_addr=em["from_addr"], body=body, sender=p, why=why, archive=True)


def pic(b, name="receipt.jpg"):
    return name, "image/jpeg", b


def scan(j):
    oldfiles.hourly(j)
    return oldfiles.rows(j)


def go(j):
    return oldfiles.apply(j, [r["id"] for r in oldfiles.rows(j, oldfiles.old_files.c.status == oldfiles.READY)], "Marc")


def quiet(j, before):
    return (len(j.sms.sent), len(j.email.sent)) == before


def sent(j):
    return len(j.sms.sent), len(j.email.sent)


def test_receipt_in_the_inbox_becomes_a_cost_only_after_the_button(j):
    was = sent(j)
    eid = mail(j, pic(paper(lines=[("", "", "", "", 84.17, "high")])), subject="4821")
    r = scan(j)[0]
    assert r["status"] == oldfiles.READY and "$84.17 to 4821 (Parts), eBay" in r["what"]
    assert not costs.lines(j) and not bills.docs(j)
    assert go(j) == {"applied": 1, "duplicate": 0, "person": 0}
    c = costs.lines(j, "c1")
    assert [(x["amount"], x["paid_to"], x["kind"], x["paid_on"]) for x in c] == [(84.17, "eBay", "Parts", "2026-12-20")]
    assert bills.docs(j)[0]["status"] == "filed" and quiet(j, was)
    assert "Added a cost" in I.get(j, eid)["thread"][-1]["text"] and I.get(j, eid)["status"] == I.NEW
    oldfiles.hourly(j)  # nothing found or added a second time
    assert len(oldfiles.rows(j)) == 1 and len(costs.lines(j)) == 1


def test_the_same_file_twice_and_the_same_receipt_twice(j):
    one, other = paper(doc_number="12-1"), paper(tag="x", doc_number="12-1")
    mail(j, pic(one))
    mail(j, pic(one), pic(other), mid="m2")
    assert len(scan(j)) == 2
    assert go(j) == {"applied": 1, "duplicate": 1, "person": 0} and len(costs.lines(j)) == 1


def test_not_on_top_of_a_cost_somebody_typed(j):
    car = j.k.snapshot().car("c1")
    costs.add(j, car, "Bev", {"kind": "Parts", "paid_by": costs.VENDOR_BILL, "paid_to": "Ebay", "amount": "84.17", "on": ""})
    mail(j, pic(paper()))
    r = scan(j)[0]
    assert r["status"] == oldfiles.DUP and "already has a $84.17" in r["what"]


@pytest.mark.parametrize("when,got,words", [("2026-12-17", WHEN, "before"), (None, WHEN, "no date"),
                                            ("2026-12-20", WHEN - timedelta(days=9), "before"), ("2026-12-29", WHEN, "after the day")])
def test_dates_that_may_already_be_in_kintone_wait_for_a_person(j, when, got, words):
    mail(j, pic(paper(when=when)), when=got)
    r = scan(j)[0]
    assert r["status"] == oldfiles.PERSON and words in r["what"]
    assert oldfiles.apply(j, [r["id"]], "Marc")["applied"] == 0 and not costs.lines(j)


def test_unpaid_old_bill_waits_for_a_person_before_billcom(j):
    was = sent(j)
    car = j.k.snapshot().car("c1")
    mail(j, pic(paper(vendor="Sample Body Shop", paid="unpaid", lines=[("2019", "Honda", "Accord", "4821", 311.0, "high")])))
    r = scan(j)[0]
    if r["status"] != oldfiles.READY:
        pytest.fail(r["what"])
    go(j)
    d = bills.docs(j)[0]
    assert d["status"] == "filed" and costs.lines(j, car.id)[0]["amount"] == 311.0
    assert "older bill" in billcom.blocker(j, d) and not billcom.waiting(j) and not billcom.blocker(j, d, force=True)
    billcom.send_waiting(j, "Marc", j.k.snapshot())
    assert not billcom.sends(j) and quiet(j, was)
    assert all(x["flag_seen_by"] for x in bills.lines(j, doc_id=d["id"]))
    assert "Send to Bill.com</button>" in billcom.doc_card(j, d, "/x", "", True)


def test_old_estimates_statements_payments_and_strangers_are_left_alone(j):
    was = sent(j)
    mail(j, pic(paper("estimate", vendor="Sample Body Shop")), pic(paper("statement", tag="s")), pic(paper("payment", tag="p")),
         pic(paper("arbitration", tag="a")), ("list.xlsx", "application/octet-stream", b"PK123"))
    mail(j, pic(paper(tag="z")), who="Nobody Known", mid="m2")
    rs = scan(j)
    assert len(rs) == 6 and {r["status"] for r in rs} == {oldfiles.PERSON}
    assert not next(r for r in rs if "isn't on our lists" in r["what"])["reading"]
    assert not j.db.estimates() and not bills.docs(j) and quiet(j, was)


def test_a_logo_is_never_read_and_a_photo_has_nothing_to_add(j):
    mail(j, ("logo.png", "image/png", b"tiny"), pic(paper("vehicle_photo", lines=())))
    assert [r["status"] for r in scan(j)] == [oldfiles.NOTHING]


def test_title_and_buyers_order_go_in_their_boxes_once(j):
    mail(j, pic(paper("title")), pic(paper("title", tag="b")), pic(paper("purchase", tag="c", glenside_is="buyer")),
         pic(paper("title", tag="d", lines=())), why=inboximport.WHY)
    assert sorted(r["status"] for r in scan(j)) == ["person", "ready", "ready", "ready"]
    got = go(j)
    assert got["applied"] == 2 and got["duplicate"] == 1
    assert sorted(d["kind"] for d in carmoney.docs(j, "c1")) == ["buyers_order", "title"]
    assert not costs.lines(j) and not j.db.get(papers.ASK_KEY + "dan driver")


def test_old_text_with_a_title_and_one_waiting_for_its_vendor(make, clock):
    j = make()
    clock.set(2026, 12, 22, 12)
    title = paper("title", lines=())
    j.handle_inbound("sms", DAN, "", media=[(title, "image/jpeg")])
    d = bills.docs(j)[0]
    bills._upd(j, bills.bill_docs, d["id"], status="not_a_bill", message="4821")  # as the old version kept it
    new = json.loads(paper(vendor="Unheard Of Glass", category="Service", paid="paid").split(b"BILLSHEET")[1])
    new["handwritten"] = True
    j.handle_inbound("sms", DAN, "4821", media=[(b"BILLSHEET" + json.dumps(new).encode(), "image/jpeg")])
    w = bills.docs(j)[-1]
    assert w["status"] == "need_vendor"
    new["handwritten"] = False  # the new reading knows it's printed
    j.photo_store.put(w["storage_key"], b"BILLSHEET" + json.dumps(new).encode(), "image/jpeg")
    ready(j, clock)
    was = sent(j)
    assert sorted(r["status"] for r in scan(j)) == ["ready", "ready"], [r["what"] for r in oldfiles.rows(j)]
    assert go(j)["applied"] == 2
    assert [x["paid_to"] for x in costs.lines(j, "c1")] == ["Unheard Of Glass"]
    assert [x["kind"] for x in carmoney.docs(j, "c1")] == ["title"] and len(bills.docs(j)) == 2
    assert bills.doc(j, w["id"])["status"] == "filed" and quiet(j, was)


def test_invoice_filed_before_receipts_became_costs(make, clock, monkeypatch):
    j = make()
    clock.set(2026, 12, 22, 12)
    monkeypatch.setattr(costs, "from_doc", lambda *a: "")
    j.handle_inbound("sms", DAN, "", media=[(paper(), "image/jpeg")])
    monkeypatch.undo()
    assert bills.docs(j)[0]["status"] == "filed" and not costs.lines(j)
    ready(j, clock)
    assert scan(j)[0]["status"] == oldfiles.READY
    assert go(j)["applied"] == 1 and len(costs.lines(j, "c1")) == 1


def test_reading_stops_at_its_limit_and_a_failed_read_is_tried_twice(j, monkeypatch):
    mail(j, *[pic(paper(tag=str(n), doc_number=str(n))) for n in range(3)])
    oldfiles.hourly(j, most=2)
    assert oldfiles.counts(j)[oldfiles.FOUND] == 1
    oldfiles.hourly(j, limit=2)
    assert oldfiles.counts(j)[oldfiles.FOUND] == 1

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(j.brain, "read_bill", boom)
    oldfiles.hourly(j)
    assert oldfiles.counts(j)[oldfiles.FOUND] == 1
    oldfiles.hourly(j)
    assert "couldn't read" in oldfiles.rows(j, oldfiles.old_files.c.status == oldfiles.PERSON)[0]["what"]


def test_new_files_are_not_old_ones(j):
    mail(j, pic(paper()), when=oldfiles.BEFORE + timedelta(minutes=1))
    assert not scan(j)


def test_the_page_is_for_owners_and_the_button_adds_the_ticked_ones(site, clock, monkeypatch):
    j, c, roles = site
    ready(j, clock)
    mail(j, pic(paper(doc_number="1")), pic(paper(tag="b", doc_number="2", lines=[("2018", "Ford", "Escape", "A04790", 60.0, "high")])))
    scan(j)

    class Now:
        def __init__(self, target, daemon):
            self.start = target
    monkeypatch.setattr(oldfiles.threading, "Thread", Now)
    assert c.get(oldfiles.PATH, follow_redirects=False).status_code == 303
    sign_in(j, c, "boss@example.com")
    assert "2 ready to add" in c.get("/dashboard/emails").text
    page = c.get(oldfiles.PATH).text
    assert page.count("name=id value") == 2 and "Add the ticked ones" in page
    r = oldfiles.rows(j)[0]
    assert c.get(f"{oldfiles.PATH}/{r['id']}/file").status_code == 200
    assert "Tick at least one" in c.post(oldfiles.PATH, data={"action": "apply"}).text
    assert c.post(oldfiles.PATH, data={"action": "apply", "id": str(r["id"])}).status_code == 200
    assert oldfiles.counts(j) == {"applied": 1, "ready": 1} and len(costs.lines(j)) == 1
    assert "1 added" in c.get(oldfiles.PATH).text


def test_the_page_is_hidden_from_a_manager(site, clock):
    j, c, roles = site
    ready(j, clock)
    sign_in(j, c, roles["manager"].email)
    assert c.get(oldfiles.PATH).status_code == 404 and "Old files" not in c.get("/dashboard/emails").text
