const { chromium } = require('playwright');
const fs = require('fs');
const B = 'http://127.0.0.1:8765';
const codes = JSON.parse(fs.readFileSync('codes.json'));
const meta = {};
// EMAIL_VENDOR=1 (with serve.py EMAIL_VENDOR=1): the vendor uses email, so the text box stays unticked
const EMAIL = process.env.EMAIL_VENDOR === '1';
const M = f => process.cwd() + '/media/' + f;
async function run(py) {
  const r = await fetch(B + '/preview/run', { method: 'POST', body: py });
  const t = await r.text(); try { return JSON.parse(t).out; } catch (e) { console.log('RUN FAIL', t.slice(0, 300)); return ''; }
}
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: false, geolocation: { latitude: 40.1898, longitude: -76.4104 }, permissions: ['geolocation'] });
  // Marc: no phone numbers in the videos. Pages that show Jimmy's number say "Jimmy" instead (filming only).
  await ctx.addInitScript(() => document.addEventListener('DOMContentLoaded', () => {
    const re = /\(?\b\d{3}\)?[ .-]\d{3}-\d{4}\b/g, w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) if (re.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(re, 'Jimmy');
  }));
  const p = await ctx.newPage();
  async function box(loc) {
    return await loc.first().evaluate(e => { const r = e.getBoundingClientRect(); return [r.left, r.top + scrollY, r.width, r.height]; });
  }
  async function shot(name, hls = [], focus = null) {
    if (EMAIL) name = name.replace(/^v_/, 've_');  // the email-only vendor video's screens
    await p.waitForLoadState('networkidle');
    const boxes = [];
    for (const h of hls) { try { boxes.push(await box(typeof h === 'string' ? p.locator(h) : h)); } catch (e) { console.log('no box', name, String(h)); } }
    await p.evaluate(() => window.scrollTo(0, 0));  // the pinned "Back to my list" bar stays at the top of the shot
    await p.screenshot({ path: `shots/${name}.png`, fullPage: true });
    const H = await p.evaluate(() => document.documentElement.scrollHeight);
    meta[name] = { boxes, focus: focus !== null ? focus : (boxes[0] ? boxes[0][1] : 0), height: H };
    console.log('shot', name, JSON.stringify(meta[name]));
  }
  const page = c => B + '/t/' + codes[c];
  async function phone(key, lines) {
    await fetch(B + '/preview/phone/' + key, { method: 'POST', body: JSON.stringify(lines) });
    await p.goto(B + '/preview/phone/' + key); await shot('ph_' + key, [], 0);
  }
  async function tour(name, who, nexts = 0) {  // the first-time tour, opened as "Show me around" does (#tour)
    if (EMAIL) name = name.replace(/^v_/, 've_');
    await p.goto(page(who) + '#tour'); await p.waitForSelector('#tour.open, .tour.open', { timeout: 5000 }).catch(e => console.log('tour?', e.message));
    for (let i = 0; i < nexts; i++) { await p.locator('#tour .nx').click(); await p.waitForTimeout(200); }
    await p.waitForTimeout(400); await p.screenshot({ path: `shots/${name}.png` });
    meta[name] = { boxes: [], focus: 0, height: 844 }; console.log('shot', name);
  }
  async function submit(loc) { await Promise.all([p.waitForNavigation({ timeout: 20000 }).catch(e => console.log('nav?', e.message)), loc.click()]); await p.waitForLoadState('networkidle'); }
  const card = (txt) => p.locator('div.card', { hasText: txt });

  // ---------- prep: Joey approves the Escape estimate so Dee's list is staff-only
  const jp = await ctx.newPage();
  await jp.goto(page('Dee Detail'));
  const esc = jp.locator('div.card', { hasText: 'stock 254903' }).filter({ has: jp.locator('button[value=y]') });
  if (await esc.count()) { await esc.first().locator('button[value=y]').click(); await jp.waitForLoadState('networkidle'); }

  // ================= VENDOR =================
  await p.goto(B + '/preview/mail/Keystone%20Collision');
  await shot('v_mail_top', [p.getByText("What's in it for you").locator('..')], 0);
  await shot('v_mail_steps', [p.getByText('What to do first').locator('..')]);
  await p.goto(B + '/c/' + codes['Keystone Collision consent']);
  await shot('v_sign_top', [p.locator('.terms')], 0);
  await p.fill('#nm', 'Pat Morgan'); await p.fill('#ttl', 'Owner');
  await p.setInputFiles('input[name=coi]', M('coi.jpg')); await p.fill('#cx', '2027-09-30');
  const cv = p.locator('#sig'); await cv.scrollIntoViewIfNeeded(); const cb = await cv.boundingBox();
  await p.mouse.move(cb.x + 30, cb.y + cb.height * 0.6); await p.mouse.down();
  for (let i = 0; i <= 160; i++) { const t = i / 160; const a = t * Math.PI * 2 * 7; const amp = 16 + 10 * Math.sin(t * 5); await p.mouse.move(cb.x + 30 + t * (cb.width - 90) - 9 * Math.sin(a), cb.y + cb.height * 0.55 - amp * Math.cos(a) * (i % 37 < 20 ? 1 : 0.6)); }
  await p.mouse.up();
  await p.check('input[name=agree_agreement]'); if (!EMAIL) await p.check('input[name=agree]');
  await shot('v_sign_form', EMAIL ? [p.locator('label.agree').last()] : [p.locator('form.card')]);
  await submit(p.locator('form.card button:has-text("I agree and sign")'));
  await shot('v_signed', [], 0);
  // vendor page: the first-time tour, then the page
  await tour('v_tour', 'Keystone Collision', EMAIL ? 4 : 3);
  await p.goto(page('Keystone Collision'));
  await shot('v_page', [p.locator('.next, .hero, [class*=next]').first()], 0);
  const acc = card('stock 254901, Body work');
  await acc.locator('summary:has-text("Send estimate")').click();
  await acc.locator('input[name=amount]').fill('780');
  await acc.locator('input[name=note]').fill('Rear bumper repair and paint');
  await acc.locator('input[name=estimate_file]').setInputFiles(M('estimate.jpg'));
  await acc.locator('input[name=files]').setInputFiles([M('before1.jpg'), M('before2.jpg')]);
  await shot('v_estimate', [acc]);
  const n0 = await run('out=max(m["id"] for m in j.db.messages())');
  await submit(acc.locator('button[value=estimate]'));
  await shot('v_estimate_sent', [], 0);
  // Joey approves it
  await jp.goto(page('Joey'));
  const a254901 = jp.locator('div.card', { hasText: 'stock 254901' }).filter({ has: jp.locator('button[value=y]') });
  console.log('approve cards 254901', await a254901.count());
  if (await a254901.count()) { await a254901.first().locator('button[value=y]').click(); await jp.waitForLoadState('networkidle'); }
  const vtexts = await run(`import json\nout=json.dumps([(m["direction"],m["person"],m["body"]) for m in sorted(j.db.messages(),key=lambda m:m["id"]) if m["id"]>${n0} and m["channel"] in ("sms", "email") and m["person"]=="Keystone Collision"])`);
  fs.writeFileSync('vtexts.json', vtexts);
  await p.goto(page('Keystone Collision'));
  const job = card('stock 254901, Body work');
  await shot('v_job_approved', [job]);
  // job status (PR 117 job card): Working on it is one tap; Something else holds Waiting on something (a part and
  // its date, or Glenside), a new date, and extra work
  const wait = job.locator('details:has(summary:has-text("Something else"))');
  await wait.locator('summary').click();
  await wait.locator('input[name=what]').fill('Rear bumper cover');
  await wait.locator('input[name=eta]').fill('2026-12-18');
  await shot('v_status', [job.locator('button[value="status=working"]'), wait]);
  await wait.locator('summary').click();
  await job.locator('summary:has-text("Done")').click();
  await job.locator('input[name=files]').first().setInputFiles([M('after1.jpg'), M('after2.jpg')]).catch(e => console.log('no files input', e.message));
  await shot('v_done_form', [job.locator('button[value=done]'), job]);
  await job.locator('summary:has-text("Done")').click();
  const esc2 = card('stock 254903, Body work');
  await esc2.locator('summary:has-text("Done")').click();
  await esc2.locator('input[name=invoice_file]').setInputFiles(M('invoice.jpg')).catch(e => console.log('noinv', e.message));
  const finals = p.getByText('Final invoices:');
  await shot('v_invoice', [esc2.locator('button[value=invoice]')].concat(await finals.count() ? [finals.locator('..')] : []));
  await esc2.locator('summary:has-text("Done")').click();
  await job.locator('summary:has-text("Done")').click();
  await submit(job.locator('button[value=done]'));
  await shot('v_done_sent', [], 0);

  // ================= STAFF =================
  await p.goto(B + '/preview/mail/Dee%20Detail');
  await shot('s_mail_top', [], 0);
  await shot('s_mail_steps', [p.getByText('What to do first').locator('..')]);
  await tour('s_tour', 'Dee Detail', 0);
  await p.goto(page('Dee Detail'));
  await shot('s_page', [p.getByText('DO THIS NEXT').locator('..')], 0);
  const c1 = card('needs you').filter({ has: p.locator('textarea[name=answer]') }).first();
  await c1.locator('textarea[name=answer]').fill("Got it, the tint stays on.");
  await shot('s_answer', [c1]);
  await submit(c1.locator('button[value=answer]'));
  await shot('s_answered', [], 0);
  const d1 = card('Detail: 2019 Honda Accord').first();
  await shot('s_detail', [d1.locator('button[value=done]'), d1]);
  await submit(d1.locator('button[value=done]'));
  await shot('s_detail_done', [], 0);
  await p.locator('summary:has-text("Ask someone on the team")').click();
  const af = p.locator('details.card:has(summary:has-text("Ask someone on the team"))');
  await af.locator('select[name=to]').selectOption('Joey');
  await af.locator('textarea[name=body]').fill('@Joey the Malibu needs a new floor mat. Can you order one?');
  await af.locator('input[name=stock]').fill('254904');
  await shot('s_newask', [af]);
  await submit(af.locator('button[value=ask]'));
  await shot('s_newask_sent', [], 0);
  await p.locator('#help summary').click();
  await p.fill('#helpq', 'How do I find a car?');
  await shot('s_help', [p.locator('#help')]);
  await p.locator('#help button[type=submit]').click();
  await p.waitForTimeout(1500);
  await shot('s_help_answer', [p.locator('#help')]);
  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1));
  await b.close();
})();
