"""Vendors' "Note to Glenside" on a job (Marc, Dec 18)."""
from jimmy import teamasks, todo


def test_vendor_note_goes_on_car_and_to_manager(make, clock):
    j = make()
    snap = j.k.snapshot()
    v = snap.person("Sample Body Shop")
    assert "Note to Glenside" in todo.render(j, snap, v, "/t/x")
    assert "Type your note" in todo.act(j, v, "step:s1", "vnote", {"vnote": "  "})
    msg = todo.act(j, v, "step:s1", "vnote", {"vnote": "Customer left a child seat in the back."})
    assert "Note sent" in msg
    car, s = j.k.snapshot().step("s1")
    rows = teamasks.car_comments(j, car.id)
    assert rows[-1]["author"] == "Sample Body Shop" and "child seat" in rows[-1]["body"]
    to_mgr = [m for m in j.db.messages() if m["person"] == s.owner and "note from Sample Body Shop" in (m["body"] or "")]
    assert to_mgr and "child seat" in to_mgr[-1]["body"]
    html = teamasks.thread_html(j, j.k.snapshot(), car, None, "", "/c", lambda ts: "")
    assert "vendor note" in html and "child seat" in html


def test_vendor_note_only_on_own_job(make):
    j = make()
    snap = j.k.snapshot()
    other = next(p for p in snap.vendors if p.name != "Sample Body Shop")
    assert "isn't on your list" in todo.act(j, other, "step:s1", "vnote", {"vnote": "hi"})
