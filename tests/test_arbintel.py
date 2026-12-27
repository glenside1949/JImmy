"""Jimmy ARB Intel: a buyer's claim against the car's records and the arbitration policy (Marc, Dec 23)."""
import io
from datetime import date

import pytest

from jimmy import arbintel as A, arbpages as P, carreports as R, salearb as S
from jimmy.models import SOLD, Car, Person, Step
from jimmy.readonly import ReadOnlyStore
from tests.test_carreports import FAX, FakeDrive, _cr
from tests.test_dashboard import sign_in, site  # noqa: F401
from tests.test_inspections import _fake
from tests.test_soldcar import like_kintone

VIN = "1GC0KUEG4FZ518737"
CR = _cr(VIN, [("Transfer Case", "Noisy"), ("Hood", "Dent")], grade="3.1", light="yellow", announcements=["Transfer case noise"])
PRICE = 15725


def _answer(**kw):
    return {"claim": "Transfer case is noisy", "synopsis": "We bought it with a noisy transfer case.", "known": "yes",
            "known_why": "The condition report lists it.", "worked_on": "no", "worked_why": "No step or invoice for it.",
            "disclosed": "unclear", "disclosed_why": "We don't have the announcements.",
            "rules": [{"where": "Section V.1", "says": "Known defects must be disclosed.", "means": "We knew.", "helps": "buyer"}],
            "verdict": "valid", "verdict_why": "We knew about it and can't show we announced it.",
            "find_out": ["What was announced in the lane"], "next_steps": ["Pull the lane video"], **kw}


@pytest.fixture
def claude():
    """Counts the checks, keeps what Claude was sent, and answers or fails as told."""
    class C:
        sent, answer, down = [], _answer(), False

        def __init__(self):
            self.sent = []

        def __call__(self, **kw):
            if self.down:
                raise RuntimeError("overloaded")
            self.sent.append(kw)
            kw["usage"].update({"in": 40000, "out": 1500})
            return self.answer
    return C()


def _sold(j, monkeypatch, claude, claim=None):
    """A car that sold and left the stock list, with a claim on it."""
    like_kintone(monkeypatch)
    j.drive = FakeDrive()
    if not isinstance(j.k, ReadOnlyStore):
        j.k = ReadOnlyStore(j.cfg, j.db, j.k)
    j.brain.check_arbitration = claude
    j.manheim_get = lambda url: ""  # no test reads the real site
    _fake(j).cars.append(Car(id="gone", stock="518737", vin=VIN, year="2015", make="Chevrolet", model="Silverado", status=SOLD,
                             purchase_date=date(2026, 12, 1), sold_date=date(2026, 12, 18), source="Garden Spot", buyer="Ben Catanese",
                             purchase={"light": "Yellow Light"},
                             steps=[Step(id="s1", car_id="gone", type="Mechanical", vendor="Rob Newton", status="Complete", completed=date(2026, 12, 8),
                                         notes="Front brakes")]))
    S.put(j, VIN, {"sale_on": "2026-12-18", "arb_on": "2026-12-19", "outcome": S.PENDING, "reason": "Transfer case noise",
                   "reason_type": "Mechanical", "sale_price": PRICE, **(claim or {})}, "Jimmy")
    return next(r for r in S.rows(j, VIN))["id"]


def _text(j, sid):
    return A.records_text(j, S.get(j, sid), A.gather(j, j.k.snapshot(), S.get(j, sid)))


def test_a_sold_cars_records_are_found_by_vin(make, monkeypatch, claude):
    j = make()
    sid = _sold(j, monkeypatch, claude)
    j.drive.add("cr", f"Condition_Report_{VIN}.pdf", CR)
    j.drive.add("carfax", f"CARFAX {VIN}.pdf", {**FAX, "vin": VIN})
    R.sync(j)
    assert all(not r["reading"] for r in R.rows(j))  # nobody read them: the car isn't in stock
    before = {r["id"]: r["status"] for r in R.rows(j)}
    text = _text(j, sid)
    for want in ("Transfer Case: Noisy", "Announced: Transfer case noise", "Damage reported 1/27/24", "Bought 12/1/26 from Garden Spot",
                 "Light: Yellow Light", "Mechanical by Rob Newton: done 12/8/26. Front brakes", "What the buyer says: Transfer case noise",
                 "on day 2, 12/19/26"):
        assert want in text, want
    assert {r["id"]: r["status"] for r in R.rows(j)} == before  # if it comes back it's filed as usual
    n = len(j.drive.downloads)
    _text(j, sid)
    assert len(j.drive.downloads) == n  # read once
    assert str(PRICE) not in text and "15,725" not in text and "under $50,000" in text


def test_what_is_missing_is_said_not_guessed(make, monkeypatch, claude):
    j = make()
    sid = _sold(j, monkeypatch, claude)
    miss = " | ".join(A.gather(j, j.k.snapshot(), S.get(j, sid))["missing"])
    for want in ("Condition report we bought it on", "Carfax", "Our check-in", "Our final inspection", "The condition report it sold on",
                 "What was actually announced"):
        assert want in miss, want
    S.put(j, "1C4PJMBS8EW157054", {"arb_on": "2026-12-19", "outcome": S.PENDING, "reason": "Engine noise"}, "Jimmy")
    r = S.rows(j, "1C4PJMBS8EW157054")[0]
    facts = A.gather(j, j.k.snapshot(), r)
    assert "no record with this VIN" in facts["missing"][0]
    assert A.check(j, j.k.snapshot(), r["id"]).startswith(A.NAME)


def test_checked_once_until_something_changes(make, monkeypatch, claude):
    j = make()
    sid = _sold(j, monkeypatch, claude)
    assert "checked=1" in A.hourly(j) and "checked=0" in A.hourly(j) and len(claude.sent) == 1
    assert claude.sent[0]["policy"].startswith(b"%PDF") and "10 calendar days" in claude.sent[0]["auction_rules"]
    j.drive.add("cr", f"Condition_Report_{VIN}.pdf", CR)
    R.sync(j)
    A.hourly(j)
    assert len(claude.sent) == 2
    A.check(j, j.k.snapshot(), sid, "Boss", force=True)
    assert len(claude.sent) == 3
    S.update(j, sid, "Boss", {"outcome": S.DENIED})
    assert A.due(j) == []


def test_closed_and_old_claims_wait_for_a_person(make, monkeypatch, claude):
    j = make()
    _sold(j, monkeypatch, claude, {"outcome": S.WITHDREW})
    S.put(j, "1C4PJMBS8EW157054", {"arb_on": "2026-01-05", "outcome": S.PENDING}, "Jimmy")
    assert A.due(j) == [] and "checked=0" in A.hourly(j) and not claude.sent


def test_a_failed_check_keeps_the_last_good_one(make, monkeypatch, claude):
    j = make()
    sid = _sold(j, monkeypatch, claude)
    claude.down = True
    for _ in range(5):
        A.hourly(j)
    r = A.latest(j, [sid])[sid]
    assert not r["reading"] and "overloaded" in r["error"]
    with j.db.engine.begin() as c:
        assert len(c.execute(A.arb_intel.select()).all()) == A.MAX_TRIES
    assert "couldn't finish" in A.box(j, S.get(j, sid), r, True)
    claude.down = False
    A.check(j, j.k.snapshot(), sid, force=True)
    claude.down = True
    A.check(j, j.k.snapshot(), sid, force=True)
    r = A.latest(j, [sid])[sid]
    assert r["reading"]["verdict"] == "valid" and r["failed"]


def test_the_monthly_limit(make, monkeypatch, claude):
    j = make()
    sid = _sold(j, monkeypatch, claude)
    j.db.put(A.KEY_CAP, "0")
    assert "limit" in A.check(j, j.k.snapshot(), sid, force=True) and not claude.sent


def test_shown_on_sales_arb_the_car_and_the_list(site, monkeypatch, claude):  # noqa: F811
    j, c, _roles = site
    claude.answer = _answer(synopsis="<script>x</script> bad", verdict="not_valid")
    sid = _sold(j, monkeypatch, claude)
    A.hourly(j)
    sign_in(j, c, "boss@example.com")
    html = c.get("/dashboard/salearb").text
    assert A.NAME in html and "Looks like we can fight it" in html and "Section V.1" in html and "<script>x</script>" not in html
    assert "Check it again" in html
    path = A.latest(j, [sid])[sid]["facts"]["path"]
    assert f"/dashboard{path}" in html  # the link on the claim opens the sold car
    page = c.get(f"/dashboard{path}").text
    assert A.NAME in page and "Looks like we can fight it" in page
    r = c.post("/dashboard/salearb/intel", data={"id": sid}, follow_redirects=False)
    assert r.status_code == 303 and len(claude.sent) == 2
    snap = j.k.snapshot()
    who = S.assignee(j, snap, S.get(j, sid))
    [item] = S.tasks(j, snap, who)
    assert f"{A.NAME}: Looks like we can fight it." in str(vars(item))


def test_vendors_never_see_it(make, monkeypatch, claude):
    j = make()
    _sold(j, monkeypatch, claude)
    A.hourly(j)
    car = _fake(j).cars[-1]
    vendor = Person(id="v", name="Rob Newton", kind="vendor", role="")
    assert S.car_section(j, car, vendor) == ""
    assert A.NAME in S.car_section(j, car, Person(id="t", name="Sam", kind="team", role="Manager"))


def _pdf(pages=2):
    from pypdf import PdfWriter
    w, out = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        w.add_blank_page(200, 200)
    w.write(out)
    return out.getvalue()


def test_owner_uploads_a_newer_policy(site, monkeypatch, claude):  # noqa: F811
    j, c, roles = site
    sid = _sold(j, monkeypatch, claude)
    A.hourly(j)
    sign_in(j, c, "boss@example.com")
    html = c.get("/dashboard/settings/reports").text
    assert "id=arbpolicy" in html and "June 1, 2026" in html and "August 5, 2024" in html
    assert c.get("/dashboard/salearb/policy").content == A.BUILT_IN.read_bytes()
    new = _pdf()
    up = lambda blob: c.post("/dashboard/salearb/policy", data={"action": "upload", "name": "NAAA 2026"},  # noqa: E731
                             files={"file": ("p.pdf", blob, "application/pdf")}, follow_redirects=False)
    assert "can%27t" in up(b"not a pdf").headers["location"] and A.policy(j)["key"] == ""
    assert up(new).status_code == 303
    assert A.policy(j)["name"] == "NAAA 2026" and c.get("/dashboard/salearb/policy").content == new
    A.hourly(j)
    assert len(claude.sent) == 2 and claude.sent[-1]["policy"] == new and A.latest(j, [sid])[sid]["policy"] == "NAAA 2026"
    c.post("/dashboard/salearb/policy", data={"action": "rules", "rules": "Ten days online.", "cap": "20"})
    assert A.auction_rules(j) == "Ten days online." and A.cap(j) == 20
    c.post("/dashboard/salearb/policy", data={"action": "builtin"})
    assert A.policy(j)["key"] == ""


def test_only_owners_change_the_policy(site, monkeypatch, claude):  # noqa: F811
    j, c, roles = site
    _sold(j, monkeypatch, claude)
    assert c.get("/dashboard/salearb/policy", follow_redirects=False).status_code in (303, 401, 403)
    sign_in(j, c, roles["manager"].email)
    assert c.get("/dashboard/salearb").status_code == 200
    r = c.post("/dashboard/salearb/policy", data={"action": "rules", "rules": "x", "cap": "1"}, follow_redirects=False)
    assert r.status_code in (403, 404) and "10 calendar days" in A.auction_rules(j)


def test_works_before_go_live():
    from jimmy import readonly
    assert {"/dashboard/salearb/intel", "/dashboard/salearb/policy"} <= set(readonly.POST_ALLOWED)


def _page(text, menu="Home"):
    return (f"<html><head><title>x</title></head><body><nav>{menu}</nav><main><h1>Policy</h1><p>{text}</p><p>{'Arbitration rule. ' * 40}</p>"
            f"</main><footer>{menu}</footer><script>var t=1</script></body></html>")


def test_reads_manheims_pages_daily_and_rechecks_when_one_changes(make, monkeypatch, claude, clock):
    j = make()
    _sold(j, monkeypatch, claude)
    say, calls = {"t": "Ten days online.", "menu": "Home"}, []

    def get(url):
        calls.append(url)
        if "ready-plus-two" in url:
            raise RuntimeError("403")
        if "/naaa-arbitration" in url:
            return A.BUILT_IN.read_bytes()
        return _page(say["t"], say["menu"])
    j.manheim_get = get
    assert "read=8 changed=0 failed=1" in A.hourly(j)
    assert "Ten days online." in claude.sent[0]["pages"] and "Home" not in claude.sent[0]["pages"] and "var t" not in claude.sent[0]["pages"]
    assert "NAAA Arbitration Policy" not in claude.sent[0]["pages"]  # the PDF already says it
    assert "not due" in A.hourly(j) and len(calls) == len(P.PAGES) and len(claude.sent) == 1
    say["menu"] = "New menu"
    P.refresh(j, force=True)
    A.hourly(j)
    assert len(claude.sent) == 1  # a menu isn't a policy
    say["t"] = "Twelve days online."
    P.refresh(j, force=True)
    A.hourly(j)
    assert len(claude.sent) == 2 and "Twelve days online." in claude.sent[1]["pages"]
    say["t"] = ""
    j.manheim_get = lambda url: "<html><body>Access denied</body></html>"
    P.refresh(j, force=True)
    assert "Twelve days online." in P.for_check(j)  # the last good copy stays
    html = A.settings_card(j)
    assert "using his last copy" in html and "<b>changed " in html and "Ready+2</a>: not read yet" in html


def test_works_when_manheim_never_answers(make, monkeypatch, claude):
    j = make()
    _sold(j, monkeypatch, claude)

    def down(url):
        raise OSError("no route")
    j.manheim_get = down
    assert "checked=1" in A.hourly(j) and claude.sent[0]["pages"] == "" and "POST-SALE INSPECTION" in claude.sent[0]["auction_rules"]
    assert "couldn't read 9 of" in A.save_policy(j, "Boss", {"action": "pages"})
    assert A.policy(j)["name"] == A.BUILT_IN_NAME


def test_manheims_copy_of_the_policy_is_used_unless_an_owner_uploads_one(make, monkeypatch, claude):
    j = make()
    _sold(j, monkeypatch, claude)
    j.manheim_get = lambda url: A.BUILT_IN.read_bytes() if "/naaa-arbitration" in url else _page("x")
    A.hourly(j)
    p = A.policy(j)
    assert p["auto"] and p["key"].startswith("arb-policy/manheim-") and "from Manheim's site" in p["name"] and "August 5, 2024" in p["name"]
    assert claude.sent[0]["policy"] == A.BUILT_IN.read_bytes()
    assert "keeps this up to date by himself" in A.settings_card(j) and "Download it" not in A.settings_card(j)
    A.save_policy(j, "Boss", {"action": "upload", "name": "Mine"}, _pdf())
    assert A.policy(j)["name"] == "Mine" and "Manheim&#x27;s current copy" in A.settings_card(j).replace("'", "&#x27;")
    j.manheim_get = lambda url: _page("not a pdf")
    P.refresh(j, force=True)
    A.save_policy(j, "Boss", {"action": "builtin"})
    assert A.policy(j)["key"] == p["key"]  # a page in its place never replaces the PDF
