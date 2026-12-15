// Screens for the "How a car moves through Jimmy" video (scenes.py PROCESS), from the sample only.
// Run after capture.js and phones.js, against the same sample server (it adds to shots/ and meta.json).
const { chromium } = require('playwright');
const fs = require('fs');
const B = 'http://127.0.0.1:8765';
const M = f => process.cwd() + '/media/' + f;
const meta = fs.existsSync('meta.json') ? JSON.parse(fs.readFileSync('meta.json')) : {};
async function run(py) {
  const r = await fetch(B + '/preview/run', { method: 'POST', body: py });
  const t = await r.text(); try { return JSON.parse(t).out; } catch (e) { console.log('RUN FAIL', t.slice(0, 500)); return ''; }
}

// Sample additions: two inspectors, Joey with the Arbitration duty, a glass vendor, a newly stocked car the buyer (Ben) bought,
// Ben as buyer on the Camry, and the last sample cars' stock numbers made the last 6 of the VIN.
const SETUP = `
import json
from datetime import timedelta
from jimmy.models import Person, Car
from jimmy import todo, people
from jimmy.dashboard import cookie_for
k = keep["k"]
if not k.snapshot().person("Nick Inspector"):
    k.team += [Person(id="t8", name="Nick Inspector", kind="team", mobile="717-555-0208", role="Check-in Inspector"),
               Person(id="t9", name="Ray Final", kind="team", mobile="717-555-0209", role="Final Inspector")]
    k.vendors += [Person(id="v7", name="Bucks Glass Co", kind="vendor", mobile="717-555-0109",
                         turnaround_days={"Glass": 2}, standard_price={"Glass": 240})]
    j.cfg.inspection_step_types["Body Damage"] = "BodyShop"
    for c in k.cars:
        if len(c.stock) == 4:
            c.stock = "25" + c.stock; c.vin = c.vin[:-6] + c.stock
        if c.stock == "254902":
            c.buyer = "Ben Catanese"
    car = Car(id="c254931", stock="254931", vin="5TDJZRFH0JS254931", year="2018", make="Toyota", model="Highlander XLE",
              purchase_date=j.today(), target_sale=j.today() + timedelta(days=25), current_location="Glenside lot",
              location_type="Lot", buyer="Ben Catanese", source="JL Freed")
    car.purchase = {"light": "Green", "cr_score": "3.6", "pre_existing": "Windshield chip noted on the CR"}
    k.cars.append(car)
    s = k.snapshot()  # Joey handles arbitration (Settings > People, Arbitration duty)
    people.save(j, s.person("Joey"), s.person("Marc Rubino"), "Parts and arbitration", [], "", ["arbitration"])
codes = {n: todo.code(j.cfg, n, j.db) for n in
         ["Nick Inspector", "Ray Final", "Joey", "Dan Driver", "Ben Catanese", "Keystone Collision"]}
codes["dash"] = cookie_for(j, "marc@example.com")
out = json.dumps(codes)
`;

(async () => {
  const codes = JSON.parse(await run(SETUP));
  const page = n => B + '/t/' + codes[n];
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2,
    geolocation: { latitude: 40.1898, longitude: -76.4104 }, permissions: ['geolocation'] });
  const p = await ctx.newPage();
  async function box(loc) {
    return await loc.first().evaluate(e => { const r = e.getBoundingClientRect(); return [r.left, r.top + scrollY, r.width, r.height]; });
  }
  async function shot(name, hls = []) {
    await p.waitForLoadState('networkidle');
    const boxes = [];
    for (const h of hls) { try { boxes.push(await box(h)); } catch (e) { console.log('no box', name, String(h)); } }
    await p.screenshot({ path: `shots/${name}.png`, fullPage: true });
    const H = await p.evaluate(() => document.documentElement.scrollHeight);
    meta[name] = { boxes, focus: boxes[0] ? boxes[0][1] : 0, height: H };
    console.log('shot', name, JSON.stringify(meta[name]));
  }
  async function submit(loc) { await Promise.all([p.waitForNavigation({ timeout: 30000 }).catch(e => console.log('nav?', e.message)), loc.click()]); await p.waitForLoadState('networkidle'); }
  const card = txt => p.locator('div.card', { hasText: txt });
  const pick = async (form, name, value) => form.locator(`label:has(input[name=${name}][value=${value}])`).click();

  // 1. check-in: the inspector's list, then the form
  await p.goto(page('Nick Inspector'));
  const ic = card('stock 254931').first();
  await shot('p_insp_list', [ic]);
  await submit(ic.locator('a:has-text("Start check-in inspection")'));
  const f = p.locator('form.insp').first();
  for (const [key, _] of [['body'], ['pdr'], ['glass'], ['upholstery'], ['mechanical'], ['fluids'], ['wheels'], ['detail']])
    await pick(f, 'r_' + key, ['body', 'glass'].includes(key) ? 'fail' : 'pass');
  await f.locator('textarea[name=d_body]').fill('Rear bumper scuffed on the left corner, small dent in the tailgate');
  await f.locator('input[name=p_body]').setInputFiles([M('before1.jpg'), M('before2.jpg')]);
  await f.locator('textarea[name=d_glass]').fill('Windshield chip low on the passenger side, starting to run');
  await f.locator('input[name=p_glass]').setInputFiles([M('before1.jpg')]);
  await pick(f, 'parts', 'Yes');
  await f.locator('textarea[name=notes]').fill('Missing second key. Needs floor mats.');
  // not what we bought: arbitrate it (Marc, Dec 15)
  await f.locator('input[name=arb]').check();
  await f.locator('textarea[name=arb_reason]').fill('Frame damage under the rear bumper. The CR said no structural damage.');
  await shot('p_checkin_arb', [f.locator('.arbbox')]);
  await shot('p_checkin_form', [f.locator('.ic[data-label="Body Damage"]'), f.locator('.ic[data-label="Glass"]')]);
  await shot('p_checkin_save', [f.locator('button.save'), f.locator('.ic:has-text("Parts needed?")')]);
  await submit(f.locator('button.save'));
  await shot('p_checkin_saved', [p.locator('#iflash, .flash').first()]);
  await shot('p_arb_card', [p.locator('h2#arbitration + div.card')]);
  const steps = p.locator('h2:has-text("Recon steps")');
  await shot('p_plan', [steps.locator('xpath=following-sibling::*[1]'), p.locator('div.card:has-text("Last stop")').first()]);

  // arbitration: on top of Joey's list (Arbitration duty), and the dashboard Arbitration list
  await p.goto(page('Joey'));
  await shot('p_arb_todo', [card('Submit arbitration').first()]);
  await ctx.addCookies([{ name: 'jimmy_dash', value: codes['dash'], url: B }]);
  await p.goto(B + '/dashboard/arbitration');
  // a full-page shot would paint the phone's fixed bottom tab bar mid-page: hide it, and let the top bar scroll away
  await p.evaluate(() => document.querySelectorAll('*').forEach(e => { if (getComputedStyle(e).position !== 'fixed') return;
    if (e.getBoundingClientRect().top > 200) e.style.display = 'none'; else e.style.position = 'absolute'; }));
  await shot('p_arb_list', [p.locator('details[id^=a]').first().locator('form'), p.locator('.tot').first()]);

  // 2. pick a vendor (Joey), driver moves (Dan)
  await p.goto(page('Joey'));
  await shot('p_pick_vendor', [card('Jimmy\'s picks').first()]);
  await p.goto(page('Dan Driver'));
  await shot('p_moves', [card('stock 254912').filter({ has: p.locator('button') }).first()]);

  // 3. estimate with before photos over $1,000 (Keystone, Camry 254902): a second quote comes first
  await p.goto(page('Keystone Collision'));
  const cam = card('stock 254902, VIN').first();
  await cam.locator('summary:has-text("Send estimate")').click();
  await cam.locator('input[name=amount]').fill('1450');
  await cam.locator('input[name=note]').fill('Front bumper and fender repair, blend and paint');
  await cam.locator('input[name=estimate_file]').setInputFiles(M('estimate.jpg'));
  await cam.locator('input[name=files]').setInputFiles([M('before1.jpg'), M('before2.jpg')]);
  await shot('p_estimate', [cam]);
  await submit(cam.locator('button[value=estimate]'));
  await shot('p_estimate_sent', [p.locator('.flash').first()]);
  console.log(await run(`
from jimmy import approvals as A
s = j.k.snapshot(); car, st = s.step(next(x.id for x in s.car("c4902").steps))
out = A.receive(j, s, s.person("Route 309 Body Works"), car, st, 1290, "Front bumper and fender repair and paint")`));
  await p.goto(page('Ben Catanese'));
  await shot('p_two_quotes', [card('Two quotes').first()]);

  // 4. completed photos (Keystone, Escape 254903 is approved)
  await p.goto(page('Keystone Collision'));
  const esc = card('stock 254903, VIN').first();
  await esc.locator('summary').first().click();
  await esc.locator('input[name=files]').first().setInputFiles([M('after1.jpg'), M('after2.jpg')]).catch(e => console.log('nofiles', e.message));
  await shot('p_done', [esc.locator('button[value=done]'), esc]);

  // 5. final inspection (Ray, Mazda 254912)
  await p.goto(page('Ray Final'));
  const fc = card('stock 254912').first();
  await shot('p_final_list', [fc]);
  await submit(fc.locator('a:has-text("Start final inspection")'));
  const g = p.locator('form.insp').first();
  await g.locator('input[name=video]').fill('https://youtu.be/dQw4w9WgXcQ');
  for (const key of ['body', 'pdr', 'glass', 'upholstery', 'mechanical', 'fluids', 'wheels', 'detail']) await pick(g, 'r_' + key, 'pass');
  await pick(g, 'parts', 'No');
  await shot('p_final_form', [g.locator('input[name=video]'), g.locator('.ic[data-label="Body Damage"]')]);
  await submit(g.locator('button.save'));
  await shot('p_final_saved', [p.locator('#iflash, .flash').first()]);

  // 6. Thursday's auction list
  await p.goto(page('Dan Driver') + '/auction');
  await shot('p_auction', [p.locator('.sum').first()]);

  // a text: Ben's approval round
  const J = 'Jimmy at Glenside Auto Sales: ';
  const convo = [['them', J + '2 estimates to approve, with photos, on your list:\n' + 'https://jimmy.glensideauto.com/t/' + codes['Ben Catanese'] +
    '\n41) stock 254931 BodyShop: Route 309 Body Works $640\n42) stock 254931 Glass: Bucks Glass Co $240\nOr reply by text, e.g. 41Y 42Y (Y approve, N decline, Q 2nd quote, A/B pick a quote).'],
  ['me', '41Y 42Y'], ['them', J + 'done:\n- 2018 Toyota Highlander XLE, stock 254931: approved $640, Route 309 Body Works told to start\n- 2018 Toyota Highlander XLE, stock 254931: approved $240, Bucks Glass Co told to start']];
  await fetch(B + '/preview/phone/p_round', { method: 'POST', body: JSON.stringify(convo) });
  await p.goto(B + '/preview/phone/p_round'); await p.screenshot({ path: 'shots/p_round.png' });
  meta.p_round = { boxes: [], focus: 0, height: 844 };

  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1));
  await b.close();
})();
