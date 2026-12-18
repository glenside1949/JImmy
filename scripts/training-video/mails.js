// The email-only vendor video (Marc, Dec 18): Jimmy's emails as they look in a phone's mail app.
// Run after capture.js, against serve.py started with EMAIL_VENDOR=1. The words come from Jimmy's own
// templates (worded for email by templates.for_email), and the reply is read by Jimmy's real inbound handler.
const { chromium } = require('playwright'); const fs = require('fs');
const B = 'http://127.0.0.1:8765';
async function run(py) {
  const r = await fetch(B + '/preview/run', { method: 'POST', body: py });
  const t = await r.text(); try { return JSON.parse(t).out; } catch (e) { console.log('RUN FAIL', t.slice(0, 300)); return ''; }
}
const PRE = `from jimmy import templates as T, teamtexts as TT, todo
p = snap.person("Keystone Collision")
link = todo.page_link(j.cfg, p.name, j.db)
`;
(async () => {
  const morning = await run(PRE + `n, urgent = todo.summary(j, snap, p)
out = T.for_email(TT.digest_body(p, n, urgent, link))`);
  const ask = await run(PRE + `car = next(c for c in snap.cars if c.stock == "254903")
st = next(s for s in car.steps if s.vendor == p.name)
out = TT.with_link(j, p, T.for_email(T.vendor_checkin([(car, st)])), [car])`);
  const mine = '254903 yes, on track';
  const answer = await run(`import json\nout = json.dumps(j.handle_inbound("email", "service@keystone.example.com", ${JSON.stringify(mine)}))`);
  const boxes = {
    ve_morning: { subject: 'Jimmy: your list', msgs: [['jimmy', '8:00 AM', morning]] },
    ve_reply: { subject: 'Glenside Auto Sales', msgs: [['jimmy', '9:12 AM', ask], ['me', '9:40 AM', mine], ['jimmy', '9:40 AM', JSON.parse(answer || '[""]')[0]]] },
  };
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 });
  const p = await ctx.newPage(); const meta = JSON.parse(fs.readFileSync('meta.json'));
  for (const [k, v] of Object.entries(boxes)) {
    await fetch(B + '/preview/inbox/' + k, { method: 'POST', body: JSON.stringify(v) });
    await p.goto(B + '/preview/inbox/' + k); await p.screenshot({ path: `shots/${k}.png` });
    meta[k] = { boxes: [], focus: 0, height: 844 }; console.log('shot', k, JSON.stringify(v).slice(0, 400));
  }
  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1)); await b.close();
})();
