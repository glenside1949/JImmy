"""Owner and manager dashboard: sign in by emailed code, roles, logging, pages."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard


@pytest.fixture
def site(make):
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.cfg.owner_emails = ["boss@example.com"]
    snap = j.k.snapshot()
    team = j.k.team if hasattr(j.k, "team") else []
    roles = {}
    for i, p in enumerate(team):
        p.email = f"person{i}@example.com"
        roles[p.role.lower()] = p
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    return j, c, roles


def _code(j, to):
    sent = [b for (t, s, b) in j.email.sent if t == to.lower()]
    return re.search(r"is (\d{6})", sent[-1]).group(1)


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = _code(j, email)
    return c.post("/dashboard/login/verify", data={"email": email, "code": code}, follow_redirects=False)


def test_needs_sign_in(site):
    j, c, _ = site
    r = c.get("/dashboard/search?q=x", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/dashboard/login?next=")
    assert c.get("/", follow_redirects=False).headers["location"] == "/dashboard"


def test_bootstrap_owner_signs_in_and_sees_everything(site):
    j, c, _ = site
    r = sign_in(j, c, "Boss@Example.com")
    assert r.status_code == 303 and r.headers["location"] == "/dashboard/home"
    assert dashboard.COOKIE in r.cookies or dashboard.COOKIE in c.cookies
    for path in ("/dashboard/home", "/dashboard", "/dashboard/search?q=a", "/dashboard/map", "/dashboard/vendors",
                 "/dashboard/people", "/dashboard/cover", "/dashboard/auction", "/dashboard/asks", "/dashboard/my",
                 "/dashboard/activity", "/dashboard/activity?show=texts&days=30", "/dashboard/owner"):
        page = c.get(path)
        assert page.status_code == 200, path
        assert "class=dnav" in page.text and "Since 1949!" in page.text, path
        assert "/t/" not in re.sub(r"<code>.*?</code>", "", page.text), path  # every link stays in the dashboard
    kinds = [e["kind"] for e in j.db.events()]
    assert "dash_code_sent" in kinds and "dash_signin" in kinds and "dash_view" in kinds


def test_manager_has_no_owner_pages(site):
    j, c, roles = site
    mgr = roles.get("manager")
    if mgr is None:
        pytest.skip("fixture has no manager")
    assert sign_in(j, c, mgr.email).headers["location"] == "/dashboard"
    assert c.get("/dashboard").status_code == 200
    assert "Owner settings" not in c.get("/dashboard").text
    for path in ("/dashboard/home", "/dashboard/owner", "/dashboard/activity"):
        assert c.get(path).status_code == 404
    # demote on the sheet: locked out on the next click
    mgr.role = "Staff"
    assert c.get("/dashboard", follow_redirects=False).status_code == 303


def test_unknown_email_gets_no_code_and_same_page(site):
    j, c, _ = site
    r = c.post("/dashboard/login", data={"email": "stranger@example.com"})
    assert "Check your email" in r.text
    assert not [x for x in j.email.sent if x[0] == "stranger@example.com"]
    assert j.db.events("dash_denied")


def test_wrong_code_expiry_and_one_use(site):
    j, c, _ = site
    c.post("/dashboard/login", data={"email": "boss@example.com"})
    code = _code(j, "boss@example.com")
    bad = "000000" if code != "000000" else "111111"
    for _ in range(dashboard.CODE_TRIES):
        assert c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": bad}).status_code == 400
    # locked after too many tries, even with the right code
    assert c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code}).status_code == 400
    c.post("/dashboard/login", data={"email": "boss@example.com"})
    code = _code(j, "boss@example.com")
    assert c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code},
                  follow_redirects=False).status_code == 303
    c.cookies.clear()
    assert c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code}).status_code == 400


def test_code_rate_limit(site):
    j, c, _ = site
    for _ in range(dashboard.CODES_PER_HOUR + 2):
        c.post("/dashboard/login", data={"email": "boss@example.com"})
    assert len([x for x in j.email.sent if x[0] == "boss@example.com"]) == dashboard.CODES_PER_HOUR


def test_sign_out_and_sign_out_everywhere(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    cookie = c.cookies.get(dashboard.COOKIE)
    c.post("/dashboard/logout")
    c.cookies.set(dashboard.COOKIE, cookie)
    assert c.get("/dashboard", follow_redirects=False).status_code == 303  # old cookie no longer works
    sign_in(j, c, "boss@example.com")
    c.post("/dashboard/owner", data={"action": "signout_all"})
    assert c.get("/dashboard", follow_redirects=False).status_code == 303


def test_forged_cookie_rejected(site):
    j, c, _ = site
    import base64
    c.cookies.set(dashboard.COOKIE, base64.urlsafe_b64encode(b"boss@example.com|9999999999|0.0|abc").decode())
    assert c.get("/dashboard", follow_redirects=False).status_code == 303


def test_edits_are_logged_with_who(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    car = j.k.snapshot().cars[0]
    from jimmy import carpage
    path = "/dashboard" + carpage.path(j.cfg, car)
    assert c.get(path).status_code == 200
    r = c.post(path + "/act", data={"action": "comment", "body": "Looks good"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(path)
    e = j.db.events("dash_edit")[-1]
    assert e["person"] == "Boss" and e["car_id"] == car.id and e["data"]["email"] == "boss@example.com"
    assert "Looks good" in c.get("/dashboard/activity?show=edits").text or j.db.events("page_action")


def test_safe_next(site):
    j, c, _ = site
    c.post("/dashboard/login", data={"email": "boss@example.com"})
    code = _code(j, "boss@example.com")
    r = c.post("/dashboard/login/verify", data={"email": "boss@example.com", "code": code, "next": "//evil.com"},
               follow_redirects=False)
    assert r.headers["location"] == "/dashboard"


def test_phone_layout_cards_and_menu(site):
    from jimmy.dashboard import cardify
    t = cardify("<table><tr><th>Car</th><th>Model &amp; Trim</th><th>Due</th><th>Why</th></tr>"
                "<tr><td>4904</td><td class=num>Malibu</td><td></td><td>late</td></tr></table>")
    assert "class=rt" in t and "<tr class=rh>" in t
    assert "data-label='Model &amp; Trim' class=num" in t and "data-label='Why'" in t
    small = "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
    assert cardify(small) == small  # narrow tables stay tables
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/auction").text
    # computer: sidebar with icons and the open page marked; phone: bottom tab bar + chips for the section's pages
    assert "class=dnav " in page and "<a class='s on' href='/dashboard/auction'" in page  # Auction list is under Office
    tabs = page.split("class=dtabs")[1].split("</nav>")[0]  # phone: most-used pages by role, then More
    assert [t for t in ("Home", "Board", "My list", "Asks", "Map", "More") if f"<span>{t}</span>" in tabs] == \
        ["Home", "Board", "Asks", "Map", "More"] and "<a class='on' href='#more'>" in tabs  # owner with no list
    assert "id=more class=dmore" in page and "<h4>Settings</h4>" in page
    # computer: the sidebar can be minimized to an icon rail, remembered on this device
    assert "class=dcolt onclick='jimmyCol()'" in page and "localStorage.setItem" in page
    assert "html.dcol body{padding-left:76px" in page and "@media screen and (min-width:1100px){" in page
    assert "data-tip='Home'" in page  # one-page section: name shows on hover when minimized
    css = page.split("<style>", 1)[1]
    assert css.index(".dmore,.dmore:target{display:none}") < css.index("@media screen and (max-width:760px)")
    assert "<div class=dsub>" in page and "href='/dashboard/auction' aria-current=page>Auction list</a>" in page
    assert "class=skel" in page and "min-height:44px" in page  # skeleton loading + 44px tap targets
    assert "table class" in page or "class=rt" in page
    # Settings holds sign out on a phone; managers never see owner-only sections
    assert "class=out method=post action='/dashboard/logout'" in c.get("/dashboard/people").text


def test_board_columns_swipe_and_empty_states(site):
    from jimmy import boardcols, shell
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard").text
    assert "<div class=cols data-move=" in page and "Cars by step" in page and "scroll-snap-type:x mandatory" in page
    cols = boardcols.columns(j.k.snapshot())
    assert cols and all(cars for _, cars in cols)
    names = [n for n, _ in cols]
    assert names == sorted(names, key=lambda n: (n == boardcols.READY, boardcols._rank(n)))
    assert boardcols._initials("Sample Body Shop") == "SB" and boardcols._initials("") == "?"
    e = shell.empty("check", "All done", "Nothing <b>here</b>", ("Go", "/x?a=1&b=2"), good=True)
    assert "empty-st good" in e and "&lt;b&gt;" in e and "href='/x?a=1&amp;b=2'" in e


def test_pending_cars_are_not_on_the_recon_board(site):
    """Pending = sold, waiting on payment: not in recon, so not in any column, count or list on the
    board (Marc, Dec 26), even with work, a vendor waiting on us or a final check still open."""
    from jimmy import board, boardcols, priority, todo, tv
    from jimmy.models import IN_STOCK, PENDING, recon_only
    j, c, _ = site
    snap = j.k.snapshot()
    in_stock = [x for x in snap.cars if x.status == IN_STOCK]
    p = in_stock[0]
    p.status, p.off_track, p.days_behind = PENDING, "Yes", 3
    cols = boardcols.columns(snap)
    assert sum(len(v) for _, v in cols) == len(in_stock) - 1 and all(p not in v for _, v in cols)
    assert p not in recon_only(snap).cars and p in snap.cars
    html = boardcols.html(j, snap, move="/x")
    assert "Pending" not in html and f"STK {p.stock}<" not in html
    page = board.render(j, snap)
    assert f"<b>{len(in_stock) - 1}</b>cars in recon" in page and "pending sale" not in page.lower()
    assert all(todo._task_car(j, snap, t) is not p for _, t in priority.everyone(j, snap, limit=500))
    d = tv.data(j, snap)
    assert p not in d["recon"] and all(r[0] is not p for r in d["waiting"])
    assert "pending sale" not in tv.body(j, snap)


def test_owner_hides_fields_from_vehicle_details_and_search(site):
    from types import SimpleNamespace as N
    from jimmy import carpage, search
    j, c, _ = site
    j.kintone_raw = N(codes=["Trim", "Purchase_Price", "Keys"], used={}, sample={"Trim": "EX-L", "Purchase_Price": "8500",
                                                                                  "Keys": "2"}, labels=lambda: {})
    sign_in(j, c, "boss@example.com")
    assert c.get("/dashboard/car-details", follow_redirects=False).headers["location"] == "/dashboard/owner#fields"
    page = c.get("/dashboard/owner").text
    assert "id=fields" in page and "Inventory fields" in page
    assert "Fields shown in All vehicle details (3 of 3)" in page and "nothing is deleted" in page
    r = c.post("/dashboard/owner", data={"action": "hide_fields", "show": ["Trim", "Keys"]}, follow_redirects=False)
    assert r.status_code == 303
    assert j.cfg.hidden_fields == {"Purchase_Price"}
    car = j.k.snapshot().cars[0]
    car.details = {"Trim": "EX-L", "Purchase_Price": "8500"}
    html = carpage.vehicle_details(j, car, None)
    assert "EX-L" in html and "8500" not in html
    assert "8500" not in search._hay(car) and "ex-l" in search._hay(car)
    assert r.headers["location"].startswith("/dashboard/owner")
    assert "Fields shown in All vehicle details (2 of 3)" in c.get("/dashboard/owner").text
    search.HIDDEN = set()


def test_auction_sheet_page_pdf_and_settings_owner_only(site):
    j, c, roles = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/auction-sheet?sale=2026-12-18")
    assert page.status_code == 200 and "Auction sheet for Fri 12/18/2026" in page.text and "Sold Price" in page.text
    assert "class=dnav" in page.text and "/dashboard/car/" in page.text
    pdf = c.get("/dashboard/auction-sheet.pdf?sale=2026-12-18")
    assert pdf.content[:4] == b"%PDF" and "12-18-26 Auction Sheet.pdf" in pdf.headers["content-disposition"]
    r = c.post("/dashboard/auction-sheet", data={"action": "to", "to": "a@example.com, b@example.com",
                                                 "read_only_ok": "1"}, follow_redirects=False)
    assert r.status_code == 303 and "Saved" in r.headers["location"].replace("%20", " ")
    assert "a@example.com, b@example.com" in c.get("/dashboard/auction-sheet").text
    c.post("/dashboard/auction-sheet", data={"action": "send_me", "sale": "2026-12-18"})
    assert any(to == "boss@example.com" and "Auction sheet" in s for to, s, _ in j.email.sent)
    mgr = roles.get("manager")
    if mgr is not None:
        c.post("/dashboard/logout")
        c.cookies.clear()
        sign_in(j, c, mgr.email)
        assert c.get("/dashboard/auction-sheet").status_code == 404


def test_menu_is_grouped_and_owner_pages_stay_owner_only():
    from types import SimpleNamespace as N
    from jimmy.dashboard import MENU, NAV, User, nav, visible
    assert [name for name, _ in MENU] == ["Home", "Cars", "Office", "Reports", "Team", "Settings", "Help"]
    assert [lbl for _, lbl, _ in dict(MENU)["Cars"]] == ["Recon board", "Inventory", "Add a car", "Map", "Fix locations", "Cars to update"]  # Marc, Dec 21, 22 and 30
    assert ("/auction", "Auction list", False) in dict(MENU)["Office"]
    reports = dict(MENU)["Reports"]
    assert ("/auction-sheet", "Auction sheet", True) in reports  # Marc, Dec 13: auction sheet under Reports
    assert len({p for p, _, _ in NAV}) == len(NAV)  # every page once
    owner = User("o@x.com", N(name="Olive"), "Owner", True, prompt=True)
    mgr = User("m@x.com", N(name="Max"), "Manager", True, prompt=False)
    assert [s[0] for s in visible(owner)] == ["Home", "Cars", "Office", "Reports", "Team", "Settings", "Help"]
    assert [s[0] for s in visible(mgr)] == ["Cars", "Office", "Reports", "Team", "Settings", "Help"]  # no Home, Help for everyone
    assert [lbl for _, lbl, _ in dict((n, i) for n, i, _ in visible(mgr))["Settings"]] == ["Settings home", "People", "Text consent", "Vendor agreement"]
    assert [lbl for _, lbl, _ in dict(MENU)["Settings"]] == ["Settings home", "People", "Text consent", "Vendor agreement", "Roadmap", "History log"]
    assert "/search" not in {p for p, _, _ in NAV}  # Find a car is the search box in the blue bar
    bar = nav(mgr, "")
    for owner_only in ("/dashboard/home", "/dashboard/owner", "/dashboard/activity", "/dashboard/auction-sheet",
                       "/dashboard/ask"):
        assert f"href='{owner_only}'" not in bar
    bar = nav(owner, "/auction-sheet")
    assert "<div class='g on'><a class='s on' href='/dashboard/auction-sheet'" in bar  # Reports is the open section
    assert "<div class=dsub>" in bar and "href='/dashboard/auction-sheet' aria-current=page>Auction sheet" in bar
    assert bar.count("href='/dashboard/settings'") == 3  # sidebar section link + pop-out + the phone's More sheet
    assert "href='/dashboard/owner'" not in bar  # the one long page is under Settings > Advanced now
    assert "<div class='g on'><a class='s on' href='/dashboard'" in nav(mgr, "/search")  # Find a car = Cars
    tabs = nav(mgr, "").split("class=dtabs")[1].split("</nav>")[0]  # manager: no Home, Map moves up
    assert "<span>Home</span>" not in tabs and "<a class='on' href='/dashboard' aria-current=page>" in tabs
    assert "<span>Map</span>" in tabs and tabs.count("<a ") == 5


def test_find_a_car_box_in_blue_bar(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    for path in ("/dashboard", "/dashboard/map", "/dashboard/auction-sheet", "/dashboard/people"):
        page = c.get(path).text
        head = page[page.index("<header"):page.index("</header>")]
        assert head.startswith("<header class=has-ds") and "class=dsearch action='/dashboard/search'" in head, path
    assert "Find a car" in c.get("/dashboard/search?q=body").text


def test_render_owner_kept_as_owner_when_roles_move_into_jimmy(site):
    """Dec 15: roles live in Jimmy. On the first sign-in after that change, a Render-listed
    owner whose row says Manager is saved as Owner on People (once), so nobody loses access."""
    j, c, roles = site
    mgr = roles.get("manager") or next(iter(roles.values()))
    mgr.role = "Manager"
    j.cfg.owner_emails = [mgr.email]
    j.db.put("roles:env_adopted", "")  # as on the day this shipped
    from jimmy.readonly import ReadOnlyStore
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)  # production lays People edits over the team (wiring.build)
    sign_in(j, c, mgr.email)
    assert c.get("/dashboard/owner").status_code == 200
    assert j.k.snapshot().person(mgr.name).role == "Owner"  # saved on People, not just a Render override
    assert [e for e in j.db.events("role_change") if e["person"] == mgr.name]
    assert "Inventory fields" in c.get("/dashboard/owner").text


def test_every_setting_lives_on_owner_settings(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/owner").text
    for anchor in ("id=kintone", "id=fields", "id=auction", "id=ask", "id=signin", "id=links"):
        assert anchor in page, anchor
    assert "Monthly cap" in page and "Send to" in page
    assert "Monthly cap" not in c.get("/dashboard/ask").text
    sheet = c.get("/dashboard/auction-sheet?sale=2026-12-18").text
    assert "name=to " not in sheet and "/dashboard/settings/reports#auction" in sheet
    r = c.post("/dashboard/auction-sheet", data={"action": "to", "to": "a@example.com", "back": "owner"},
               follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard/owner")
    r = c.post("/dashboard/ask/settings", data={"cap": "75", "back": "owner"}, follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard/owner")


def test_inventory_fields_always_pickable_and_apply(site):
    from types import SimpleNamespace as N
    j, c, _ = site
    calls = []
    j.kintone_raw = N(codes=[], used={}, sample={}, form_codes=["MMR_at_Purchase", "Purchase_Price"],
                      labels=lambda: {"MMR_at_Purchase": "MMR at Purchase"}, refresh_fields=lambda: calls.append(1))
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/owner").text
    assert "<details class=card id=fields>" in page and "MMR at Purchase (MMR_at_Purchase)" in page
    r = c.post("/dashboard/owner", data={"action": "apply_fields", "mmr": "MMR_at_Purchase",
                                         "show": ["MMR_at_Purchase", "Purchase_Price"]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#fields") and calls
    page = c.get("/dashboard/owner").text
    assert "Applied" in page and "Found 2 fields" in page and "<details class=card id=fields open>" in page
    assert j.cfg.field_picks["mmr"] == "MMR_at_Purchase" and j.cfg.hidden_fields == set()
    j.kintone_raw.form_codes = []  # Kintone unreachable later: the saved list still shows
    assert "MMR_at_Purchase" in c.get("/dashboard/owner").text


def test_fields_found_from_one_record_when_form_refused(tmp_path):
    import httpx
    from jimmy.config import Config
    from jimmy.kintone import RealKintone

    def handler(req):
        if req.url.path == "/k/v1/app/form/fields.json":
            return httpx.Response(403, json={"message": "no permission"})
        if "limit 1" in req.url.params.get("query", "") and "status" not in req.url.params.get("query", ""):
            return httpx.Response(200, json={"records": [{"$id": {"value": "9"}, "MMR_at_Purchase": {"type": "NUMBER", "value": "9000"},
                                                          "Stock": {"type": "SINGLE_LINE_TEXT", "value": "S9"}}]})
        return httpx.Response(200, json={"records": []})
    cfg = Config()
    cfg.kintone_car_app, cfg.kintone_steps_app = "7", ""
    k = RealKintone(cfg, client=httpx.Client(base_url="https://x.invalid", transport=httpx.MockTransport(handler)))
    k.labels()
    assert "403" in k.form_error and k.form_codes == []
    assert k.probe_fields() == ["MMR_at_Purchase", "Stock"] and k.sample["MMR_at_Purchase"] == "9000"


def test_settings_home_groups_status_checklist_and_search(site):
    """Marc, Dec 15: re-lay out Settings so it's easy to use. Owners: grouped cards with status,
    a launch checklist and search; each card opens a short page with only that group's settings."""
    j, c, roles = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/settings").text
    for title in ("People &amp; access", "Kintone &amp; Jimmy Lists", "Texting &amp; consent", "Estimate approvals",
                  "Auction sheet &amp; Ask Jimmy", "Security &amp; history"):
        assert title in page, title
    assert "Launch checklist" in page and "id=sq" in page and "class='st st-" in page
    assert "All owner settings on one page" in page
    groups = {"people": ("id=signin", "id=links"), "connections": ("id=kintone", "id=sheet", "id=fields"),
              "texting": ("id=consent", "id=texting"), "approvals": ("id=approvals",),
              "reports": ("id=auction", "id=ask"), "security": ("id=signout", "id=signins")}
    for key, anchors in groups.items():
        r = c.get(f"/dashboard/settings/{key}")
        assert r.status_code == 200, key
        for a in anchors:
            assert a in r.text, (key, a)
        assert "All settings" in r.text  # way back to the home
    assert "Monthly cap" in c.get("/dashboard/settings/reports").text
    assert "Twilio webhook" not in c.get("/dashboard/settings/reports").text  # texting check lives under Texting
    assert c.get("/dashboard/settings/nope").status_code == 404


def test_saving_from_a_settings_group_comes_back_to_it(site):
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    ref = {"referer": "https://testserver/dashboard/settings/reports"}
    r = c.post("/dashboard/ask/settings", data={"cap": "75", "back": "owner"}, headers=ref, follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard/settings/reports?msg=")
    r = c.post("/dashboard/owner", data={"action": "approval_rules"}, follow_redirects=False,
               headers={"referer": "https://testserver/dashboard/settings/approvals"})
    assert r.headers["location"].startswith("/dashboard/settings/approvals?msg=") and r.headers["location"].endswith("#approvals")
    r = c.post("/dashboard/owner", data={"action": "read_only_on"}, follow_redirects=False)  # from the long page
    assert r.headers["location"].startswith("/dashboard/owner")
    r = c.post("/dashboard/owner", data={"action": "read_only_on"}, follow_redirects=False,
               headers={"referer": "https://evil.example/dashboard/settings/people"})  # other sites: ignored
    assert r.headers["location"].startswith("/dashboard/owner")


def test_manager_settings_home_shows_only_what_they_can_open(site):
    j, c, roles = site
    mgr = roles["manager"]
    sign_in(j, c, mgr.email)
    page = c.get("/dashboard/settings").text
    assert "People &amp; access" in page and "Texting &amp; consent" in page
    for hidden in ("Kintone &amp; Jimmy Lists", "Estimate approvals", "Security &amp; history", "Launch checklist",
                   "All owner settings", "/dashboard/settings/people", "Texting check"):
        assert hidden not in page, hidden
    for key in ("people", "connections", "texting"):
        assert c.get(f"/dashboard/settings/{key}").status_code == 404


def test_private_links_have_view_copy_and_a_warned_new_link(site):
    """Marc, Dec 15: a clickable View that opens the link in a new tab, and New link warns first."""
    import html as _h
    j, c, roles = site
    sign_in(j, c, "boss@example.com")
    page = c.get("/dashboard/settings/people").text
    links = page[page.index("id=links"):]
    joey = next(p for p in j.k.snapshot().team if p.name not in ("",))
    from jimmy import todo
    full = todo.page_link(j.cfg, joey.name, j.db)
    assert full.startswith("https://jimmy.example.com/t/")
    assert f"href='{full}' target=_blank" in _h.unescape(links)  # the real link, not a shortened dashboard path
    assert f"data-url='{full}'" in _h.unescape(links) and ">Copy</button>" in links
    assert f"This resets {joey.name}'s link. If they saved or bookmarked the old one, it will stop working." \
        in _h.unescape(links) and "onsubmit='return confirm(this.dataset.warn)'" in links


def test_car_card_status_and_days_sitting(make):
    """Marc, Dec 16: tiles show on track / at risk / off track and days sitting."""
    from datetime import timedelta

    from jimmy import boardcols as B
    j = make()
    snap = j.k.snapshot()
    today = j.today()
    c = next(x for x in snap.cars if x.status == "IN STOCK" and x.open_steps())
    s = c.open_steps()[0]
    c.off_track, c.target_sale = "No", today + timedelta(days=10)
    s.due, s.planned_due, s.drop_off = today + timedelta(days=5), None, today - timedelta(days=3)
    c.purchase_date = today - timedelta(days=21)
    assert B.status(j, c)[0] == B.ON
    assert B.days_in_step(j, c) == 3 and B.days_in_stock(j, c) == 21 and B.stock_tone(21) == "red"
    s.due = today + timedelta(days=1)
    assert B.status(j, c) == (B.RISK, "Step due tomorrow") and B.step_tone(j, c) == "yel"
    s.due = today - timedelta(days=1)
    assert B.status(j, c) == (B.RISK, "Step past due") and B.step_tone(j, c) == "red"
    c.off_track, c.days_behind = "Yes", 4
    assert B.status(j, c) == (B.OFF, "4 days behind")
    html, _ = B._card(j, c, "")
    assert "STK" in html and "mk off" in html and "3d in step" in html and "21d in stock" in html
    assert "need" in B.html(j, snap) and "attention" in B.html(j, snap)


def test_auction_people_costs_invoices_show_their_video(site):
    """Marc, Dec 21: every page gets its own training video, shown on the page."""
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    for path, kind in (("/dashboard/auction", "auction"), ("/dashboard/auction/register", "registerlist"), ("/dashboard/auction/missing", "notthere"), ("/dashboard/inventory", "inventory"), ("/dashboard/people", "people"),
                       ("/dashboard/costs", "costspage"), ("/dashboard/bills", "invoices"), ("/dashboard/home", "ownerhome"),
                       ("/dashboard/map", "map"), ("/dashboard/underwater", "underwater"), ("/dashboard/crdrops", "crdrops"), ("/dashboard/crs", "crtracker"), ("/dashboard/carreports", "carreports"),
                       ("/dashboard/statements", "statements"), ("/dashboard/manheim", "manheim"), ("/dashboard/accrual", "accrual"), ("/dashboard/auction-sheet", "auctionsheet"),
                       ("/dashboard/days", "days"), ("/dashboard/locations", "locations"), ("/dashboard/vendors", "scorecard"),
                       ("/dashboard/ask", "ask"), ("/dashboard/reports/builder", "builder"), ("/dashboard/asks", "teamasks"),
                       ("/dashboard/cover", "covering"), ("/dashboard/settings", "settings"), ("/dashboard/consent", "consentpage"),
                       ("/dashboard/agreement", "agreementpage"), ("/dashboard/activity", "history"),
                       ("/dashboard/help", "helppage"), ("/dashboard/about", "about")):
        r = c.get(path)
        assert r.status_code == 200 and f"/training/{kind}" in r.text, path


def test_menu_fits_a_short_wide_screen(site):
    """iPad held sideways (Marc, Dec 27): with Office open the menu ran off the bottom of the screen, so Reports,
    Team, Settings, Help and Sign out couldn't be reached. Only the open section's pages scroll now."""
    j, c, _roles = site
    sign_in(j, c, "boss@example.com")
    h = c.get("/dashboard/titles").text
    assert ".dnav .g{position:relative;flex:none}" in h
    assert ".dnav .g.on .pg{min-height:0;overflow-y:auto" in h
    assert h.index("</nav><script>(function(){var n=document.querySelector('.dnav')") < h.index("class=dtabs")
    # the hidden Sold and Voided ticks on a car's page must not widen the page
    from jimmy import carstatus
    assert ".stbox #stsold,.stbox #stvoid{position:absolute;width:1px;height:1px" in carstatus.CSS
