"""Emails that aren't invoices go to Office > Inbox for a person (Marc, Dec 19)."""
import base64

from jimmy import carpage, inbox as I, priority, teamasks, todo
from tests.test_dashboard import sign_in, site  # noqa: F401


def _email(subject, text, sender="ops@manheim.example", name="Manheim Ops", mid="m1", files=None):
    return {"MessageID": mid, "From": sender, "FromFull": {"Email": sender, "Name": name}, "Subject": subject,
            "TextBody": text, "StrippedTextReply": text.split("\n")[0], "Attachments": files or []}


def _in(j, data):
    em = I.from_postmark(data)
    body = data.get("StrippedTextReply") or data.get("TextBody") or ""
    return j.handle_inbound("email", em["from_addr"], body, [], email=em)


MISSING = ("Hi Glenside, after today's sale these cars were not at the auction: stock 4821 and VIN "
           "1FMCU0F79JUA04790. Please pick up or advise today.")


def test_unknown_sender_goes_to_inbox_with_cars_and_no_alert(make):
    j = make()
    _in(j, _email("Cars not here", MISSING))
    rs = I.rows(j, status=I.NEW)
    assert len(rs) == 1
    r = rs[0]
    assert r["why"] == "sender not on our lists" and r["subject"] == "Cars not here"
    assert set(r["car_ids"]) == {"c1", "c2"}
    assert "VIN 1FMCU0F79JUA04790" in r["car_how"]["c2"]
    assert r["reading"]["urgent"] and r["reading"]["suggestions"][0]["to_roles"] == ["Driver"]
    # no "message from unknown sender" text to Marc for every outside email
    assert not [b for to, b in j.sms.sent if "unknown sender" in b]
    # urgent: whoever checks emails (nobody has the role -> the escalation owner) gets one text
    assert [b for to, b in j.sms.sent if "URGENT email" in b and to == "+17175550201"]
    # the same email again (a Postmark retry) is not filed twice
    _in(j, _email("Cars not here", MISSING))
    assert len(I.rows(j)) == 1


def test_bare_numbers_are_not_matched_without_claude(make):
    j = make()
    snap = j.k.snapshot()
    assert I.match_cars(snap, "Total 4821 dollars, zip 4821") == {}
    assert I.match_cars(snap, "Stock #4821")["c1"].startswith("stock 4821")
    assert "c2" in I.match_cars(snap, "VIN ending JUA04790? vin: A04790")


def test_check_tick_suggestion_asks_drivers_and_notes_cars(make):
    j = make()
    _in(j, _email("Cars not here", MISSING))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    msg = I.act(j, snap, sam, {"id": str(r["id"]), "action": "do", "s0": "1", "car_c1": "1", "car_c2": "1"})
    assert "Filed to 4821, 4790" in msg and "Asked Dan" in msg
    r = I.get(j, r["id"])
    # stays open (In progress) until Dan answers and someone marks it resolved
    assert r["status"] == I.WAITING and r["handled_by"] == "Sam Manager" and I.waiting_on(j, r) == ["Dan Driver"]
    asks = teamasks.asks(j, to="Dan Driver", status="open")
    assert len(asks) == 1 and asks[0]["due"] == j.today().isoformat() and "4821" in asks[0]["text"]
    # top of Dan's list, urgent (due today)
    t = [t for t in todo.tasks_for(j, snap, snap.person("Dan Driver")) if t.id.startswith("ask:")]
    assert t and t[0].urgent
    # a note on each car's thread, without the sender's email address turning into an @ask
    notes = teamasks.car_comments(j, "c1")
    assert any("Email from Manheim Ops" in n["body"] and "#" + str(r["id"]) in n["body"] for n in notes)
    assert teamasks.car_comments(j, "c2")
    ben = snap.person("Ben Catanese")  # the checker (escalation owner): on his list until resolved
    mine = [t for t in todo.tasks_for(j, snap, ben) if t.id == f"inbox:{r['id']}"]
    assert mine and mine[0].title.startswith("Waiting on Dan") and not mine[0].urgent
    teamasks.answer(j, snap, snap.person("Dan Driver"), asks[0]["id"], "On the truck now")
    mine = [t for t in todo.tasks_for(j, snap, ben) if t.id == f"inbox:{r['id']}"]
    assert mine and mine[0].title.startswith("Everyone answered") and mine[0].urgent
    assert "On the truck now" in I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")
    assert I.act(j, snap, ben, {"id": str(r["id"]), "action": "resolve"}) == "Marked resolved."
    assert I.get(j, r["id"])["status"] == I.DONE
    assert not [t for t in todo.tasks_for(j, snap, ben) if t.id == f"inbox:{r['id']}"]
    assert I.act(j, snap, sam, {"id": str(r["id"]), "action": "do", "s0": "1"}).startswith("Already done")


def test_prompt_makes_a_plan_then_runs_only_after_do_it(make):
    j = make()
    _in(j, _email("Re: Friday", "These were not here after the sale: stock 4800"))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    msg = I.act(j, snap, sam, {"id": str(r["id"]), "action": "do", "car_c3": "1",
                               "prompt": "These cars are not at the auction. Send an alert to the drivers. "
                                         "Move it up on our to-do list"})
    assert "Check what Jimmy will do" in msg
    r = I.get(j, r["id"])
    assert r["status"] == I.NEW and len(r["plan"]) == 2
    assert {tuple(a["to"]) for a in r["plan"]} == {("Dan Driver",), ("Sam Manager",)}
    assert not teamasks.asks(j, status="open")  # nothing done yet
    assert "Jimmy will:" in I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")
    msg = I.act(j, snap, sam, {"id": str(r["id"]), "action": "confirm", "p0": "1", "p1": "1", "car_c3": "1"})
    assert I.get(j, r["id"])["status"] == I.WAITING and "Asked Dan; asked Sam" in msg
    assert teamasks.asks(j, to="Dan Driver", status="open") and teamasks.asks(j, to="Sam Manager", status="open")
    assert teamasks.asks(j, to="Dan Driver")[0]["car_id"] == "c3"


def test_add_car_and_dismiss_and_permissions(make):
    j = make()
    _in(j, _email("Title question", "Do you still have the white Camry?"))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    assert r["car_ids"] == []
    vendor = snap.person("Sample Body Shop")
    assert "Only owners" in I.act(j, snap, vendor, {"id": str(r["id"]), "action": "file"})
    sam = snap.person("Sam Manager")
    assert "No car with stock" in I.act(j, snap, sam, {"id": str(r["id"]), "action": "file", "add_car": "9999"})
    assert I.act(j, snap, sam, {"id": str(r["id"]), "action": "file", "add_car": "4800"}).startswith("Filed to 4800")
    assert I.get(j, r["id"])["car_ids"] == ["c3"]
    _in(j, _email("Newsletter", "Big sale this weekend", mid="m2"))
    r2 = I.rows(j, status=I.NEW)[0]
    assert "Set aside" in I.act(j, snap, sam, {"id": str(r2["id"]), "action": "dismiss"})
    assert I.get(j, r2["id"])["status"] == I.DISMISSED


def test_teammate_forward_goes_to_inbox_not_read_as_a_reply(make):
    j = make()
    fwd = ("FYI\n\n---------- Forwarded message ---------\nFrom: Ace Transport <dispatch@ace.example>\n"
           "Date: Fri\nSubject: pickup\n\nStock 4810 needs to be picked up at Jim's Body Shop.")
    out = _in(j, _email("Fwd: pickup", fwd, sender="sam@example.com", name="Sam Manager"))
    assert out and "Inbox" in out[0]
    r = I.rows(j)[0]
    assert r["sender"] == "Sam Manager" and r["why"] == "forwarded by Sam Manager" and r["car_ids"] == ["c4"]
    assert "Stock 4810" in r["body"]  # the whole forward is kept, not just Sam's "FYI"
    assert r["reading"]["original_from"].startswith("Ace Transport")


def test_vendor_reply_jimmy_handles_is_listed_as_handled(make):
    j = make()
    _in(j, _email("4790", "4790 done", sender="mech@example.com", name="Sample Mechanic"))
    rs = I.rows(j)
    assert len(rs) == 1 and rs[0]["status"] == I.AUTO and rs[0]["result"]
    assert not I.rows(j, status=I.NEW)


def test_texts_never_go_to_the_inbox(make):
    j = make()
    j.handle_inbound("sms", "+17175550999", "who is this")
    assert I.rows(j) == []


def test_read_only_mode_still_files_emails(make):
    j = make(read_only=True)
    _in(j, _email("4821 done", "4821 done", sender="mech@example.com", name="Sample Mechanic"))
    r = I.rows(j)[0]
    assert r["status"] == I.NEW and r["why"] == "read-only mode" and r["car_ids"] == ["c1"]
    # nothing sent in read-only
    assert not j.sms.sent


def test_not_a_bill_attachment_goes_to_inbox(make):
    j = make(read_only=True)
    pdf = base64.b64encode(b"GATE PASS release form").decode()
    data = _email("Gate pass", "Gate pass for stock 4830", files=[{"Name": "pass.png", "ContentType": "image/png",
                                                                  "Content": pdf}])
    em = I.from_postmark(data)
    j.handle_inbound("email", em["from_addr"], "Gate pass for stock 4830", [(b"GATE PASS release form", "image/png")],
                     email=em)
    r = I.rows(j)[0]
    assert r["why"] == "attachment isn't an invoice" and r["car_ids"] == ["c5"]
    assert r["files"][0]["key"] and j.photo_store.get(r["files"][0]["key"]) == b"GATE PASS release form"


def test_checker_role_gets_to_do_and_car_page_lists_it(make):
    j = make()
    _in(j, _email("Cars not here", MISSING))
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")  # no one has the role: the escalation owner
    ts = [t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("inbox:")]
    assert len(ts) == 1 and ts[0].group == I.GROUP and ts[0].urgent and "/emails#e" in ts[0].href
    ranked = priority.rank(j, snap, todo.tasks_for(j, snap, ben), ben)
    assert any(t.id.startswith("inbox:") for t in ranked)
    page = carpage.render(j, snap, snap.car("c1"), "/dashboard/car/x/y", viewer=ben)
    assert "Emails about this car" in page and "Cars not here" in page
    assert "Emails about this car" not in carpage.render(j, snap, snap.car("c1"), "/car/x/y",
                                                         viewer=snap.person("Sample Mechanic"))


def test_dashboard_page_and_staff_page(site):
    j, c, roles = site
    j.handle_inbound("email", "ops@manheim.example", MISSING,
                     email=I.from_postmark(_email("Cars not here", MISSING)))
    sign_in(j, c, roles["manager"].email)
    r = c.get("/dashboard/emails")
    assert r.status_code == 200 and "Cars not here" in r.text and "Tell Jimmy what to do" in r.text
    assert "Inbox" in c.get("/dashboard").text
    eid = I.rows(j)[0]["id"]
    r = c.post("/dashboard/emails", data={"id": str(eid), "action": "file", "car_c1": "1"}, follow_redirects=False)
    assert r.status_code == 303 and I.get(j, eid)["status"] == I.DONE


def test_staff_page_for_role_holder(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/ib.db")
    monkeypatch.setenv("JIMMY_INBOUND_EMAIL_SECRET", "e")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    data = _email("Cars not here", MISSING, mid="pm-1")
    assert c.post("/email/inbound?token=e", json=data).status_code == 200
    assert c.post("/email/inbound?token=e", json=data).status_code == 200  # retry
    assert len(I.rows(j)) == 1
    snap = j.k.snapshot()
    who = I.checkers(j, snap)[0]
    code = todo.code(j.cfg, who.name, j.db)
    r = c.get(f"/t/{code}/emails")
    assert r.status_code == 200 and "Cars not here" in r.text
    eid = I.rows(j)[0]["id"]
    r = c.post(f"/t/{code}/emails", data={"id": str(eid), "action": "dismiss"}, follow_redirects=False)
    assert r.status_code == 303 and I.get(j, eid)["status"] == I.DISMISSED
    other = next(p for p in snap.team if p.name not in {x.name for x in I.checkers(j, snap)}
                 and not I.can_check(j, p))
    assert c.get(f"/t/{todo.code(j.cfg, other.name, j.db)}/emails").status_code == 404


def test_send_to_someone_and_tag_until_resolved(make):
    j = make()
    _in(j, _email("Title problem", "The title for stock 4821 is missing a lien release."))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    sam, ben, marc = snap.person("Sam Manager"), snap.person("Ben Catanese"), snap.person("Marc Rubino")
    msg = I.act(j, snap, sam, {"id": str(r["id"]), "action": "send", "to": "Marc Rubino", "note": "Can you approve paying the lien?"})
    assert msg.startswith("Sent to Marc")
    assert [b for to, b in j.sms.sent if to == "+17175550202" and "needs you on an email" in b]
    t = [t for t in todo.tasks_for(j, snap, marc) if t.id == f"inbox:{r['id']}"]
    assert t and t[0].urgent and "approve paying the lien" in t[0].detail
    # Marc (not a checker role, but it was sent to him) answers with a comment and tags Joey
    assert "Sent to Joey" in I.act(j, snap, marc, {"id": str(r["id"]), "action": "comment",
                                                   "comment": "Yes, pay it. @Joey find the release"})
    r2 = I.get(j, r["id"])
    assert [a["name"] for a in I.assignees(r2, open_only=True)] == ["Joey Parts"]
    assert not [t for t in todo.tasks_for(j, snap, marc) if t.id == f"inbox:{r['id']}"]
    assert [b for to, b in j.sms.sent if to == "+17175550203" and "Marc Rubino answered" in b]  # Sam hears it
    # Joey answers; still open until someone presses Resolved
    I.act(j, snap, snap.person("Joey Parts"), {"id": str(r["id"]), "action": "comment", "comment": "Found it"})
    assert I.get(j, r["id"])["status"] == I.NEW
    assert [t for t in todo.tasks_for(j, snap, ben) if t.id == f"inbox:{r['id']}"]
    page = I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f")
    assert "Yes, pay it." in page and "Found it" in page and "Not right?" in page
    # someone not a checker and not sent it can't act
    assert I.act(j, snap, snap.person("Dan Driver"), {"id": str(r["id"]), "action": "resolve"}).startswith("Only")
    assert I.act(j, snap, ben, {"id": str(r["id"]), "action": "resolve", "note": "Lien paid"}) == "Marked resolved."
    assert "Lien paid" in I.get(j, r["id"])["result"]


def test_prompt_can_send_it_to_someone(make):
    j = make()
    _in(j, _email("Damage claim", "Stock 4800 arrived with a dent"))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    sam = snap.person("Sam Manager")
    I.act(j, snap, sam, {"id": str(r["id"]), "action": "do", "car_c3": "1", "prompt": "send it to Ben to approve the repair"})
    plan = I.get(j, r["id"])["plan"]
    assert plan == [{"kind": "assign", "to": ["Ben Catanese"], "text": "send it to Ben to approve the repair",
                     "stocks": ["4800"]}]
    msg = I.act(j, snap, sam, {"id": str(r["id"]), "action": "confirm", "p0": "1", "car_c3": "1"})
    assert "Sent to Ben" in msg and I.get(j, r["id"])["status"] == I.WAITING


def test_staff_page_for_someone_it_was_sent_to(make):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    j = make()
    _in(j, _email("Pickup", "Stock 4810 is ready at Ace"))
    r = I.rows(j)[0]
    snap = j.k.snapshot()
    app = FastAPI()
    I.register_staff(app, j)
    c = TestClient(app)
    dan = todo.code(j.cfg, "Dan Driver", j.db)
    assert c.get(f"/t/{dan}/emails").status_code == 404
    I.act(j, snap, snap.person("Sam Manager"), {"id": str(r["id"]), "action": "send", "to": "Dan Driver", "note": "Can you get it today?"})
    page = c.get(f"/t/{dan}/emails")
    assert page.status_code == 200 and "Pickup" in page.text
    assert c.post(f"/t/{dan}/emails", data={"id": str(r["id"]), "action": "comment", "comment": "Yes, 3 PM"},
                  follow_redirects=False).status_code == 303
    assert "Yes, 3 PM" in str(I.get(j, r["id"])["thread"])


def test_learns_from_past_and_can_handle_a_trusted_sender_alone(make):
    j = make()
    snap = j.k.snapshot()
    sam, ben = snap.person("Sam Manager"), snap.person("Ben Catanese")
    for n, stock in enumerate(("4821", "4790")):
        _in(j, _email("Pickup ready", f"Stock {stock} is ready for pickup at Ace", sender="dispatch@ace.example",
                      name="Ace", mid=f"a{n}"))
        r = I.rows(j, status=I.NEW)[0]
        assert r["sender_key"] == "dispatch@ace.example"
        I.act(j, snap, sam, {"id": str(r["id"]), "action": "do", "s0": "1", **{f"car_{i}": "1" for i in r["car_ids"]}})
    # third one: Jimmy saw how the team did it, and offers to handle these alone
    _in(j, _email("Pickup ready", "Stock 4800 is ready for pickup at Ace", sender="dispatch@ace.example", name="Ace",
                  mid="a2"))
    r = I.rows(j, status=I.NEW)[0]
    page = I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f", viewer=ben)
    assert "learned from <b>2</b> earlier emails" in page and "Let Jimmy handle these on its own" in page
    assert "Let Jimmy handle" not in I.body(j, snap, "/x", lambda c: "/car", lambda r, i: "/f",
                                            viewer=snap.person("Dan Driver"))
    assert "on its own" in I.act(j, snap, ben, {"id": str(r["id"]), "action": "trust"})
    # the next one from Ace runs by itself: listed under Jimmy handled, drivers asked
    before = len(teamasks.asks(j, to="Dan Driver"))
    _in(j, _email("Pickup ready", "Stock 4810 is ready for pickup at Ace", sender="dispatch@ace.example", name="Ace",
                  mid="a3"))
    last = I.rows(j)[0]
    assert last["status"] == I.WAITING and last["handled_by"] == "Jimmy" and "on its own" in last["why"]
    assert len(teamasks.asks(j, to="Dan Driver")) == before + 1
    # not sure (no car found): still a person
    _in(j, _email("Pickup ready", "A car is ready for pickup at Ace", sender="dispatch@ace.example", name="Ace", mid="a4"))
    assert I.rows(j)[0]["status"] == I.NEW
    assert I.auto_share(j) != "0%"
    assert "a person again" in I.act(j, snap, ben, {"id": str(I.rows(j)[0]["id"]), "action": "untrust"})


def test_owner_forward_goes_to_mail_desk_in_read_only_mode(make):
    # Marc, Dec 21: an owner (Prompt Permission) forwarded an email to jimmy@ and it never reached the
    # Inbox: read-only mode answered it as an Ask Jimmy question instead
    j = make(read_only=True)
    fwd = ("Please handle\n\n---------- Forwarded message ---------\nFrom: Ace Transport <dispatch@ace.example>\n"
           "Date: Mon\nSubject: pickup\n\nStock 4810 needs to be picked up at Jim's Body Shop.")
    _in(j, _email("Fwd: pickup", fwd, sender="marc@example.com", name="Marc Rubino"))
    rs = I.rows(j)
    assert len(rs) == 1 and rs[0]["sender"] == "Marc Rubino" and rs[0]["car_ids"] == ["c4"]
    assert "forwarded" in rs[0]["why"]


def test_owner_forward_goes_to_mail_desk_when_live(make):
    j = make()
    fwd = ("FW: see below\n\nFrom: Ace Transport <dispatch@ace.example>\nSent: Monday\nSubject: pickup\n\n"
           "Stock 4810 needs to be picked up at Jim's Body Shop.")
    out = _in(j, _email("FW: pickup", fwd, sender="marc@example.com", name="Marc Rubino"))
    assert out and "Inbox" in out[0]
    assert I.rows(j)[0]["why"] == "forwarded by Marc Rubino"


def test_owner_ask_by_email_in_read_only_is_still_an_ask(make):
    j = make(read_only=True)
    _in(j, _email("question", "Ask how many cars are in recon?", sender="marc@example.com", name="Marc Rubino"))
    assert I.rows(j) == []


def test_forwarded_arbitration_saying_located_goes_to_mail_desk_not_a_move(make):
    # Marc, Dec 21: a forwarded arbitration email ("the vehicle is located at ...") was read as a location text
    for ro in (True, False):
        j = make(read_only=ro)
        fwd = ("---------- Forwarded message ---------\nFrom: Manheim Arbitration <arb@manheim.example>\n"
               "Date: Mon\nSubject: Arbitration claim\n\nA buyer filed arbitration on stock 4810. The vehicle is "
               "located at Manheim PA. Please respond within 24 hours.")
        data = {**_email("Fwd: Arbitration claim", fwd, sender="marc@example.com", name="Marc Rubino"),
                "StrippedTextReply": ""}
        out = _in(j, data)
        assert not any("Moved" in o for o in out)
        rs = I.rows(j)
        assert len(rs) == 1 and rs[0]["why"] == "forwarded by Marc Rubino" and rs[0]["car_ids"] == ["c4"]


def test_whose_job_and_one_card_each(make):
    """Rob, Dec 26: "what action am I supposed to take ... I don't wanna close it out for the team"."""
    j = make()
    _in(j, _email("Cars not here", MISSING))
    _in(j, _email("Title question", "Do you still have the white Camry?", mid="m2"))
    snap = j.k.snapshot()
    ben, sam = snap.person("Ben Catanese"), snap.person("Sam Manager")  # Ben checks (escalation owner), Sam doesn't

    def html(p):
        return I.body(j, snap, "/dashboard/emails", lambda c: "/car", lambda r, i: "/f", viewer=p)
    h = html(ben)
    assert h.count("<div class=em ") == 2 and h.count("Yours to check.") == 2 and "To check (2)" in h
    h = html(sam)
    assert h.count("Ben checks this one.") == 2 and "For Ben to check (2)" in h and "Nothing here needs you" in h
    assert "Yours to check" not in h and "Resolved closes it for the whole team" in h
    r = I.rows(j)[0]
    I.act(j, snap, ben, {"id": str(r["id"]), "action": "send", "to": "Sam Manager", "note": "Do we?"})
    h = html(sam)
    assert "Needs you (1)" in h and "For Ben to check (1)" in h and "Ben Catanese needs you on this" in h
    # Resolved is for everyone: gone from the checker's list and the page
    I.act(j, snap, sam, {"id": str(r["id"]), "action": "resolve"})
    assert [x["id"] for x in I.rows(j, status=list(I.OPEN))] != [] and html(ben).count("Yours to check.") == 1
    assert not [t for t in todo.tasks_for(j, snap, ben) if t.id == f"inbox:{r['id']}"]
