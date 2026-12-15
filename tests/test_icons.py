from jimmy.icons import TAGS, add_tags


def test_add_tags_head_and_no_head():
    assert add_tags("<!doctype html><html><head><title>x</title>").startswith("<!doctype html><html><head>" + TAGS)
    assert add_tags("<!doctype html><meta name=viewport>").startswith("<!doctype html>" + TAGS)
    already = "<!doctype html><head><link rel=icon href=/x.png>"
    assert add_tags(already) == already
    assert add_tags('{"ok": true}') == '{"ok": true}'


def test_icons_served_and_on_every_page(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/i.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    c = TestClient(appmod.app)
    for path, ctype in [("/favicon.ico", "image/x-icon"), ("/apple-touch-icon.png", "image/png"),
                        ("/icon-192.png", "image/png"), ("/icon-512.png", "image/png"),
                        ("/favicon-32.png", "image/png")]:
        r = c.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith(ctype) and len(r.content) > 200
    m = c.get("/site.webmanifest").json()
    assert m["short_name"] == "Jimmy" and {i["src"] for i in m["icons"]} >= {"/icon-192.png", "/icon-512.png"}
    # sign-in page, a 404 page and a staff link page all carry the icon
    for path in ("/dashboard", "/no-such-page", "/t/badcode"):
        r = c.get(path, headers={"accept": "text/html"})
        if r.headers.get("content-type", "").startswith("text/html"):
            assert 'rel="icon" href="/favicon.ico"' in r.text, path
            assert 'rel="apple-touch-icon"' in r.text and r.headers["content-length"] == str(len(r.content))
    assert c.get("/health").json()["ok"]
