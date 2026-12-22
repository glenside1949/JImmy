"""Dec 21 (Marc's inspector): every page opened from someone's Jimmy list has a bar
pinned at the top that goes back to that list."""
import importlib

from jimmy import board, carpage, shell, todo


def test_bar_added_once_after_body():
    html = "<!doctype html><html><head></head><body class=x><main>hi</main></body></html>"
    out = shell.add_back_bar(html, "/t/abc")
    assert out.index("jbackbar") > out.index("<body class=x>") and "href='/t/abc'" in out
    assert shell.add_back_bar(out, "/t/abc") == out


def test_back_bar_on_staff_pages(tmp_path, monkeypatch):
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p.db")
    monkeypatch.setenv("PHOTO_LOCAL_DIR", str(tmp_path / "ph"))
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    j = appmod.jimmy
    snap = j.k.snapshot()
    code = todo.page_link(j.cfg, snap.team[0].name, j.db).split("/t/")[1]
    car = carpage.path(j.cfg, snap.cars[0])
    # the car page (inspections live here) opened from the list
    r = c.get(f"{car}?me={code}")
    assert r.status_code == 200 and "jbackbar" in r.text and f"href='/t/{code}'" in r.text
    # the same car page with no list behind it: no bar
    assert "jbackbar" not in c.get(car).text
    # other pages opened from the list
    for sub in ("search", "auction", "locations", "help"):
        r = c.get(f"/t/{code}/{sub}")
        assert r.status_code == 200 and r.text.count("class=jbackbar") == 1, sub
    # the list itself has none
    assert "jbackbar" not in c.get(f"/t/{code}").text
    # the board's own code goes back to the board
    bc = todo.page_link(j.cfg, board.BOARD, j.db).split("/t/")[1]
    assert "Back to the board" in c.get(f"/t/{bc}/search").text
