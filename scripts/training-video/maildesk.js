// Films html/*.html + plan.json from maildesk.py or kintonecosts.py -> shots/*.png + meta.json (boxes to ring, desk or phone)
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const plan = JSON.parse(fs.readFileSync('plan.json', 'utf8'));
  const meta = fs.existsSync('meta.json') ? JSON.parse(fs.readFileSync('meta.json', 'utf8')) : {};
  fs.mkdirSync('shots', { recursive: true });
  const b = await chromium.launch();
  for (const [name, how] of Object.entries(plan)) {
    const desk = how.desk;
    const ctx = await b.newContext(desk ? { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 }
      : { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
    const p = await ctx.newPage();
    let html = fs.readFileSync(`html/${name}.html`, 'utf8').replace(/https:\/\/jimmy\.example\.com/g, '');
    await p.setContent(html, { waitUntil: 'load' });
    if (how.wait) await p.waitForTimeout(how.wait);
    if (how.js) { await p.evaluate(how.js); await p.waitForTimeout(600); }
    await p.evaluate(() => {  // no first-visit tour, no broken avatar
      document.querySelectorAll('body *').forEach(e => {
        const s = getComputedStyle(e);
        if (s.position === 'fixed' && (e.textContent.includes('How Jimmy works') || s.backgroundColor.startsWith('rgba'))) e.remove();
      });
      document.querySelectorAll('img').forEach(i => { if (!i.src.startsWith('data:') && (!i.complete || !i.naturalWidth)) i.style.visibility = 'hidden'; });
      document.querySelectorAll('details').forEach(d => { if (d.querySelector('.em')) d.open = true; });
    });
    for (const sel of how.open || []) await p.evaluate(sel => document.querySelectorAll(sel).forEach(d => { d.open = true; }), sel);
    for (const sel of how.tick || []) await p.check(sel);
    for (const [sel, v] of Object.entries(how.select || {})) await p.selectOption(sel, v);
    for (const [sel, v] of Object.entries(how.type || {})) await p.fill(sel, v);
    for (const [sel, f] of Object.entries(how.files || {})) await p.setInputFiles(sel, f);
    if (how.at) await p.evaluate(([sel, off]) => { const e = document.querySelector(sel); if (e) window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - off); }, [how.at, how.off || 90]);
    if (how.top) await p.evaluate(() => window.scrollTo(window.scrollX, 0));
    await p.waitForTimeout(150);
    const boxes = await p.evaluate(([sels, full]) => sels.map(sel => {
      const e = document.querySelector(sel); if (!e) return [0, 0, 0, 0];
      const r = e.getBoundingClientRect();
      return [r.left, r.top + (full ? window.scrollY : 0), r.width, r.height];
    }), [how.hl || [], !desk && !how.view]);
    // view: a phone screen as it is after scrolling (sticky bars stay put), not the whole page
    await p.screenshot({ path: `shots/${name}.png`, fullPage: !desk && !how.view });
    meta[name] = { desk: !!desk, boxes };
    await ctx.close();
    console.log(name, JSON.stringify(boxes));
  }
  fs.writeFileSync('meta.json', JSON.stringify(meta, null, 1));
  await b.close();
})();
