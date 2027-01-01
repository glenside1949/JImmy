"""Training videos (jimmy/training.py): public pages, files, and the links in welcome, to-do pages and Help."""
from html import escape

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import help as H
from jimmy import todo, training, welcome


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    app = FastAPI()
    training.register(app, j)
    return j, TestClient(app)


def test_pages_and_files_are_public(site):
    j, c = site
    for kind in ("team", "drivers", "process", "billing", "costs", "maildesk", "purchasearb", "salesarb", "carmoney", "titles", "dealjacket", "pendingsold", "mylist", "carpage", "board", "fixloc", "auction", "registerlist", "accrual", "notthere", "tofinish", "inventory", "people", "costspage", "invoices", "ownerhome", "map", "underwater", "crdrops", "crtracker", "statements", "manheim", "auctionsheet", "days", "locations", "scorecard", "ask", "builder", "teamasks", "covering", "settings", "roadmap", "profit", "consentpage", "agreementpage", "history", "helppage", "about", "pulled", "costreview", "auctionresults", "teamscore", "vendors"):
        r = c.get(f"/training/{kind}")
        assert r.status_code == 200 and escape(training.VIDEOS[kind]["title"]) in r.text
        assert f"{training.path(kind)}.mp4" in r.text and f"{training.path(kind)}.vtt" in r.text
        v = c.get(f"/training/{kind}.mp4", headers={"Range": "bytes=0-99"})
        assert v.status_code == 206 and len(v.content) == 100 and v.headers["content-type"] == "video/mp4"
        assert c.get(f"/training/{kind}.vtt").text.startswith("WEBVTT")
        assert c.get(f"/training/{kind}.jpg").headers["content-type"] == "image/jpeg"
        assert "Step-by-step guide" in r.text and escape(training.GUIDE[kind][0][0]) in r.text
    # The Mail Desk is now the Inbox (Marc, Dec 21): the new link and the old one both open it
    assert training.path("maildesk") == "/training/inbox"
    for name in ("inbox", "maildesk"):
        r = c.get(f"/training/{name}")
        assert r.status_code == 200 and "Inbox" in r.text and "Mail Desk" not in r.text
    assert c.get("/training/inbox.mp4", headers={"Range": "bytes=0-9"}).status_code == 206
    assert c.get("/training/nope").status_code == 404
    assert c.get("/training/team.py").status_code == 404
    assert c.get("/training/..%2Fapp.py").status_code == 404
    both = c.get("/training")
    assert both.status_code == 200 and "Team training" in both.text and "Vendor training" in both.text
    assert "/training/team.mp4" in both.text and "/training/vendors.mp4" in both.text
    assert both.text.count("Step-by-step guide") == len(training.VIDEOS)
    assert "Billing training" in both.text and "/training/billing.mp4" in both.text
    assert "Car process" in both.text and "/training/process.mp4" in both.text
    # vendors' page doesn't point them at the team-only car process video
    assert "/training/process" not in c.get("/training/vendors").text
    assert "/training/process" in c.get("/training/team").text


def test_voice_says_vin_as_a_word():
    """Marc, Dec 15: the voice says VIN as one word, not V-I-N. The voiceover text writes it "vin"."""
    import importlib.util, pathlib, re
    f = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "training-video" / "scenes.py"
    spec = importlib.util.spec_from_file_location("scenes", f)
    sc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sc)
    for v in (sc.VENDOR, sc.STAFF, sc.PROCESS, sc.BILLING):
        assert not any("VIN" in s["vo"] for s in v["scenes"])
    assert [t for t, _ in training.GUIDE["process"]] == [s["t"] for s in sc.PROCESS["scenes"] if not s.get("card")]
    assert training.GUIDE["billing"] == [(s["t"], s["c"]) for s in sc.BILLING["scenes"] if not s.get("card")]
    assert training.GUIDE["maildesk"] == [(s["t"], s["c"]) for s in sc.MAILDESK["scenes"] if not s.get("card")]
    assert not any("VIN" in s["vo"] for s in sc.MAILDESK["scenes"])
    assert training.GUIDE["costs"] == [(s["t"], s["c"]) for s in sc.KINTONECOSTS["scenes"] if not s.get("card")]
    # the money pages (Marc, Dec 21: "all pages should have a video")
    for kind, v in (("purchasearb", sc.PURCHASEARB), ("salesarb", sc.SALESARB), ("carmoney", sc.CARMONEY),
                    ("dealjacket", sc.DEALJACKET), ("mylist", sc.MYLIST), ("carpage", sc.CARPAGE), ("board", sc.BOARD),
                    ("fixloc", sc.FIXLOC), ("auction", sc.AUCTION), ("registerlist", sc.REGISTERLIST), ("accrual", sc.ACCRUAL), ("notthere", sc.NOTTHERE), ("tofinish", sc.TOFINISH), ("inventory", sc.INVENTORY), ("people", sc.PEOPLE), ("costspage", sc.COSTSPAGE),
                    ("invoices", sc.INVOICES), ("ownerhome", sc.OWNERHOME), ("map", sc.CARMAP),
                    ("underwater", sc.UNDERWATER), ("crdrops", sc.CRDROPS), ("crtracker", sc.CRTRACKER), ("carreports", sc.CARREPORTS), ("statements", sc.STATEMENTS), ("manheim", sc.MANHEIM),
                    ("auctionsheet", sc.AUCTIONSHEET), ("days", sc.DAYSPLIT), ("locations", sc.LOCSTATS),
                    ("scorecard", sc.SCORECARD), ("ask", sc.ASKPAGE), ("builder", sc.BUILDER),
                    ("teamasks", sc.TEAMASKS), ("covering", sc.COVERING), ("settings", sc.SETTINGSHOME), ("roadmap", sc.ROADMAP), ("profit", sc.PROFIT),
                    ("consentpage", sc.CONSENTPAGE), ("agreementpage", sc.AGREEMENTPAGE), ("history", sc.HISTORYLOG),
                    ("helppage", sc.HELPPAGE), ("about", sc.ABOUTPAGE), ("pulled", sc.PULLED), ("videostats", sc.VIDEOSTATS), ("titles", sc.TITLES), ("drivers", sc.DRIVERS), ("pendingsold", sc.PENDINGSOLD), ("costreview", sc.COSTREVIEW), ("auctionresults", sc.AUCTIONRESULTS), ("teamscore", sc.TEAMSCORE)):
        assert training.GUIDE[kind] == [(s["t"], s["c"]) for s in v["scenes"] if not s.get("card")]
        assert not any("VIN" in s["vo"] for s in v["scenes"])
        for s in v["scenes"]:
            assert not re.search(r"\d{3}[-. )]+\d{3}-\d{4}", s["vo"] + s.get("c", "") + s.get("s", ""))
    # no phone numbers in the billing video's words (Marc, Dec 15)
    for s in sc.BILLING["scenes"] + sc.KINTONECOSTS["scenes"]:
        assert not re.search(r"\d{3}[-. )]+\d{3}-\d{4}", s["vo"] + s.get("c", "") + s.get("s", ""))
        assert sc.PH not in s["vo"] and sc.JN not in s["vo"]


def test_welcome_links_the_right_video(site):
    j, _ = site
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    _, text, html = welcome.compose(j, vendor)
    assert "https://jimmy.example.com/training/vendors" in text and "/training/vendors.jpg" in html
    _, text, html = welcome.compose(j, staff)
    # a driver gets the driver video (Marc, Dec 22), the rest of the team the team one
    kind = "drivers" if staff.role == "Driver" else "team"
    assert f"https://jimmy.example.com/training/{kind}" in text and "/training/vendors" not in html
    staff.role = "Staff"
    _, text, html = welcome.compose(j, staff)
    assert "https://jimmy.example.com/training/team" in text and "/training/drivers" not in html


def test_drivers_get_their_own_video(site):
    """Marc, Dec 22: "I need a video for the drivers as I dont believe theyre using this"."""
    j, _ = site
    snap = j.k.snapshot()
    dan = snap.person("Dan Driver")
    assert training.kind_for(dan) == "drivers"
    page = todo.render(j, snap, dan, "/t/x")
    assert "/training/drivers" in page and "Drivers: find any car, say where it is" in page
    mine = H.help_page_body(j, dan, "/t/x/help", None)
    assert "/training/drivers.jpg" in mine and "/training/team.jpg" in mine and "/training/vendors" not in mine


def test_to_do_pages_and_help_show_the_video(site):
    j, _ = site
    snap = j.k.snapshot()
    vendor = next(p for p in snap.vendors)
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    page = todo.render(j, snap, vendor, "/t/x")
    assert "/training/vendors" in page and "Need help?" in page
    page = todo.render(j, snap, staff, "/t/y")
    assert "/training/team" in page and "Watch the" in page  # the card and the line in the Help box
    dash = H.help_page_body(j, staff, "/dashboard/help", None)
    assert "Training videos" in dash and "Team training" in dash and "Vendor training" in dash and "/training/team.jpg" in dash and "/training/vendors.jpg" in dash
    mine = H.help_page_body(j, staff, "/t/y/help", None)
    assert "/training/team.jpg" in mine and "/training/vendors" not in mine and "/training/process.jpg" in mine
    assert "/training/process.jpg" in dash
    assert "video" in H._fake_answer("is there a training video?").lower()


def test_billing_video_on_help_for_people_who_enter_costs(site):
    """Marc, Dec 17: a video for the billing team. People who can add costs see it on their Help page."""
    from jimmy import costs
    j, _ = site
    snap = j.k.snapshot()
    staff = next(p for p in snap.team if not costs.can_edit_costs(j, p))
    assert "/training/billing.jpg" not in H.help_page_body(j, staff, "/t/y/help", None)
    staff.role = "Billing"
    assert costs.can_edit_costs(j, staff)
    assert "/training/billing.jpg" in H.help_page_body(j, staff, "/t/y/help", None)
    assert "/training/billing.jpg" in H.help_page_body(j, staff, "/dashboard/help", None)


def test_billing_people_get_the_kintone_costs_video(site):
    """Marc, Dec 21: a billing video on entering costs now that the old Kintone ones are in Jimmy."""
    j, _ = site
    snap = j.k.snapshot()
    ben = snap.person("Ben Catanese")  # an owner can enter costs
    dan = snap.person("Dan Driver")
    assert "/training/costs" in training.section(ben, j=j) and "/training/billing" in training.section(ben, j=j)
    assert "/training/costs" not in training.section(dan, j=j)
    assert "/training/costs" in training.section(dan, both=True)


def test_money_pages_show_their_video(site):
    """Marc, Dec 21: "put the videos on the pages". Each money page links its own video."""
    from jimmy import arbitration, dealjacket, salearb, titles
    j, _ = site
    snap = j.k.snapshot()
    assert "/training/purchasearb" in arbitration.render(j, snap)
    assert "/training/salesarb" in salearb.render(j, snap)
    assert "/training/dealjacket" in dealjacket.render_body(j, snap, "")
    assert "/training/titles" in titles.render(j, snap)
    link = training.page_link("dealjacket")
    assert "Watch how this page works" in link and "/training/dealjacket.jpg" in link


def test_team_pages_show_their_video(site):
    """Marc, Dec 21: every page gets its own video, shown on the page."""
    from jimmy import carpage, fixloc
    j, _ = site
    snap = j.k.snapshot()
    staff = next(p for p in snap.team if (p.role or "").lower() not in ("owner", "manager"))
    car = snap.cars[0]
    assert "/training/carpage" in carpage.render(j, snap, car, carpage.path(j.cfg, car), staff, "x")
    assert "/training/fixloc" in fixloc.body(j, snap, staff, "/t/x/locations", "/t/x/locations")
    staff.role = "Parts"  # drivers get the driver video there instead
    assert "/training/mylist" in todo.render(j, snap, staff, "/t/x")
    vendor = snap.vendors[0]
    assert "/training/carpage" not in carpage.render(j, snap, car, carpage.path(j.cfg, car), vendor, "")
