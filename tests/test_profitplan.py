"""Weekly profit recommendations and the rules Jimmy may adjust himself (Marc, Dec 25)."""
from datetime import date, timedelta

import pytest

from jimmy import learn, priority
from jimmy import profitplan as pp
from jimmy.models import DONE, IN_STOCK, SOLD, Car, Person, Step

T = date(2026, 12, 14)  # the Monday conftest's clock starts on


def sold(n, profit, days=10, source="OTHER", buyer="Danny", ago=10, recon=300):
    on = T - timedelta(days=ago)
    return [pp.SoldCar(f"{source}{i}", "2018 Kia Soul", buyer, source, on - timedelta(days=days), on, days, recon, profit + (i % 5 - 2) * 50)
            for i in range(n)]


def stock(n, days, **kw):
    kw = {"has_run": False, "ready": None, **kw}
    return [pp.StockCar(f"S{days}{i}", "2016 Ford Edge", "ACV", T - timedelta(days=days), days, **kw) for i in range(n)]


def facts(**kw):
    return pp.Facts(T, 27.0, **kw)


def by_key(f):
    return {r.key: r for r in pp.recommend(f)[0]}


def store(j):
    return getattr(j.k, "inner", j.k)


def test_old_cars_with_the_loss_behind_it():
    f = facts(sold=sold(20, 900) + sold(9, -2500, days=80), stock=stock(12, 70) + stock(3, 5) + stock(2, 900))
    r = by_key(f)["aging"]
    assert r.value == 12 and len(r.cars) == 10 and r.worth == 10 * 27 * 30 and r.strength == "Strong"
    assert "averaged -$2,5" in r.why[1]
    assert any("2 cars left out: in stock over a year" in m for m in pp.missing(f))
    few = by_key(facts(sold=sold(20, 900) + sold(3, -2500, days=80), stock=stock(12, 70)))["aging"]
    assert few.strength == "Early sign" and "too few to say" in few.why[1]


def test_a_source_needs_enough_cars_and_a_clear_gap():
    good = by_key(facts(sold=sold(20, 1500, source="JL FREED HONDA") + sold(20, 200)))
    assert good["source:JL FREED HONDA"].title == "Buy more from JL Freed Honda" and "source:OTHER" not in good
    assert good["source:JL FREED HONDA"].lower is False
    recs, notes = pp.recommend(facts(sold=sold(4, 3000, source="TINY") + sold(20, 200)))
    assert not [r for r in recs if r.key.startswith("source:")] and any("too few to judge" in n for n in notes)
    bad = by_key(facts(sold=sold(10, -900, source="ACV") + sold(20, 400)))["source:ACV"]
    assert bad.title.startswith("Bid lower at ACV") and bad.lower
    assert "To match your other cars, pay about " + pp.about(bad.per_unit) in bad.do  # the same number as in "worth"


def test_buyers_with_normal_ups_and_downs_are_not_called_out():
    recs, notes = pp.recommend(facts(sold=sold(15, 400, buyer="Danny") + sold(15, 450, buyer="Ben")))
    assert not [r for r in recs if r.key.startswith("buyer:")]
    assert any(n.startswith("Buyers: the difference is no bigger") for n in notes)


def test_vendor_waits_recon_claims_and_finished_cars():
    jobs = [pp.Job("Slow Shop", "Body", T - timedelta(days=5), 14, 7)] * 8 + [pp.Job("Fast Shop", "Body", T - timedelta(days=5), 5, 7)] * 4
    f = facts(sold=sold(20, 900) + sold(10, -400, recon=2500), stock=stock(4, 20, ready=True), jobs=jobs, held={"Slow Shop": [3, -1]},
              splits=[(T - timedelta(days=3), {"body": 8, "ready": 2})] * 10,
              claims=[pp.Claim(T - timedelta(days=9), "Mechanical", 600)] * 6)
    got = by_key(f)
    assert "Send the next few body jobs to Fast Shop." in got["vendor:Slow Shop"].do and "1 car past target" in got["vendor:Slow Shop"].why[2]
    assert got["wait:body"].value == 8 and got["recon"].title.endswith("$1,220") and got["norun"].value == 4
    assert got["claims:Mechanical"].worth == 600
    assert len(pp.compose(f)["recs"]) == pp.MOST and pp.compose(f)["more"] == len(got) - pp.MOST


def test_empty_records_say_so_and_recommend_nothing():
    d = pp.compose(facts())
    assert d["recs"] == [] and "Nothing new stands out" in pp.html(d)


def rec_row(key, status=pp.DOING, on=T, **kw):
    return {"id": 1, "key": key, "title": "t", "status": status, "decided_on": on.isoformat(), "decided_by": "Marc", "measure": "cars in stock",
            "unit": "", "lower": 1, "value": 20.0, "per_unit": 810.0, "worth": 8100.0, "outcome": None, "actual": None, **kw}


def test_follow_up_compares_with_what_was_expected():
    f = facts(stock=stock(12, 70))
    r = pp.follow(f, rec_row("aging", on=T - timedelta(days=21)))
    assert r["verdict"] == "Better" and r["actual"] == 8 * 810 and not r["final"] and "He expected about $8,100 a month" in r["text"]
    assert pp.follow(f, rec_row("aging", on=T - timedelta(days=2)))["verdict"] == "Too soon"
    assert pp.follow(facts(stock=stock(30, 70)), rec_row("aging", on=T - timedelta(days=60)))["verdict"] == "Worse"
    assert pp.follow(f, rec_row("wait:body", on=T - timedelta(days=30)))["text"].endswith("has 0 sold cars since then.")


def test_the_track_record_scales_the_next_estimate():
    past = [rec_row("aging", pp.FINISHED, on=T - timedelta(days=100), outcome="Better", actual=4050.0)] * 3
    f = facts(stock=stock(12, 70))
    r = pp.compose(f, past)["recs"][0]
    assert r["worth"] == 8100 / 2 and r["expected"] == 8100 and "x 50%" in r["how"]
    no = [rec_row("aging", pp.NOT_NOW, on=T - timedelta(days=100))] * 3
    d = pp.compose(facts(stock=stock(12, 70) + stock(1, 20, ready=True)), no)
    assert [x["key"] for x in d["recs"]] == ["norun", "aging"]  # turned down three times: last


def test_not_now_hides_it_and_doing_it_moves_it():
    f = facts(stock=stock(12, 70))
    assert pp.compose(f, [rec_row("aging", pp.NOT_NOW, on=T - timedelta(days=30))])["recs"] == []
    assert len(pp.compose(f, [rec_row("aging", pp.NOT_NOW, on=T - timedelta(days=61))])["recs"]) == 1
    d = pp.compose(f, [rec_row("aging")])
    assert d["recs"] == [] and len(d["following"]) == 1


def team(j):
    k = store(j)
    k.team += [Person(id=f"o{i}", name=n, kind="team", email=e, role="Owner") for i, (n, e) in enumerate(
        [("Marc Rubino", "marc@example.com"), ("Rob Florig", "rob@example.com"), ("Connor", "connor@example.com")])]
    ben = next((p for p in k.team if p.name == "Ben Catanese"), None)
    if ben is None:
        k.team.append(ben := Person(id="ben", name="Ben Catanese", kind="team", role="Owner"))
    ben.email = "ben@example.com"


def cars(j):
    k = store(j)
    k.cars = [Car(id=f"a{i}", stock=f"A{i}", vin=f"VINA{i}", year="2016", make="Ford", model="Edge", status=IN_STOCK, purchase_date=T - timedelta(days=70))
              for i in range(3)]
    k.cars += [Car(id=f"s{i}", stock=f"B{i}", vin=f"VINB{i}", model="SOUL", status=SOLD, sold_date=T - timedelta(days=3), source="ACV", buyer="Danny",
                   purchase_date=T - timedelta(days=13), purchase_price=5000, details={"SoldPrice": "6000", "PURCHASEPRICE": "5000"}) for i in range(2)]
    k.cars.append(Car(id="x", stock="X", vin="VINX", status=SOLD, sold_date=T - timedelta(days=3), purchase_date=T - timedelta(days=13)))

    class Raw:
        labels = lambda self: {"SoldPrice": "Sold Price", "PURCHASEPRICE": "PURCHASE PRICE"}  # noqa: E731
        codes = form_codes = ["PURCHASEPRICE", "SoldPrice"]
        sample, used, form_types = {}, {}, {}
    j.kintone_raw = Raw()


def test_make_keeps_it_and_answers_are_followed(make, clock):
    j = make()
    cars(j)
    d = pp.make(j)
    f = pp.gather(j, j.k.snapshot())
    assert not f.failed and [c.profit for c in f.sold] == [1000, 1000] and f.no_profit == 1
    rid = next(r["id"] for r in d["recs"] if r["key"] == "aging")
    pp.make(j)  # the same week again: not a second week, not a second row
    assert [r["weeks"] for r in pp.saved_recs(j) if r["key"] == "aging"] == [1]
    assert pp.act(j, {"action": pp.DOING, "id": str(rid)}, "Marc Rubino", "").startswith("Got it")
    store(j).cars = [c for c in store(j).cars if c.id not in ("a0", "a1")]
    clock.set(2027, 2, 15, 10)
    d = pp.make(j)
    assert d["following"][0]["verdict"] == "Better" and d["following"][0]["final"]
    row = next(r for r in pp.saved_recs(j) if r["id"] == rid)
    assert (row["status"], row["outcome"], row["actual"], row["worth"]) == (pp.FINISHED, "Better", 2 * 810, 3 * 810)
    assert row["value"] == 3 and row["measured"] == 1


def test_monday_email_goes_to_marc_alone_until_others_are_added(make, clock):
    j = make()
    cars(j)
    team(j)
    assert pp.is_on(j) and not learn.is_on(j)  # the report is on, changing his own rules isn't
    assert pp.recipients(j) == ["marc@example.com"]  # not every Owner
    clock.set(2026, 12, 14, 6)
    assert pp.tick(j) == 0
    clock.set(2026, 12, 14, 7, 5)
    assert pp.tick(j) == 1 and pp.tick(j) == 0
    assert [t for t, _s, _b in j.email.sent] == ["marc@example.com"]
    clock.set(2026, 12, 23, 8)
    assert pp.tick(j) == 0  # a Wednesday
    said = pp.act(j, {"action": "settings", "on": "1", "to": "marc@example.com, ben@example.com, rob@example.com"}, "Marc Rubino", "")
    assert said.endswith("marc@example.com, ben@example.com, rob@example.com.") and not learn.is_on(j)
    clock.set(2026, 12, 28, 7, 5)
    assert pp.tick(j) == 3
    pp.act(j, {"action": "settings", "to": "marc@example.com"}, "Marc Rubino", "")
    clock.set(2027, 1, 4, 7, 5)
    assert not pp.is_on(j) and pp.tick(j) == 0


# ---- his own rules ---------------------------------------------------------------------------------------
def body_jobs(j, n, days, end=T, start=0):
    k = store(j)
    k.cars.append(Car(id=f"j{start}", stock=f"J{start}", vin=f"VJ{start}", status=IN_STOCK, purchase_date=end - timedelta(days=60), steps=[
        Step(id=f"w{start + i}", car_id=f"j{start}", type="Body", vendor="Keystone", status=DONE, completed=end - timedelta(days=i % 20),
             drop_off=end - timedelta(days=i % 20 + days)) for i in range(n)]))


@pytest.fixture
def on(make):
    j = make()
    store(j).cars = []
    learn.switch(j, True, "Marc")
    return j


def rule(j, key):
    return next(r for r in learn.rules(j, j.k.snapshot()) if r.key == key)


def test_off_changes_nothing_but_says_what_he_would_do(make):
    j = make()
    store(j).cars = []
    body_jobs(j, 25, 10)
    d = learn.study(j, j.k.snapshot())
    assert not d["on"] and d["would"][0]["key"] == "days:Body" and (d["would"][0]["old"], d["would"][0]["new"]) == (7, 8)
    assert learn.changes(j) == [] and learn.value(j, "days:Body", 7) == 7
    assert "Would change: Days Jimmy plans for Body work, 7 days to 8 days" in learn.html(d)


def test_one_step_at_a_time_inside_the_limit_and_used_for_planning(on):
    j = on
    body_jobs(j, 25, 30)
    learn.study(j, j.k.snapshot())
    s = Step(id="q", car_id="c", type="Body", vendor="Keystone")
    assert learn.value(j, "days:Body", 7) == 8 and j.turnaround(j.k.snapshot(), s) == 8
    from jimmy import scorecard
    assert scorecard.target_days(j.cfg, None, "Body") == 7  # the agreed target never moves
    learn.study(j, j.k.snapshot())
    assert len(learn.changes(j)) == 1  # being watched: left alone
    assert rule(j, "days:Body").high == 9
    j.cfg.default_turnaround = {**j.cfg.default_turnaround, "Body": 6}
    assert j.turnaround(j.k.snapshot(), s) == 6  # a person changed the setting: theirs wins


def test_too_few_results_change_nothing(on):
    body_jobs(on, learn.NEED - 1, 10)
    assert learn.study(on, on.k.snapshot())["changes"] == []


def test_worse_is_put_back_and_frozen(on, clock):
    j = on
    body_jobs(j, 25, 10)
    learn.study(j, j.k.snapshot())
    clock.set(2027, 1, 18, 10)
    body_jobs(j, 25, 2, end=date(2027, 1, 17), start=100)  # jobs got quick: planning 8 days is now further off
    learn.study(j, j.k.snapshot())
    c = learn.changes(j)[0]
    assert c["status"] == learn.REVERSED and learn.value(j, "days:Body", 7) == 7
    assert not [x for x in learn.changes(j)[1:] if x["key"] == "days:Body"]


def test_better_is_kept(on, clock):
    j = on
    body_jobs(j, 25, 10)
    learn.study(j, j.k.snapshot())
    clock.set(2027, 1, 18, 10)
    body_jobs(j, 25, 9, end=date(2027, 1, 17), start=100)
    learn.study(j, j.k.snapshot())
    assert learn.changes(j)[0]["status"] == learn.KEPT and learn.value(j, "days:Body", 7) == 9  # and the next step up


def test_undo(on):
    j = on
    body_jobs(j, 25, 10)
    learn.study(j, j.k.snapshot())
    cid = learn.changes(j)[0]["id"]
    assert pp.act(j, {"action": "undo_rule", "id": str(cid)}, "Marc Rubino", "").startswith("Undone. It's back to 7 days")
    assert learn.value(j, "days:Body", 7) == 7
    learn.study(j, j.k.snapshot())
    assert len(learn.changes(j)) == 1 and "already undone" in learn.undo(j, cid, "Marc")
    learn.switch(j, False, "Marc")
    assert learn.value(j, "days:Body", 7) == 7


def test_the_odds_come_from_cars_that_made_it_or_not(on, clock):
    j = on
    k = store(j)
    run, late = date(2026, 12, 18), Step(id="s1", car_id="c1", type="Body", status="Scheduled", planned_due=date(2026, 12, 15))
    k.cars = [Car(id="c1", stock="1", vin="1", target_sale=run, steps=[late]),
              Car(id="c2", stock="2", vin="2", target_sale=run, steps=[Step(id="s2", car_id="c2", type="Body", status="Scheduled", planned_due=date(2026, 12, 15))])]
    assert learn.watch(j, j.k.snapshot()) == 2 and learn.watch(j, j.k.snapshot()) == 0  # once a day
    j.db.log("missed_run", car_id="c1", old=run)
    clock.set(2026, 12, 18, 7)
    learn.watch(j, j.k.snapshot())
    with j.db.engine.begin() as c:
        got = {r.car_id: (r.slack, r.missed) for r in c.execute(learn.select(learn.learn_slack))}
        assert got == {"c1": (1, 1), "c2": (1, 0)}
        c.execute(learn.insert(learn.learn_slack), [{"day": "2026-12-14", "car_id": f"z{i}", "sale": "2026-12-18", "slack": 1, "missed": int(i < 4)}
                                                    for i in range(28)])
    learn.study(j, j.k.snapshot())
    assert priority.miss_chance(1, j) == 0.55 and priority.miss_chance(1) == 0.6
    assert rule(j, "miss:1").low == 0.4  # never below the next one


def test_page_and_settings(make):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jimmy import dashboard
    j = make()
    cars(j)
    team(j)
    app = FastAPI()
    dashboard.register(app, j)
    c = TestClient(app, base_url="https://testserver")
    assert "Owner home" not in c.get(pp.PATH).text
    c.post("/dashboard/login", data={"email": "marc@example.com"})
    import re
    code = re.search(r"is (\d{6})", j.email.sent[-1][2]).group(1)
    c.post("/dashboard/login/verify", data={"email": "marc@example.com", "code": code})
    assert "No report yet" in c.get(pp.PATH).text
    j.cfg.read_only = True  # it only writes Jimmy's own database
    assert "What to do next" in c.post(pp.PATH, data={"action": "make"}).text
    t = c.get("/dashboard/settings/reports").text
    assert "Let Jimmy adjust his own working rules" in t and "connor@example.com" not in t.split("id=profit")[1].split("</form>")[0]
    assert "We're doing it" in c.get(pp.PATH).text or "We&#x27;re doing it" in c.get(pp.PATH).text
