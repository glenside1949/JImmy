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


def test_every_html_page_has_the_icon(tmp_path, monkeypatch):
    """Walk every GET route Jimmy serves (made-up values for {params}); any page that comes back as
    HTML, including 403/404 pages, must carry the G49 icon tags. New pages are covered automatically."""
    import importlib
    import re
    monkeypatch.setenv("JIMMY_FAKE", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/all.db")
    import jimmy.app as appmod
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    from starlette.routing import Route
    c = TestClient(appmod.app, raise_server_exceptions=False)
    seen = 0
    for r in appmod.app.routes:
        if not isinstance(r, Route) or "GET" not in (r.methods or ()):
            continue
        path = re.sub(r"\{[^}:]+(:[^}]+)?\}", "x1", r.path)
        resp = c.get(path, headers={"accept": "text/html"}, follow_redirects=True)
        if resp.headers.get("content-type", "").startswith("text/html"):
            seen += 1
            assert 'rel="icon" href="/favicon.ico"' in resp.text, r.path
            assert resp.text.count('rel="icon" href="/favicon.ico"') == 1, r.path
    assert seen >= 10
