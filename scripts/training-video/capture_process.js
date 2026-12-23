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
// Roles with locations (Dec 17, jimmy/roles.py): Parts at Manheim (Joey), Wyandotte Road (Danny) and Salem (Kevin); Nick
// checks cars in at Salem; the new Highlander is at Salem; the other sample cars get a processing location each.
const SETUP = `
import json
from datetime import timedelta
from jimmy.models import Person, Car
from jimmy import todo, people
from jimmy.dashboard import cookie_for
k = keep["k"]
if not k.snapshot().person("Nick Inspector"):
    k.team += [Person(id="t8", name="Nick Inspector", kind="team", mobile="717-555-0208", role="Inspector",
                      tags={"Check In / Final Check": ["Salem"]}),
               Person(id="t9", name="Ray Final", kind="team", mobile="717-555-0209", role="Inspector",
                      tags={"Check In / Final Check": ["All"]}),
               Person(id="t10", name="Danny Parts", kind="team", mobile="717-555-0210", role="Parts",
                      tags={"Parts": ["Wyandotte Road"]}),
               Person(id="t11", name="Kevin Parts", kind="team", mobile="717-555-0211", role="Parts",
                      tags={"Parts": ["Salem"]}),
               Person(id="t12", name="Carl Mechanic", kind="team", mobile="717-555-0212", role="Mechanic",
                      tags={"Internal Mechanic": ["Salem"]})]
    for t in k.team:
        if t.name == "Joey":
            t.tags = {"Parts": ["Manheim"], "Arbitration": ["All"]}
    k.vendors += [Person(id="v7", name="Bucks Glass Co", kind="vendor", mobile="717-555-0109",
                         turnaround_days={"Glass": 2}, standard_price={"Glass": 240})]
    j.cfg.inspection_step_types["Body Damage"] = "BodyShop"
    for c in k.cars:
        if len(c.stock) == 4:
            c.stock = "25" + c.stock; c.vin = c.vin[:-6] + c.stock
        if c.stock == "254902":
            c.buyer = "Ben Catanese"
        if c.stock == "254912":  # known issues for its final inspection
            c.color = "Blue"
            c.purchase = {"light": "Yellow", "light_notes": "Small oil seep at the valve cover", "pre_existing": "Door ding, left rear door"}
    car = Car(id="c254931", stock="254931", vin="5TDJZRFH0JS254931", year="2018", make="Toyota", model="Highlander XLE",
              purchase_date=j.today(), target_sale=j.today() + timedelta(days=25), current_location="Salem",
              location_type="Lot", buyer="Ben Catanese", source="JL Freed")
    car.purchase = {"light": "Green", "cr_score": "3.6", "pre_existing": "Windshield chip noted on the CR"}
    k.cars.append(car)
    s = k.snapshot()  # Joey handles arbitration (Settings > People, Arbitration duty)
    people.save(j, s.person("Joey"), s.person("Marc Rubino"), "Parts and arbitration", [], "", ["arbitration"])
    from jimmy import procloc
    locs = ["Manheim", "Wyandotte Road", "Salem", "Manheim"]
    for i, c in enumerate(k.cars):
        if c.id != "c254931":
            procloc.stamp(j, c, locs[i % 4], "Nick Inspector", "checked in")
    from jimmy.owner import gone_cars  # sold sample cars count at a location too (Reports > Locations)
    for i, g in enumerate(gone_cars(j, s)):
        j.db.put(procloc.PREFIX + g.car_id, json.dumps({"loc": locs[i % 3], "by": "Nick Inspector", "how": "checked in",
                                                         "day": (g.bought + timedelta(days=1 + i % 3)).isoformat()}))
    from jimmy import onboarding
    for n in ("Danny Parts", "Kevin Parts"):
        for kind in ("team", "dashboard"):
            onboarding.mark_done(j, kind, n)
codes = {n: todo.code(j.cfg, n, j.db) for n in
         ["Nick Inspector", "Ray Final", "Joey", "Kevin Parts", "Dan Driver", "Ben Catanese", "Keystone Collision"]}
codes["dash"] = cookie_for(j, "marc@example.com")
from jimmy import tv
tv.new_link(j, "Marc Rubino")
codes["tv"] = tv.token(j)  # the office TV board
out = json.dumps(codes)
`;

(async () => {
  const codes = JSON.parse(await run(SETUP));
  const page = n => B + '/t/' + codes[n];
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2,
    geolocation: { latitude: 40.1898, longitude: -76.4104 }, permissions: ['geolocation'] });
  // Marc: no phone numbers in the videos. Pages that show Jimmy's number say "Jimmy" instead (filming only).
  await ctx.addInitScript(() => document.addEventListener('DOMContentLoaded', () => {
    const re = /\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b/g, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) if (re.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(re, 'Jimmy');
  }));
  const p = await ctx.newPage();
  async function box(loc) {
    return await loc.first().evaluate(e => { const r = e.getBoundingClientRect(); return [r.left, r.top + scrollY, r.width, r.height]; });
  }
  async function shot(name, hls = []) {
    await p.waitForLoadState('networkidle');
    // the "video sent" bar is pinned to the screen: it would land mid-page in a full-page shot (p_video films it)
    await p.addStyleTag({ content: '#jvq{display:none !important}' });
    const boxes = [];
    for (const h of hls) { try { boxes.push(await box(h)); } catch (e) { console.log('no box', name, String(h)); } }
    await p.evaluate(() => window.scrollTo(0, 0));  // the pinned "Back to my list" bar stays at the top of the shot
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
  // find a car on the list you're on, and the Run list button (Dec 22)
  await p.locator('#lfq').fill('highlander');
  await shot('p_list_find', [p.locator('.lfbar .srch'), p.locator('a.lfrun')]);
  await submit(ic.locator('a:has-text("Start check-in inspection")'));
  const f = p.locator('form.insp').first();
  for (const [key, _] of [['body'], ['pdr'], ['glass'], ['upholstery'], ['mechanical'], ['fluids'], ['wheels'], ['detail']])
    await pick(f, 'r_' + key, ['body', 'glass'].includes(key) ? 'fail' : 'pass');
  await f.locator('textarea[name=d_body]').fill('Rear bumper scuffed on the left corner, small dent in the tailgate');
  await f.locator('input[name=p_body]').setInputFiles([M('before1.jpg'), M('before2.jpg')]);
  await f.locator('textarea[name=d_glass]').fill('Windshield chip low on the passenger side, starting to run');
  await f.locator('input[name=p_glass]').setInputFiles([M('before1.jpg')]);
  // every Fail needs a due date (Dec 22)
  const inDays = async n => new Date(Date.parse((await f.locator('input[name=due_body]').getAttribute('data-min')) + 'T12:00:00Z') + n * 864e5).toISOString().slice(0, 10);
  for (const [key, n] of [['body', 7], ['glass', 3]]) await f.locator(`input[name=due_${key}]`).fill(await inDays(n));
  await pick(f, 'parts', 'Yes');
  await f.locator('textarea[name=parts_notes]').fill('Second key, floor mats').catch(e => console.log('parts notes?', e.message));
  await f.locator('textarea[name=notes]').fill('Missing second key. Needs floor mats.');
  // not what we bought: arbitrate it (Marc, Dec 15)
  await f.locator('input[name=arb]').check();
  await f.locator('textarea[name=arb_reason]').fill('Frame damage under the rear bumper. The CR said no structural damage.');
  await f.locator('input[name=arb_photos]').setInputFiles([M('before1.jpg'), M('before2.jpg')]).catch(e => console.log('arb photos?', e.message));
  await shot('p_checkin_arb', [f.locator('.arbbox')]);
  // where it's checked in = its processing location (Dec 17)
  await f.locator('select[name=checkin_loc]').selectOption('Salem');
  const rd = f.locator('select[name=run_date]');  // required since Dec 22
  if (!(await rd.inputValue())) await rd.selectOption({ index: 1 });
  await shot('p_checkin_run', [rd]);
  await shot('p_checkin_loc', [f.locator('select[name=checkin_loc]'), f.locator('label:has-text("Checked in at")')]);
  await shot('p_checkin_form', [f.locator('.ic[data-label="Body Damage"]'), f.locator('.ic[data-label="Glass"]')]);
  await shot('p_checkin_save', [f.locator('button.save'), f.locator('.ic:has-text("Parts needed?")')]);  // with Which parts?
  await submit(f.locator('button.save'));
  await shot('p_checkin_saved', [p.locator('#iflash, .flash').first()]);
  await shot('p_arb_card', [p.locator('h2#arbitration + div.card')]);
  const steps = p.locator('h2:has-text("Recon steps")');
  await shot('p_plan', [steps.locator('xpath=following-sibling::*[1]'), p.locator('div.card:has-text("Last stop")').first()]);

  // Parts at Salem lands on Kevin's list (role by location)
  await p.goto(page('Kevin Parts'));
  await shot('s_parts_loc', [card('254931').first()]);

  // arbitration: on top of Joey's list (Arbitration duty), and the dashboard Arbitration list
  await p.goto(page('Joey'));
  await shot('p_arb_todo', [card('Submit arbitration').first()]);
  await ctx.addCookies([{ name: 'jimmy_dash', value: codes['dash'], url: B }]);
  await p.goto(B + '/dashboard/arbitration');
  // a full-page shot would paint the phone's fixed bottom tab bar mid-page: hide it, and let the top bar scroll away
  await p.evaluate(() => document.querySelectorAll('*').forEach(e => { if (getComputedStyle(e).position !== 'fixed') return;
    if (e.getBoundingClientRect().top > 200) e.style.display = 'none'; else e.style.position = 'absolute'; }));
  await shot('p_arb_list', [p.locator('details[id^=a]').first().locator('form'), p.locator('.tot').first()]);
  const unfix = () => p.evaluate(() => document.querySelectorAll('*').forEach(e => { if (getComputedStyle(e).position !== 'fixed') return;
    if (e.getBoundingClientRect().top > 200) e.style.display = 'none'; else e.style.position = 'absolute'; }));
  // People: roles by location, with what each role can and can't do; Reports > Locations
  await p.goto(B + '/dashboard/people?role=Parts'); await unfix();
  await shot('p_roles_can', [p.locator('table:has-text("CAN\'T"), table:has-text("Can\'t")').first()]);
  await shot('p_roles', [p.locator('.tg, span, b', { hasText: 'Parts · Wyandotte Road' }).last(),
                         p.locator('.tg, span, b', { hasText: 'Parts · Salem' }).last()]);
  await p.goto(B + '/dashboard/locations'); await unfix();
  await shot('p_locations', [p.locator('table').first()]);

  // 2. pick a vendor (Joey), driver moves (Dan)
  await p.goto(page('Joey'));
  await shot('p_send_vendor', [card('Send to').filter({ has: p.locator('button[value=start]') }).first()]);
  await shot('p_pick_vendor', [card('Jimmy\'s picks').first()]);
  await p.goto(page('Dan Driver'));
  await shot('p_moves', [card('stock 254912').filter({ has: p.locator('button') }).first()]);

  // find any car in plain words and tap where it is now (PR 193): any team member
  await p.goto(page('Dan Driver') + '/search?q=' + encodeURIComponent('blue Mazda'));
  await shot('p_find_car', [p.locator('form.mvhere').first(), card('254912').first()]);

  // 3. estimate with before photos over $1,000 (Keystone, Camry 254902): a second quote comes first
  await p.goto(page('Keystone Collision'));
  const cam = card('stock 254902, Body work').first();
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
  const esc = card('stock 254903, Body work').first();
  await esc.locator('summary:has-text("Done")').click();
  await esc.locator('input[name=files]').first().setInputFiles([M('after1.jpg'), M('after2.jpg')]).catch(e => console.log('nofiles', e.message));
  await shot('p_done', [esc.locator('button[value=done]'), esc]);

  // vendor job statuses (PR 86): Keystone is waiting on Glenside for the Escape's spare key, another vendor waits on a part
  const js = JSON.parse(await run(`
import json
from datetime import timedelta
from jimmy import jobstatus as JS
k = keep["k"]; s = j.k.snapshot()
n0 = max(m["id"] for m in j.db.messages())
car = next(c for c in s.cars if c.stock == "254903")
st = next(x for x in car.steps if x.vendor == "Keystone Collision" and x.is_open)
vr = JS.set_status(j, s, s.person("Keystone Collision"), car, st, JS.GLENSIDE, "need the spare key", via="text")
other = next(((c, x) for c in s.cars for x in c.steps if x.is_open and c.stock != "254903"
              and x.vendor in ("Route 309 Body Works", "Hatboro Auto Repair")), None)
pr = JS.set_status(j, s, s.person(other[1].vendor), other[0], other[1], JS.PARTS, "Front bumper cover",
                   j.today() + timedelta(days=2)) if other else ""
for c in k.cars:
    for x in c.steps:
        if x.job_status == JS.GLENSIDE: x.job_status_at = j.now() - timedelta(hours=3)
        elif x.job_status == JS.PARTS: x.job_status_at = j.now() - timedelta(hours=20)
msgs = [(m["person"], m["body"]) for m in sorted(j.db.messages(), key=lambda m: m["id"]) if m["id"] > n0 and m["direction"] != "in"]
out = json.dumps({"vendor": vr, "parts": pr, "msgs": msgs})`));
  console.log('statuses', JSON.stringify(js));
  // the board opens from a saved copy (Dec 22): say this device just saved something, so it's worked out now
  await ctx.addCookies([{ name: 'jimmy_saved', value: String(Math.floor(Date.now() / 1000) + 60), url: B }]);
  await p.goto(B + '/dashboard/board');
  await p.evaluate(() => document.querySelectorAll('*').forEach(e => { if (getComputedStyle(e).position !== 'fixed') return;
    if (e.getBoundingClientRect().top > 200) e.style.display = 'none'; else e.style.position = 'absolute'; }));
  await shot('p_status_board', [p.locator('#waitingonus + table'), p.locator('.tg', { hasText: 'Waiting on' }).first()]);
  // car cards (PR 98): on track / at risk / off track mark, days in step and in stock, "N need attention" per column
  const col = p.locator('section.col').first();
  await shot('p_board_cards', [col.locator('.ccard').first(), col.locator('.col-h')]);
  const J = 'Jimmy at Glenside Auto Sales: ';
  const mgr = js.msgs.find(m => m[1].includes('waiting on Glenside')) || ['', ''];
  const convos = {
    v_waiting: [['me', '254903 waiting on you, need the spare key'], ['them', J + 'thanks, got it:\n- ' + js.vendor]],
    s_waiting: [['them', mgr[1]]],
  };
  for (const [k2, v] of Object.entries(convos)) {
    await fetch(B + '/preview/phone/' + k2, { method: 'POST', body: JSON.stringify(v) });
    await p.goto(B + '/preview/phone/' + k2); await p.screenshot({ path: `shots/${k2}.png` });
    meta[k2] = { boxes: [], focus: 0, height: 844 };
  }

  // 5. final inspection (Ray, Mazda 254912)
  await p.goto(page('Ray Final'));
  const fc = card('stock 254912').first();
  await shot('p_final_list', [fc]);
  await submit(fc.locator('a:has-text("Start final inspection")'));
  const g = p.locator('form.insp').first();
  // the walkaround video goes straight from the phone to Cloudflare Stream: answer the upload here (nothing leaves this machine)
  const vsize = fs.statSync(M('walkaround.mp4')).size;
  // part of the video arrives, the rest waits until the box and the bar are filmed (p_video)
  let sentParts = 0, letGo; const filmed = new Promise(r => { letGo = r; });
  await p.route('https://upload.videodelivery.net/**', async r => {
    if (r.request().method() === 'PATCH' && ++sentParts > 1) await filmed;
    const at = r.request().method() === 'PATCH' ? (sentParts > 1 ? vsize : Math.floor(vsize * 0.42)) : 0;
    await r.fulfill({ status: r.request().method() === 'PATCH' ? 204 : 200, headers: {
      'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': 'PATCH, HEAD, OPTIONS',
      'Access-Control-Expose-Headers': 'Upload-Offset', 'Upload-Offset': String(at), 'Tus-Resumable': '1.0.0' } });
  });
  await g.locator('input.wvf').setInputFiles(M('walkaround.mp4'));
  await p.waitForSelector('form.insp .wv.done', { timeout: 30000 }).catch(e => console.log('upload?', e.message));
  await p.waitForSelector('#jvq', { timeout: 10000 }).catch(e => console.log('bar?', e.message));
  await p.waitForTimeout(1500);
  await g.locator('.wv').evaluate(e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 200));
  const inView = async l => { const x = await l.boundingBox(); return [x.x, x.y, x.width, x.height]; };
  meta.p_video = { boxes: [await inView(g.locator('.wv')), await inView(p.locator('#jvq'))], focus: 0, height: 844 };
  await p.screenshot({ path: 'shots/p_video.png' });
  letGo();
  await p.waitForFunction(() => window.JimmyVideos.jobs().then(l => l.every(x => x.status === 'done')), null, { timeout: 30000 })
    .catch(e => console.log('sent?', e.message));
  for (const key of ['body', 'pdr', 'glass', 'upholstery', 'mechanical', 'fluids', 'wheels', 'detail']) await pick(g, 'r_' + key, 'pass');
  await pick(g, 'parts', 'No');
  // known issues: a list to read, then one question after the categories (Dec 22): one is still there
  await g.locator('.kq label:has(input[value=some])').click();
  await g.locator('.kq .kt input').last().check();
  await shot('p_known', [g.locator('.ki')]);
  await shot('p_final_form', [g.locator('.ic[data-label="Body Damage"]'), g.locator('.kq')]);
  await submit(g.locator('button.save'));
  await shot('p_final_saved', [p.locator('#iflash, .flash').first()]);

  // the buyers' public page, /v/<stock>, with a stand-in for Cloudflare's player
  const poster = 'data:image/jpeg;base64,' + fs.readFileSync(M('walkaround.jpg')).toString('base64');
  await p.route('https://iframe.videodelivery.net/**', r => r.fulfill({ contentType: 'text/html', body:
    `<body style="margin:0;background:#000 url(${poster}) center/cover;font-family:system-ui;height:100vh;position:relative">
     <div style="position:absolute;left:50%;top:45%;transform:translate(-50%,-50%);width:76px;height:76px;border-radius:50%;
     background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center"><div style="margin-left:8px;width:0;height:0;
     border-left:28px solid #fff;border-top:18px solid transparent;border-bottom:18px solid transparent"></div></div>
     <div style="position:absolute;left:0;right:0;bottom:0;padding:8px 10px;color:#fff;font-size:13px;background:linear-gradient(transparent,rgba(0,0,0,.7))">0:00 / 2:04</div></body>` }));
  await p.goto(B + '/v/254912');
  await shot('p_buyer', [p.locator('h1'), p.locator('.pl')]);

  // 6. Thursday's auction list
  await p.goto(page('Dan Driver') + '/auction');
  await shot('p_auction', [p.locator('.sum').first(), p.locator('a:has-text("Download walkaround video links")')]);

  await p.goto(page('Dan Driver') + '/auction/missing');
  await shot('p_missing', [p.locator('button:has-text("It\'s there")').first()]);

  // the office TV board: a computer-sized screen, with the two "should be zero" tiles ringed
  const wide = await (await b.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 })).newPage();
  await wide.goto(B + '/tv/' + codes.tv); await wide.waitForTimeout(800);
  const tiles = [];
  for (const words of ['need a CR', 'not at auction yet']) {
    const t = wide.locator('.tile', { hasText: words }).first();
    const x = await t.boundingBox().catch(() => null); if (x) tiles.push([x.x, x.y, x.width, x.height]); else console.log('no box p_tv', words);
  }
  await wide.screenshot({ path: 'shots/p_tv.png' });
  meta.p_tv = { boxes: tiles, focus: 0, height: 800, desk: true };

  // a text: Ben's approval round
  const convo = [['them', J + '2 estimates to approve, with photos, on your list:\n' + 'https://jimmy.glensideauto.com/t/' + codes['Ben Catanese'] +
    '\n41) stock 254931 BodyShop: Route 309 Body Works $640\n42) stock 254931 Glass: Bucks Glass Co $240\nOr reply by text, e.g. 41Y 42Y (Y approve, N decline, Q 2nd quote, A/B pick a quote).'],
  ['me', '41Y 42Y'], ['them', J + 'done:\n- 2018 Toyota Highlander XLE, stock 254931: approved $640, Route 309 Body Works told to start\n- 2018 Toyota Highlander XLE, stock 254931: approved $240, Bucks Glass Co told to start']];
  await fetch(B + '/preview/phone/p_round', { method: 'POST', body: JSON.stringify(convo) });
  await p.goto(B + '/preview/phone/p_round'); await p.screenshot({ path: 'shots/p_round.png' });
  meta.p_round = { boxes: [], focus: 0, height: 844 };

  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1));
  await b.close();
})();
