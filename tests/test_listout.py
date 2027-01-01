"""Export CSV and Print on every list (Marc, Dec 23)."""
import csv
import io
import os
import pathlib
import re

import pytest

from jimmy import carmoney, inventory, listout
from jimmy.models import PENDING
from tests.test_dashboard import sign_in, site  # noqa: F401

MARK = "id=lo-css"
SRC = pathlib.Path(listout.__file__).parent


def test_every_list_page_has_it_once(site):  # noqa: F811
    j, c, _ = site
    sign_in(j, c, "boss@example.com")
    for p in ("", "/inventory", "/auction", "/titles", "/pendingsold", "/crs", "/bills", "/emails", "/people", "/my"):
        r = c.get("/dashboard" + p)
        assert r.status_code == 200 and r.text.count(MARK) == 1, p


def test_pages_that_are_not_lists_are_off():
    off = re.compile(listout.OFF)
    assert all(off.search(p) for p in ("/home", "/settings", "/settings/reports", "/car/254901/x", "/map", "/help"))
    assert not any(off.search(p) for p in ("", "/inventory", "/auction", "/auction/missing", "/carreports", "/costreview", "/costs"))


def test_a_name_cannot_break_out_of_the_script():
    html = listout.add("<body><main></main></body>", "</script><b>x")
    assert "</script><b>x" not in html
    assert listout.add(html) == html  # never twice
    assert listout.add("<p>no list</p>") == "<p>no list</p>"


def test_exports_go_in_the_history_log(site):  # noqa: F811
    j, c, _ = site
    q = "/dashboard/exported?how=csv&name=Inventory&rows=42"
    c.get(q)  # not signed in: nothing
    assert not j.db.events("list_exported")
    sign_in(j, c, "boss@example.com")
    assert c.get(q).status_code == 204
    e = j.db.events("list_exported")[-1]
    assert e["data"]["list"] == "Inventory" and e["data"]["rows"] == 42 and e["data"]["how"] == "csv" and e["person"]


def test_recipes_match_the_pages():
    """The card lists' class names still exist in the page that draws them."""
    for module, names in {"boardcols": ("ccard", "stk", "mk ", "amt", "cols-h"), "fixloc": ("fl-car", "class=now"), "tofinish": ("fl-car tfc", "class=now"),
                          "carstatus": ("class=pc", "class=ps", "class=m>"), "inbox": ("class=em", "class=sub", "class=cars", "class=sum", "class=wt"),
                          "todo": ("class=lflist", "class=wait", "class=js", "class='why"), "crdrop": ("details id=d", "class=crd"),
                          "arbitration": ("details id=a", "arb"), "salearb": ("claim", "sarb"), "pulled": ("pr-row", "class=meta"),
                          "people": ("class=p>", "class=ti", "class=rtag", "class=ct"), "search": ("class=vin", "class=kv")}.items():
        text = (SRC / f"{module}.py").read_text()
        for n in names:
            assert n in text, (module, n)


# ---- in a real browser, where there is one ----------------------------------------------------------------
@pytest.fixture
def browser():
    api = pytest.importorskip("playwright.sync_api")
    exe = "/opt/pw-browsers/chromium"
    with api.sync_playwright() as p:
        try:
            b = p.chromium.launch(**({"executable_path": exe} if os.path.exists(exe) else {}))
        except Exception:  # noqa: BLE001
            pytest.skip("no browser here")
        yield b
        b.close()


def show(browser, html, path):
    pg = browser.new_context(accept_downloads=True).new_page()

    def answer(route, request):
        if request.is_navigation_request():
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        else:
            route.abort()
    pg.route("**/*", answer)
    pg.add_init_script("window.print=()=>{window.printed=1}")
    pg.goto("http://jimmy.test" + path)
    pg.set_default_timeout(5000)
    pg.evaluate("document.querySelectorAll('#tour').forEach(e => e.remove())")  # the first-visit walkthrough
    return pg


def export(pg):
    with pg.expect_download() as d:
        pg.locator(".lo button", has_text="Export CSV").first.click()
    text = pathlib.Path(d.value.path()).read_text(encoding="utf-8-sig")
    return d.value.suggested_filename, list(csv.reader(io.StringIO(text)))


def test_inventory_exports_and_prints_what_is_on_the_screen(site, browser):  # noqa: F811
    j, c, _ = site
    a, b = [x for x in j.k.cars if x.status == "IN STOCK"][:2]
    for x in j.k.cars:
        x.purchase_price = None
    a.purchase_price, b.purchase_price, b.status = 9000.0, 12500.5, PENDING
    sign_in(j, c, "boss@example.com")
    pg = show(browser, c.get(inventory.PATH + "?sort=price&dir=desc").text, inventory.PATH)
    name, rows = export(pg)
    assert name.startswith("Inventory - All cars 2") and name.endswith(".csv")
    assert rows[0][:2] == ["Stock", "Status"] and rows[0][-1] == "Purchase price"
    assert (rows[1][0], rows[1][1], rows[1][-1]) == (b.stock, "Pending", "12500.50")
    assert (rows[2][0], rows[2][1], rows[2][-1]) == (a.stock, "In stock", "9000")
    pg.check("#ivh")  # Hide pending
    assert b.stock not in [r[0] for r in export(pg)[1]]
    pg.locator(".lo button", has_text="Print").first.click()
    assert pg.evaluate("window.printed") == 1
    assert pg.locator("#lo-print tbody tr").count() == len(rows) - 2
    assert "Purchase price, highest first" in pg.locator("#lo-print .hd").text_content()


def test_no_money_for_someone_who_does_not_see_it(site, browser, monkeypatch):  # noqa: F811
    j, c, _ = site
    monkeypatch.setattr(carmoney, "can_see", lambda *a: False)
    sign_in(j, c, "boss@example.com")
    pg = show(browser, c.get(inventory.PATH).text, inventory.PATH)
    assert "Purchase price" not in export(pg)[1][0]


def test_formulas_notes_and_buttons(browser):
    html = listout.add("<body><header><h1>Costs</h1></header><main><table><tr><th>Car</th><th>Amount</th><th>Note</th><th></th></tr>"
                       "<tr><td><b>2549A</b><br>2019 Kia</td><td>$1,250.50</td><td>=HYPERLINK(\"x\")</td><td><button>Undo</button></td></tr>"
                       "<tr style='display:none'><td><b>9999</b><br>x</td><td>$1</td><td></td><td></td></tr>"
                       "<tr><td><b>2550</b><br>2020 \"GT\", red</td><td>-$5</td><td>a<br>b</td><td></td></tr></table></main></body>")
    assert export(show(browser, html, "/dashboard/costs"))[1] == [
        ["Stock", "Car", "Amount", "Note"], ["2549A", "2019 Kia", "1250.50", "'=HYPERLINK(\"x\")"],
        ["2550", '2020 "GT", red', "-5", "a; b"]]
