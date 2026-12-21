// Screens for the billing office video (scenes.py BILLING), from the sample only.
// Run after capture.js and phones.js, against the same sample server (it adds to shots/ and meta.json).
const { chromium } = require('playwright');
const fs = require('fs');
const B = 'http://127.0.0.1:8765';
const meta = fs.existsSync('meta.json') ? JSON.parse(fs.readFileSync('meta.json')) : {};
async function run(py) {
  const r = await fetch(B + '/preview/run', { method: 'POST', body: py });
  const t = await r.text(); try { return JSON.parse(t).out; } catch (e) { console.log('RUN FAIL', t.slice(0, 800)); return ''; }
}

// Sample additions: Bea Billing (Billing role), the clock moved to Fri 12/18 (the first day costs go in Jimmy),
// a store receipt Bea texts in, and a vendor invoice already filed to a car.
const SETUP = `
import io, json
from PIL import Image, ImageDraw
from jimmy.models import Person
from jimmy.brain import BillLine, BillReading
from jimmy import todo, people, bills
from jimmy.dashboard import cookie_for
k = keep["k"]
keep["at"](18, 9, 40)
for c in k.cars:  # stock = last 6 of the VIN everywhere
    if len(c.stock) == 4:
        c.stock = "25" + c.stock; c.vin = c.vin[:-6] + c.stock
def paper(lines, title, w=560, h=760):
    im = Image.new("RGB", (w, h), (252, 252, 249)); d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, 90), fill=(200, 70, 20)); d.text((30, 25), title, fill="white", font_size=36)
    for i, t in enumerate(lines): d.text((30, 130 + i * 44), t, fill=(30, 30, 30), font_size=26)
    b = io.BytesIO(); im.save(b, "JPEG", quality=85); return b.getvalue()
keep["paper"] = paper
if not k.snapshot().person("Bea Billing"):
    k.team.append(Person(id="t20", name="Bea Billing", kind="team", mobile="717-555-0220", role="Billing", tags={"Billing": ["All"]}, email="bea@example.com"))
    rec = paper(["Store 4412   12/18/2026", "Wiper blades 22in   2 x 21.99", "Headlight bulb H11        24.99",
                 "", "TOTAL              68.97", "VISA ....1842"], "AUTO PARTS PLUS")
    open("media/receipt.jpg", "wb").write(rec)
    oil = paper(["Quick Lube #12      12/18/2026", "Oil change 5W-30          39.99", "Filter                     9.99",
                 "", "TOTAL                     49.98", "VISA ....1842"], "QUICK LUBE")
    open("media/oil.jpg", "wb").write(oil)
    open("media/carwash.jpg", "wb").write(paper(["12/18/2026  2 x Express wash", "                24.00", "VISA ....1842"], "SPARKLE CAR WASH", h=420))
    from jimmy import onboarding
    onboarding.mark_done(j, "team", "Bea Billing"); onboarding.mark_done(j, "dashboard", "Bea Billing")
    real = j.brain.read_bill
    kinv = paper(["Invoice K-1182      12/17/2026", "Stock 254903  2018 Ford Escape", "Rear bumper repair + paint", "", "TOTAL  $720.00"], "KEYSTONE COLLISION")
    j.brain.read_bill = lambda blob, ctype, hint="": (BillReading("invoice", "Quick Lube", "12", None, 49.98,
        [BillLine("", "", "", "254905", 49.98, "Oil change and filter")]) if blob == oil else
        BillReading("invoice", "Keystone Collision", "K-1182", None, 720.0, [BillLine("2018", "Ford", "Escape", "254903", 720.0, "Rear bumper repair + paint")]) if blob == kinv
        else real(blob, ctype, hint))
    j.handle_inbound("sms", "717-555-0101", "invoice for 254903", media=[(kinv, "image/jpeg")])
out = json.dumps({"bea": todo.code(j.cfg, "Bea Billing", j.db), "dash": cookie_for(j, "bea@example.com")})
`;

(async () => {
  const codes = JSON.parse(await run(SETUP));
  const mine = B + '/t/' + codes.bea;
  const b = await chromium.launch();
  // Marc: no phone numbers in the videos. Pages that show Jimmy's number say "Jimmy" instead (filming only).
  const nophones = () => document.addEventListener('DOMContentLoaded', () => {
    const re = /\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b/g, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) if (re.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(re, 'Jimmy');
  });
  const phone = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 });
  const desk = await b.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
  await phone.addInitScript(nophones); await desk.addInitScript(nophones);
  await desk.addCookies([{ name: 'jimmy_dash', value: codes.dash, url: B }]);
  let p;
  async function box(loc) {
    return await loc.first().evaluate(e => { const r = e.getBoundingClientRect(); return [r.left, r.top + scrollY, r.width, r.height]; });
  }
  async function shot(name, hls = [], top = 0.3) {
    await p.waitForLoadState('networkidle');
    const desk = p.viewportSize().width > 500;
    if (desk) {  // the dashboard: a screen as you'd see it (the sidebar stays put), scrolled to the first highlight
      await p.evaluate(() => window.scrollTo(0, 0));
      if (hls.length) { const y = (await box(hls[0]))[1]; await p.evaluate(([y, t]) => window.scrollTo(0, Math.max(0, y - 800 * t)), [y, top]); }
      await p.waitForTimeout(250);
      const boxes = [];
      for (const h of hls) { try { const r = await h.first().evaluate(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }); boxes.push(r); } catch (e) { console.log('no box', name, String(h)); } }
      await p.screenshot({ path: `shots/${name}.png` });
      meta[name] = { boxes, focus: 0, height: 800, desk: true };
      console.log('shot', name, JSON.stringify(meta[name]));
      return;
    }
    const boxes = [];
    for (const h of hls) { try { boxes.push(await box(h)); } catch (e) { console.log('no box', name, String(h)); } }
    await p.evaluate(() => window.scrollTo(0, 0));  // the pinned "Back to my list" bar stays at the top of the shot
    await p.screenshot({ path: `shots/${name}.png`, fullPage: true });
    const H = await p.evaluate(() => document.documentElement.scrollHeight);
    meta[name] = { boxes, focus: boxes[0] ? boxes[0][1] : 0, height: H };
    console.log('shot', name, JSON.stringify(meta[name]));
  }
  async function submit(loc) { await Promise.all([p.waitForNavigation({ timeout: 30000 }).catch(e => console.log('nav?', e.message)), loc.click()]); await p.waitForLoadState('networkidle'); }
  const fill = async (i, car, kind, by, to, amt, note, file, same) => {
    await p.fill(`input[name=car_${i}]`, car); await p.selectOption(`select[name=kind_${i}]`, kind);
    await p.selectOption(`select[name=paid_by_${i}]`, by); await p.fill(`input[name=paid_to_${i}]`, to);
    await p.fill(`input[name=amount_${i}]`, amt); await p.fill(`input[name=note_${i}]`, note);
    if (file) await p.setInputFiles(`input[name=receipt_${i}]`, file);
    if (same) await p.check(`input[name=same_${i}]`);
  };

  // ---- on the computer: the dashboard
  p = await desk.newPage();
  await p.goto(B + '/dashboard');
  await shot('d_home', [p.locator('nav, .side, aside').first()]);
  await p.goto(B + '/dashboard/costs');
  const row = i => p.locator('.cst .row').nth(i);
  await shot('d_costs_top', [p.locator('.cst .card').first(), row(0)]);
  await fill(0, '254902', 'Parts', 'Credit card', 'Auto Parts Plus', '68.97', 'Wiper blades and a headlight bulb');
  await submit(p.locator('button:has-text("Save these costs")'));
  await shot('d_needs_receipt', [p.locator('.flash')]);
  await fill(0, '254902', 'Parts', 'Credit card', 'Auto Parts Plus', '68.97', 'Wiper blades and a headlight bulb', 'media/receipt.jpg');
  await fill(1, '254901', 'Transport', 'Cash / check', "Tom's Towing", '85', 'Tow to the body shop');
  await fill(2, '254903', 'Detail', 'Credit card', 'Sparkle Car Wash', '12', 'Wash before photos', 'media/carwash.jpg');
  await fill(3, '254904', 'Detail', 'Credit card', 'Sparkle Car Wash', '12', 'Wash before photos', null, true);
  // a stock number Kintone doesn't have (a typo): saved on the No match yet list (PR 104)
  await fill(4, '259402', 'Transport', 'Cash / check', "Tom's Towing", '65', 'Tow from the auction');
  await shot('d_rows', [row(0), row(1)]);
  await shot('d_same', [row(2), row(3)]);
  await submit(p.locator('button:has-text("Save these costs")'));
  await shot('d_saved', [p.locator('.flash'), p.locator('.cst table').first()]);
  await shot('d_nomatch', [p.locator('#nomatch'), p.locator('#nomatch button:has-text("File it")').first()]);
  // the car page: costs by Kintone box, Add a cost, duplicates, void
  await submit(p.locator('.cst table a:has-text("254902")').first());
  await shot('d_car_costs', [p.locator('.cst .boxes').first(), p.locator('.cst table').first()]);
  await p.locator('.cst summary:has-text("Add a cost")').click();
  await p.selectOption('.cst select[name=kind]', 'Parts'); await p.selectOption('.cst select[name=paid_by]', 'Credit card');
  await p.fill('.cst input[name=paid_to]', 'Auto Parts Plus'); await p.fill('.cst input[name=amount]', '68.97');
  await p.fill('.cst input[name=note]', 'Wipers and bulb'); await p.setInputFiles('.cst input[name=receipt]', 'media/receipt.jpg');
  await shot('d_car_add', [p.locator('.cst form').last()]);
  await submit(p.locator('.cst button:has-text("Add the cost")'));
  await shot('d_dup', [p.locator('.cst .dup').first(), p.locator('.flash').first()]);
  const dupRow = p.locator('.cst tr:has(.dup)').first();
  await dupRow.locator('summary:has-text("Void")').click();
  await dupRow.locator('input[name=why]').fill('Same receipt entered twice');
  await shot('d_void', [dupRow.locator('form')]);
  await submit(dupRow.locator('button:has-text("Void it")'));
  await shot('d_voided', [p.locator('.cst tr.void').first()]);
  const carUrl = p.url().split('?')[0].split('#')[0];
  console.log('car url', carUrl);
  // a car with a longer story, for the history
  await p.goto(B + '/dashboard/costs');
  await submit(p.locator('.cst table a:has-text("254901")').first());
  await shot('d_history', [p.locator('h2:has-text("History")')], 0.05);

  // ---- on the phone: a receipt texted in, and her own list
  p = await phone.newPage();
  const conv = JSON.parse(await run(`
import json
from pathlib import Path
blob = Path("media/oil.jpg").read_bytes()
r1 = j.handle_inbound("sms", "717-555-0220", "254905", media=[(blob, "image/jpeg")])
r2 = j.handle_inbound("sms", "717-555-0220", "Quick Lube")
out = json.dumps([r1[0] if r1 else "", r2[0] if r2 else ""])
`));
  await fetch(B + '/preview/phone/b_text', { method: 'POST', body: JSON.stringify([['me', 'PHOTO'], ['me', '254905'], ['them', conv[0]], ['me', 'Quick Lube'], ['them', conv[1]]]) });
  await p.goto(B + '/preview/phone/b_text');
  const img = 'data:image/jpeg;base64,' + fs.readFileSync('media/oil.jpg').toString('base64');
  await p.evaluate(src => { const b = [...document.querySelectorAll('.b')].find(x => x.textContent === 'PHOTO');
    b.textContent = ''; b.style.background = 'none'; b.style.padding = '0'; const i = document.createElement('img');
    i.src = src; i.style.cssText = 'width:150px;border-radius:14px;display:block'; b.appendChild(i); }, img);
  await shot('b_text', []);
  await p.goto(mine);
  await shot('b_list', [p.locator('a:has-text("Costs")')]);

  // ---- back at the computer: forwarded receipts, the month, invoices, what Billing can't do
  p = await desk.newPage();
  await p.goto(B + '/dashboard/costs');
  const fw = p.locator('.card:has-text("Forwarded receipts")');
  await fw.locator('select[name=kind]').first().selectOption('Service');
  await shot('d_forwarded', [fw.locator('.row').first(), fw.locator('button:has-text("Add as a cost")').first()]);
  await submit(fw.locator('button:has-text("Add as a cost")').first());
  await shot('d_forwarded_added', [p.locator('.flash')]);
  await shot('d_month', [p.locator('#month'), p.locator('#month a:has-text("Credit card lines")')]);
  await p.goto(B + '/dashboard/bills');
  await shot('d_invoices', [p.locator('table').first()]);
  // Dec 17: a bill with no stock number (to Billing), a paid invoice (not to Bill.com), and one Jimmy can't tell
  const ids = JSON.parse(await run(`
import json
from jimmy import bills
from jimmy.brain import BillLine, BillReading
paper = keep["paper"]
tint = paper(["Invoice 3381        12/18/2026", "Silver Chevy Malibu  tint 4 windows", "                    180.00",
              "Black Ford F-150  tint front 2", "                     95.00", "", "TOTAL  $275.00"], "PRECISION TINT")
glass = paper(["Invoice 5521        12/18/2026", "Stock 254902", "Windshield replace     310.00", "",
               "TOTAL  $310.00", "PAID  VISA ....1842"], "KEYSTONE GLASS")
tire = paper(["Invoice 880         12/18/2026", "Stock 254904   Tires x4   640.00", "Deposit paid       -300.00",
              "BALANCE DUE         $340.00", "", "    ** PAID **"], "PA TIRE")
R = {tint: BillReading("invoice", "Precision Tint", "3381", None, 275.0, [BillLine("", "Chevy", "Malibu", "", 180.0, "tint 4 windows"),
                       BillLine("", "Ford", "F-150", "", 95.0, "tint front 2")]),
     glass: BillReading("invoice", "Keystone Glass", "5521", None, 310.0, [BillLine("", "", "", "254902", 310.0, "Windshield")],
                        paid="paid", paid_how="card", paid_why="PAID VISA ....1842"),
     tire: BillReading("invoice", "PA Tire", "880", None, 640.0, [BillLine("", "", "", "254904", 640.0, "Tires x4")],
                       paid="unclear", paid_why="PAID stamp, but balance due $340.00")}
real2 = j.brain.read_bill
j.brain.read_bill = lambda blob, ctype, hint="": R.get(blob) or real2(blob, ctype, hint)
for blob, v in ((tint, "Precision Tint"), (glass, "Keystone Glass"), (tire, "PA Tire")):
    j.handle_inbound("sms", "717-555-0203", "", media=[(blob, "image/jpeg")])
    j.handle_inbound("sms", "717-555-0203", v)
d = {x["vendor"]: x["id"] for x in bills.docs(j)}
out = json.dumps({"glass": d["Keystone Glass"]})
`));
  await p.goto(B + '/dashboard/costs');
  await shot('d_nostock', [p.locator('#nostock'), p.locator('#nostock a:has-text("Find the car")').first()], 0.1);
  await p.goto(B + '/dashboard/bills/' + ids.glass);
  await shot('d_paid', [p.locator('div.fix:has-text("Already paid")').first(), p.locator('p:has-text("Bill.com")').first()], 0.1);
  await p.goto(carUrl);
  await shot('d_car_top', [p.locator('h1').first()]);
  p = await phone.newPage();
  await p.goto(mine);
  await shot('b_paid', [p.locator('.card:has-text("Paid or not")').first()]);
  await b.close();
  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1));
})();
