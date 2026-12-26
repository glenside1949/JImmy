"""Emails and texts about the same thing share one Inbox card (Marc, Dec 26)."""
from jimmy import inbox as I, inboxchain as C, teamasks, todo
from tests.test_inbox import _email, _in


def _reply(subject, text, mid, to="", **kw):
    d = _email(subject, text, mid=mid, **kw)
    d["Headers"] = [{"Name": "Message-ID", "Value": f"<{mid}>"}] + (
        [{"Name": "In-Reply-To", "Value": f"<{to}>"}, {"Name": "References", "Value": f"<zzz> <{to}>"}] if to else [])
    return d


def _html(j, snap, p):
    return I.body(j, snap, "/dashboard/emails", lambda c: "/car", lambda r, i: f"/f/{r['id']}/{i}", viewer=p)


def test_a_reply_joins_the_card_and_one_resolved_closes_it(make):
    j = make()
    _in(j, _reply("Cars not here", "Stock 4821 was not at the auction. Please pick up.", "a1"))
    _in(j, _reply("Re: Cars not here", "Also stock 4790. Please pick up.", "a2", to="a1"))
    assert [r["status"] for r in reversed(I.rows(j))] == [I.NEW, I.JOINED]
    root = I.rows(j, status=I.NEW)[0]
    assert root["message_id"] == "a1" and set(root["car_ids"]) == {"c1", "c2"}
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    h = _html(j, snap, ben)
    assert h.count("<div class=em ") == 1 and "2 messages" in h and "To check (1)" in h
    assert h.index("Stock 4821 was not") < h.index("Also stock 4790")  # in order
    assert len([t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("inbox:")]) == 1
    # a page opened before it joined can't work on the wrong card
    child = I.rows(j, status=I.JOINED)[0]
    assert "another card" in I.act(j, snap, ben, {"id": str(child["id"]), "action": "resolve"})
    I.act(j, snap, ben, {"id": str(root["id"]), "action": "resolve"})
    assert not I.rows(j, status=list(I.OPEN)) and not [t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("inbox:")]
    # a reply after it's closed starts a new card that says how the last one ended
    _in(j, _reply("Re: Cars not here", "Any news on 4821?", "a3", to="a2"))
    h = _html(j, snap, ben)
    assert "To check (1)" in h and "Follows an email that was closed</b> by Ben Catanese" in h


def test_a_text_and_an_email_join_when_claude_says_so_and_the_same_car_alone_does_not(make):
    j = make()
    _in(j, _email("Title", "The title for stock 4821 is missing.", mid="b1"))
    _in(j, _email("Pickup", "Stock 4821 is ready, please pick up.", mid="b2"))
    assert len(I.rows(j, status=I.NEW)) == 2
    j.handle_inbound("sms", "+17175550201", "the bank mailed it, same as 4821", media=[(b"PHOTO", "image/jpeg")])
    got = I.rows(j, status=I.JOINED)
    assert len(got) == 1 and got[0]["subject"].startswith("Text from ")


def test_new_message_after_someone_worked_on_it(make):
    j = make()
    _in(j, _reply("Cars not here", "Stock 4821 was not at the auction. Please pick up.", "a1"))
    root = I.rows(j)[0]
    snap = j.k.snapshot()
    ben, dan = snap.person("Ben Catanese"), snap.person("Dan Driver")
    I.act(j, snap, ben, {"id": str(root["id"]), "action": "do", "s0": "1", "car_c1": "1"})
    from datetime import timedelta
    was = j.now()
    j.now = lambda: was + timedelta(hours=1)
    _in(j, _reply("Re: Cars not here", "Also stock 4790, please pick up.", "a2", to="a1"))
    root = I.get(j, root["id"])
    assert root["status"] == I.NEW and len(root["reading"]["suggestions"]) == 2
    h = _html(j, snap, ben)
    assert "New message</span>" in h and "name=s1 " in h and "name=s0 " not in h  # the one that ran isn't offered again
    t = [t for t in todo.tasks_for(j, snap, ben) if t.id.startswith("inbox:")]
    assert len(t) == 1 and t[0].title.startswith("New message on") and "Still waiting on Dan" in t[0].detail
    I.act(j, snap, ben, {"id": str(root["id"]), "action": "do", "s1": "1", "car_c1": "1", "car_c2": "1"})
    assert len(teamasks.asks(j, to=dan.name, status="open")) == 2
    assert "New message</span>" not in _html(j, snap, ben)


def test_split_and_combine(make):
    j = make()
    _in(j, _reply("Cars not here", "Stock 4821 was not at the auction. Please pick up.", "a1"))
    _in(j, _reply("Re: Cars not here", "Stock 4790 needs a title. Please pick up.", "a2", to="a1"))
    snap = j.k.snapshot()
    ben, dan = snap.person("Ben Catanese"), snap.person("Dan Driver")
    root, kid = I.rows(j, status=I.NEW)[0], I.rows(j, status=I.JOINED)[0]
    assert "can work on" in I.act(j, snap, dan, {"id": str(kid["id"]), "action": "split"})
    assert "Split off" in I.act(j, snap, ben, {"id": str(kid["id"]), "action": "split"})
    root, kid = I.get(j, root["id"]), I.get(j, kid["id"])
    assert root["car_ids"] == ["c1"] and kid["car_ids"] == ["c2"] and kid["status"] == I.NEW and kid["chain"] is None
    assert root["reading"]["summary"] == "Cars not here"
    # a page still open from before: the split message's suggestion does nothing here
    assert "Tick a suggestion" in I.act(j, snap, ben, {"id": str(root["id"]), "action": "do", "s1": "1", "car_c1": "1"})
    assert "Same thing as another card?" in _html(j, snap, ben)
    # combined from either card, the older one keeps it, with what was said on both
    I.act(j, snap, ben, {"id": str(kid["id"]), "action": "comment", "comment": "Title is coming"})
    assert "Combined" in I.act(j, snap, ben, {"id": str(root["id"]), "action": "combine", "with": str(kid["id"])})
    root = I.get(j, root["id"])
    assert I.get(j, kid["id"])["chain"] == root["id"] and set(root["car_ids"]) == {"c1", "c2"}
    assert root["thread"][-1]["text"] == "Title is coming"


def test_claude_down_and_the_ones_already_there(make):
    j = make()

    def down(**kw):
        raise RuntimeError("down")
    real, j.brain.same_thing = j.brain.same_thing, down
    _in(j, _email("Gate pass 4821", "Gate pass for stock 4821", mid="d1"))
    _in(j, _email("RE: Gate pass 4821", "Here it is again", mid="d2"))
    _in(j, _email("Something else", "Hello", mid="d3"))
    assert sorted(r["status"] for r in I.rows(j)) == [I.JOINED, I.NEW, I.NEW]
    # Inbox emails from before cards were put together are compared once
    for r in I.rows(j):
        I._upd(j, r["id"], status=I.NEW, chain=None)
    j.brain.same_thing = real
    _in(j, _email("Fwd: gate pass", "same as 4821", mid="d4", sender="x@y.example"))
    assert I.rows(j)[0]["status"] == I.JOINED
    I._upd(j, I.rows(j)[0]["id"], status=I.NEW, chain=None)
    assert C.catch_up(j, j.k.snapshot()) == 1
    assert C.catch_up(j, j.k.snapshot()) == 0


def test_checking_one_arbitration_leaves_the_card_open(make):
    j = make()
    _in(j, _reply("Cars not here", "Stock 4821 was not at the auction.", "a1"))
    _in(j, _reply("Re: Cars not here", "See below", "a2", to="a1"))
    kid = I.rows(j, status=I.JOINED)[0]
    I._upd(j, kid["id"], reading={**kid["reading"], "arb": {"side": "sale"},
                                  "arb_done": {"side": "sale", "id": 0, "text": "Sales ARB updated.", "new": False}})
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")
    assert "Checked: it&#x27;s right" in _html(j, snap, ben) or "Checked: it's right" in _html(j, snap, ben)
    assert "rest of this card" in I.act(j, snap, ben, {"id": str(kid["id"]), "action": "arb_ok"})
    assert I.get(j, kid["id"])["status"] == I.JOINED and len(I.rows(j, status=I.NEW)) == 1
