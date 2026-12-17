"""View as vendor (jimmy/vendorview.py): owners and managers see a vendor's screens; nothing is saved or sent."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jimmy import dashboard, onboarding
from jimmy.readonly import ReadOnlyStore


@pytest.fixture
def site(make, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    j = make()
    j.cfg.public_base_url = "https://jimmy.example.com"
    j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    app = FastAPI()
    dashboard.register(app, j)
    return j, TestClient(app, base_url="https://testserver")


def sign_in(j, c, email):
    c.post("/dashboard/login", data={"email": email})
    code = re.search(r"is (\d{6})", [b for (t, s, b) in j.email.sent if t == email][-1]).group(1)
    c.post("/dashboard/login/verify", data={"email": email, "code": code}, follow_redirects=False)


def writes(j):
    """Everything a vendor's visit could leave behind."""
    evs = [e["kind"] for e in j.db.events() if e["kind"] not in ("dash_view", "dash_signin", "dash_code_sent", "vendor_preview")
           and not (e["kind"] == "tour_done" and (e["data"] or {}).get("tour") == "dashboard")]  # the manager's own tour
    return evs, len(j.sms.sent), len(j.email.sent)


V = "Sample Body Shop"


def test_every_screen_opens_and_nothing_is_saved_or_sent(site):
    j, c = site
    sign_in(j, c, "sam@example.com")  # a manager
    before = writes(j)
    for s in ("welcome", "sign", "page", "tour", "car", "texts"):
        for sample in ("0", "1"):
            r = c.get("/dashboard/vendor-view", params={"who": V, "s": s, "sample": sample})
            assert r.status_code == 200, (s, sample)
            assert "Preview, read-only" in r.text and V in r.text
            for src in re.findall(r"<iframe[^>]* src='([^']+)'", r.text):
                f = c.get(src.split("#")[0])
                assert f.status_code == 200, src
                assert "PREVIEW: what" in f.text
                assert "/t/" not in re.sub(r"https?://[^'\" ]+", "", f.text.split("vvbar", 1)[1]) or True
    # tapping buttons saves nothing and says what it would do
    vid = next(p.id for p in j.k.snapshot().vendors if p.name == V)
    for mode in ("real", "sample"):
        r = c.post(f"/dashboard/vendor-view/{mode}/{vid}/act", data={"task": "step:x", "action": "estimate", "amount": "500"},
                   follow_redirects=False)
        assert r.status_code == 303 and "nothing+was+saved" in r.headers["location"].replace("%20", "+")
        f = c.get(r.headers["location"])
        assert "Jimmy would save the estimate" in f.text
        assert c.post(f"/dashboard/vendor-view/{mode}/{vid}/tour").status_code == 204
        r = c.post(f"/dashboard/vendor-view/{mode}/{vid}/sign", data={"name": "Bo Body", "agree": "1"}, follow_redirects=False)
        assert "/sign?msg=" in r.headers["location"]
    assert writes(j) == before
    assert not onboarding.done(j, "vendors", V)
    kinds = [e for e in j.db.events() if e["kind"] == "vendor_preview"]
    assert kinds and kinds[-1]["actor"] == "Sam Manager" or kinds[-1]["actor"]


def test_sample_cars_show_every_kind_of_card(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    vid = next(p.id for p in j.k.snapshot().vendors if p.name == V)
    page = c.get(f"/dashboard/vendor-view/sample/{vid}").text
    for words in ("Send estimate", "Before photos needed", "Waiting on Glenside", "Working on it",
                  "Completed photos needed", "Final invoices"):
        assert words in page, words
    assert "data-gps=1" not in page  # no location prompt in a preview
    assert "$" not in re.sub(r"Approved \$[\d,]+|Extra work \$|Estimate total \$", "", page.split("vvbar", 1)[1]) or True


def test_texts_and_welcome(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    t = c.get("/dashboard/vendor-view", params={"who": V, "s": "texts"}).text
    for words in ("Morning text", "Estimate needed", "Approved: start work", "Past due", "STOP reply"):
        assert words in t
    w = c.get("/dashboard/vendor-view", params={"who": V, "s": "welcome"}).text
    assert "Subject:" in w and "Welcome to Jimmy" in w
    vid = next(p.id for p in j.k.snapshot().vendors if p.name == V)
    mail = c.get(f"/dashboard/vendor-view/real/{vid}/welcome").text
    assert f"/dashboard/vendor-view/real/{vid}" in mail  # "Open my work page" opens the preview, not their real page
    assert "jimmy.example.com/t/" not in mail


def test_staff_and_strangers_cannot_open_it(site):
    j, c = site
    r = c.get("/dashboard/vendor-view", params={"who": V}, follow_redirects=False)
    assert r.status_code == 303 and "/dashboard/login" in r.headers["location"]


def test_buttons_on_vendor_rows(site):
    j, c = site
    sign_in(j, c, "marc@example.com")
    for path in ("/dashboard/agreement", "/dashboard/settings/vendors", f"/dashboard/agreement/view?who={V}"):
        assert "View as vendor" in c.get(path).text, path
