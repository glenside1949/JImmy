/* Walkaround videos that keep sending while the inspector works on the next car (Marc's inspector, Dec 22).

A web page can't send anything once it's gone, and every tap in Jimmy opens a new page. So the video is
first copied into this browser's own storage in 5 MB pieces (seconds), and every Jimmy page carries on
sending what's left, straight to Cloudflare, from the last piece that arrived.

What phones allow: sending runs while a Jimmy page is on the screen. iPhones stop it when the phone is
locked or another app is opened; Android usually does so soon after. Nothing is lost: it carries on the
next time any Jimmy page is opened in the same browser. While sending, the page asks the phone to keep
its screen on.

jimmy/walkaround.py has the server side: the car passes only when Cloudflare has the whole video. */
(function () {
  'use strict';
  if (window.JimmyVideos) return;
  // Cloudflare: pieces of at least 5 MB, all the same size. The smallest loses least when a page closes.
  var CH = 5 * 1024 * 1024, SHOW_SENT = 10 * 60e3, OLD = 7 * 864e5;
  var files = {}, running = null, wake = null, live = {}, known = {}, lastPoll = 0, open = false;
  var sleepers = [];

  // ---- this browser's storage ----
  var dbp = null;
  function db() {
    return dbp || (dbp = new Promise(function (ok, no) {
      var r = indexedDB.open('jimmy-videos', 1);
      r.onupgradeneeded = function () {
        r.result.createObjectStore('jobs', { keyPath: 'id' });
        r.result.createObjectStore('chunks');
      };
      r.onsuccess = function () { ok(r.result); };
      r.onerror = r.onblocked = function () { dbp = null; no(r.error || new Error('blocked')); };
    }));
  }
  function tx(store, mode, fn) {
    return db().then(function (d) {
      return new Promise(function (ok, no) {
        var t = d.transaction(store, mode), q = fn(t.objectStore(store));
        t.oncomplete = function () { ok(q && q.result); };
        t.onerror = t.onabort = function () { no(t.error || new Error('storage')); };
      });
    });
  }
  var memJobs = {};  // when the browser has no storage at all, this page still sends its own video
  function jobs() {
    return tx('jobs', 'readonly', function (s) { return s.getAll(); }).catch(function () { return []; }).then(function (l) {
      var have = {};
      l.forEach(function (j) { have[j.id] = 1; });
      Object.keys(memJobs).forEach(function (k) { if (!have[k]) l.push(Object.assign({}, memJobs[k])); });
      return l.sort(function (a, b) { return a.ts - b.ts; });
    });
  }
  // Change some fields of a job, never bringing back one that was removed meanwhile.
  function patch(id, v) {
    if (memJobs[id]) Object.assign(memJobs[id], v);
    return tx('jobs', 'readwrite', function (s) {
      var g = s.get(id);
      g.onsuccess = function () { if (g.result) s.put(Object.assign(g.result, v)); };
    }).catch(function () {});
  }
  function dropChunks(id) {
    return tx('chunks', 'readwrite', function (s) { s.delete(IDBKeyRange.bound([id, 0], [id, 1e9])); }).catch(function () {});
  }
  function drop(id) {
    delete files[id]; delete memJobs[id]; delete live[id];
    if (running && running.id === id && running.xhr) running.xhr.abort();
    return tx('jobs', 'readwrite', function (s) { s.delete(id); }).catch(function () {}).then(function () { return dropChunks(id); });
  }
  function chunk(id, n) { return tx('chunks', 'readonly', function (s) { return s.get([id, n]); }); }
  // Bytes [off, off + CH) of the video: from the picked file on this page, else from storage.
  function piece(j, off) {
    var end = Math.min(off + CH, j.size);
    if (files[j.id]) return Promise.resolve(files[j.id].slice(off, end));
    var a = Math.floor(off / CH), b = Math.floor((end - 1) / CH), got = [];
    for (var n = a; n <= b; n++) got.push(chunk(j.id, n));
    return Promise.all(got).then(function (bufs) {
      if (bufs.some(function (x) { return !x; })) { var e = new Error('missing'); e.missing = true; throw e; }
      var bl = new Blob(bufs);
      return bl.slice(off - a * CH, end - a * CH);
    });
  }

  // ---- small helpers ----
  function mb(n) { return Math.max(1, Math.round(n / 1048576)) + ' MB'; }
  function sleep(ms) {
    return new Promise(function (ok) { var t = setTimeout(ok, ms); sleepers.push(function () { clearTimeout(t); ok(); }); });
  }
  function wakeUp() { sleepers.splice(0).forEach(function (f) { f(); }); }
  function post(url, body) {
    return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) {
        if (!r.ok) { var e = new Error('http ' + r.status); e.status = r.status; throw e; }
        return r.json();
      });
  }
  function tus(method, url, off, body, onprogress) {
    return new Promise(function (ok) {
      var x = new XMLHttpRequest();
      x.open(method, url);
      x.setRequestHeader('Tus-Resumable', '1.0.0');
      if (body) {
        x.setRequestHeader('Upload-Offset', String(off));
        x.setRequestHeader('Content-Type', 'application/offset+octet-stream');
        x.upload.onprogress = function (e) { onprogress(e.loaded); };
      }
      function end(st) { if (running) running.xhr = null; ok({ status: st, off: st ? parseInt(x.getResponseHeader('Upload-Offset'), 10) : NaN }); }
      x.onload = function () { end(x.status); };
      x.onerror = x.onabort = x.ontimeout = function () { end(0); };
      x.timeout = body ? 180000 : 20000;
      if (running) running.xhr = x;
      x.send(body || null);
    });
  }
  function info(file) {  // size of the picture and length, as far as this browser can tell
    return new Promise(function (ok) {
      var v = document.createElement('video'), u = URL.createObjectURL(file), t = setTimeout(done, 4000);
      function done() { clearTimeout(t); URL.revokeObjectURL(u); ok({ w: v.videoWidth || 0, h: v.videoHeight || 0, secs: isFinite(v.duration) ? v.duration || 0 : 0 }); }
      v.preload = 'metadata'; v.muted = true; v.onloadedmetadata = done; v.onerror = done; v.src = u;
    });
  }

  // ---- sending: one video at a time, one Jimmy tab at a time ----
  function sendable(j) { return j.status === 'sending' && (j.kept || files[j.id]); }
  function kick(steal) {
    if (running || (document.hidden && steal)) return;
    var me = running = { stop: false, id: '', xhr: null };
    function go() { return work(me); }
    var p = navigator.locks
      // the page being looked at takes over from one left in another tab (which a phone may have frozen)
      ? navigator.locks.request('jimmy-videos', steal ? { steal: true } : { ifAvailable: true }, function (l) { return l ? go() : null; })
      : go();
    Promise.resolve(p).catch(function () { me.stop = true; if (me.xhr) me.xhr.abort(); }).then(function () {
      if (running === me) running = null;
      screenOn(false); paint();
    });
  }
  function work(me) {
    return jobs().then(function (l) {
      var j = l.filter(sendable)[0];
      if (!j || me.stop) return;
      me.id = j.id; screenOn(true);
      return send(j, me).then(function () { return work(me); });
    });
  }
  function send(j, me) {
    var off = -1, tries = 0;  // -1: ask Cloudflare how much it has
    var at = j.off || 0;  // the last piece known to be in, for the percent shown
    function note(t) { if (off >= 0) at = off; live[j.id] = { off: at, note: t }; paint(); }
    function wait(status) {
      tries++; note(status ? '' : 'waiting for signal, trying again');
      if (status === 409 || status === 423) return sleep(1000);  // the last page's piece was still landing
      return sleep(Math.min(30000, 1000 * Math.pow(2, Math.min(tries, 5))));
    }
    function renew() {  // the link ran out: get a new one and start this video over
      return post(j.startUrl, { me: j.me, size: j.size, name: j.name, replaces: j.uid }).then(function (s) {
        if (s.error) return wait();
        document.querySelectorAll('.wvu').forEach(function (u) { if (u.value === j.uid) u.value = s.uid; });
        j.uid = s.uid; j.url = s.url; off = 0; j.renewed = (j.renewed || 0) + 1;
        if (j.renewed > 3) return patch(j.id, { status: 'error', why: 'Cloudflare keeps turning it down' }).then(function () { me.end = true; });
        return patch(j.id, { uid: j.uid, url: j.url, off: 0, renewed: j.renewed });
      }, function (e) {
        if (e.status === 403 || e.status === 401) { note('open the car from your list to carry on'); return sleep(30000); }
        return wait();
      });
    }
    function step() {
      if (me.stop) return;
      return jobs().then(function (l) {
        var cur = l.filter(function (x) { return x.id === j.id; })[0];
        if (!cur || !sendable(cur) || me.stop) return;  // removed or filmed again meanwhile
        if (off < 0) {
          return tus('HEAD', j.url, 0).then(function (r) {
            if (me.stop) return;
            if (r.status >= 200 && r.status < 300 && !isNaN(r.off)) { off = r.off; note(''); return; }
            if ([400, 401, 403, 404, 410].indexOf(r.status) >= 0) return renew();
            return wait(r.status);
          }).then(step);
        }
        if (off >= j.size) {
          live[j.id] = { off: j.size, note: '' }; lastPoll = 0;
          return patch(j.id, { status: 'checking', off: j.size }).then(tick);
        }
        note('');
        return piece(j, off).then(function (body) {
          return tus('PATCH', j.url, off, body, function (n) {
            live[j.id] = { off: off + n, note: '' }; paint();
          }).then(function (r) {
            if (me.stop) return;
            if (r.status >= 200 && r.status < 300) {
              off = isNaN(r.off) ? off + body.size : r.off; tries = 0;
              return patch(j.id, { off: off });
            }
            off = -1;  // whatever went wrong, ask how much arrived and go from there
            return wait(r.status);
          });
        }, function (e) {
          if (e && e.missing) return patch(j.id, { status: 'error', why: 'this phone no longer has all of it' });
          return wait();
        }).then(step);
      });
    }
    return Promise.resolve(step()).then(function () { delete live[j.id]; });
  }
  function screenOn(on) {
    if (!on) { if (wake) { wake.release().catch(function () {}); wake = null; } return; }
    if (wake || !navigator.wakeLock || document.hidden) return;
    navigator.wakeLock.request('screen').then(function (w) {
      wake = w; w.addEventListener('release', function () { if (wake === w) wake = null; });
      if (!running) screenOn(false);
    }).catch(function () {});
  }

  // ---- every few seconds: anything to send, and has Cloudflare finished with what was sent? ----
  function tick(first) {
    return jobs().then(function (l) {
      var now = Date.now();
      l.forEach(function (j) {
        // left the page while the video was still being copied: the phone doesn't have all of it
        if (!j.kept && !files[j.id] && j.status !== 'error' && j.status !== 'done' && now - j.beat > 60000)
          patch(j.id, { status: 'error', why: 'the page was left before the video was kept' });
        if ((j.status === 'done' && now - j.doneAt > SHOW_SENT) || now - j.ts > OLD) drop(j.id);
      });
      if (l.some(sendable)) kick(false);
      var ask = l.filter(function (j) { return j.status === 'checking' || (first === true && j.status === 'sending'); });
      if (!ask.length || document.hidden || now - lastPoll < 8000) { paint(l); return l; }
      lastPoll = now;
      return post('/video/status', { uids: ask.map(function (j) { return j.uid; }) }).then(function (s) {
        return Promise.all(ask.map(function (j) {
          var r = s[j.uid];
          if (!r) return;
          known[j.uid] = r;
          if (r.state === 'gone') return drop(j.id);
          if (r.state === 'error') return patch(j.id, { status: 'error', why: "it can't be played. Film it again" }).then(function () { return dropChunks(j.id); });
          if (r.state === 'done') {
            delete files[j.id];
            return patch(j.id, { status: 'done', doneAt: Date.now() }).then(function () { return dropChunks(j.id); });
          }
          // Cloudflare says it is still waiting for bytes this phone thinks it sent: look again
          if (r.state === 'waiting' && j.status === 'checking' && Date.now() - (j.again || j.ts) > 120000)
            return patch(j.id, { status: 'sending', again: Date.now() });
        }));
      }).catch(function () {}).then(function () { return jobs(); }).then(function (l2) { paint(l2); return l2; });
    });
  }

  // ---- the bar at the bottom of every page ----
  function el(tag, css, text) { var e = document.createElement(tag); if (css) e.style.cssText = css; if (text) e.textContent = text; return e; }
  function line(j) {
    var v = live[j.id] || {}, off = v.off == null ? j.off || 0 : v.off, pct = Math.min(99, Math.floor(100 * off / j.size));
    if (j.status === 'done') return '✓ Sent';
    if (j.status === 'error') return 'Not sent: ' + j.why;
    if (j.status === 'checking') return 'All sent. Cloudflare is getting it ready';
    if (v.note) return pct + '% · ' + v.note;
    if (live[j.id]) return pct + '% of ' + mb(j.size);
    return (off ? pct + '% · ' : '') + 'waiting its turn';
  }
  function paint(l) {
    if (!l) { jobs().then(paint); return; }
    boxes(l);
    var bar = document.getElementById('jvq');
    if (!l.length) { if (bar) { bar.remove(); document.body.style.marginBottom = ''; } return; }
    if (!bar) {
      bar = el('div', 'position:fixed;left:8px;right:8px;max-width:560px;margin:0 auto;z-index:1950;background:#1f2328;color:#fff;' +
        'border-radius:12px;box-shadow:0 4px 18px rgba(0,0,0,.35);font:600 15px/1.35 -apple-system,system-ui,sans-serif;overflow:hidden');
      bar.id = 'jvq'; bar.setAttribute('role', 'status');
      document.body.appendChild(bar);
    }
    var tabs = document.querySelector('.dtabs'), h = tabs && getComputedStyle(tabs).display !== 'none' ? tabs.offsetHeight : 0;
    bar.style.bottom = 'calc(' + (h + 8) + 'px' + (h ? '' : ' + env(safe-area-inset-bottom,0px)') + ')';
    var going = l.filter(function (j) { return j.status === 'sending'; }), bad = l.filter(function (j) { return j.status === 'error'; });
    var check = l.filter(function (j) { return j.status === 'checking'; });
    var total = 0, sent = 0;
    going.forEach(function (j) { total += j.size; sent += live[j.id] ? live[j.id].off : j.off || 0; });
    var head = bad.length ? (bad.length > 1 ? bad.length + ' videos were' : '1 video was') + ' not sent. Tap to see' + (going.length ? ' · ' + going.length + ' sending' : '')
      : going.length ? 'Sending ' + (going.length > 1 ? going.length + ' videos' : 'video ' + (going[0].stock || '')) + ' · ' + Math.floor(100 * sent / total) + '%'
      : check.length ? 'Video sent, getting it ready to play' : '✓ ' + (l.length > 1 ? 'All videos' : 'Video') + ' sent';
    var sig = [open, bad.length, going.length, check.length].concat(l.map(function (j) { return j.id + j.status; })).join('|');
    var pct = total ? 100 * sent / total : 100;
    if (bar.dataset.sig === sig) {  // same rows: only change the words, so a tap is never lost to a redraw
      bar.querySelector('.jvqh').textContent = head;
      if (bar.querySelector('.jvqp')) bar.querySelector('.jvqp').style.width = pct + '%';
      bar.querySelectorAll('.jvql').forEach(function (e, i) { e.textContent = line(l[i]); });
      return;
    }
    bar.dataset.sig = sig;
    var armed = bar.querySelector('[data-armed]'), armedId = armed ? armed.dataset.armed : '';
    bar.textContent = '';
    var top = el('button', 'display:block;width:100%;min-height:48px;text-align:left;border:0;margin:0;border-radius:0;padding:10px 14px;color:#fff;font:inherit;background:' +
      (bad.length ? '#b71c1c' : going.length || check.length ? '#1f2328' : '#2e7d32'));
    top.type = 'button'; top.className = 'jvqt'; top.setAttribute('aria-expanded', open);
    var hd = el('span', '', head); hd.className = 'jvqh'; top.appendChild(hd);
    top.appendChild(el('span', 'float:right', open ? '▾' : '▴'));
    if (going.length) {
      top.appendChild(el('div', 'font-weight:400;font-size:13px;color:#dfe3e8', 'You can go on to the next car. Keep Jimmy open with the screen on.'));
      var tr = el('div', 'height:5px;background:#4a5058;border-radius:3px;margin-top:6px;overflow:hidden');
      var fill = el('div', 'height:100%;background:#66bb6a;width:' + pct + '%'); fill.className = 'jvqp'; tr.appendChild(fill);
      top.appendChild(tr);
    }
    top.onclick = function () { open = !open; paint(); };
    bar.appendChild(top);
    if (open) {
      var list = el('div', 'background:#fff;color:#1f2328;max-height:45vh;overflow:auto');
      l.forEach(function (j) {
        var row = el('div', 'padding:10px 14px;border-top:1px solid #e6e8ec;font-weight:400;font-size:14px'); row.className = 'jvqr';
        var a = el('a', 'font-weight:700;color:#14365d', ((j.stock || '') + ' ' + (j.car || '')).trim() || 'Video');
        a.href = j.startUrl.replace(/\/video\/start$/, '') + (j.me ? '?me=' + encodeURIComponent(j.me) : '') + '#inspect';
        row.appendChild(a);
        var ln = el('div', j.status === 'error' ? 'color:#b71c1c;font-weight:600' : '', line(j)); ln.className = 'jvql'; row.appendChild(ln);
        if (j.status === 'error') {
          var b = el('button', 'min-height:40px;margin-top:6px;padding:6px 12px;border-radius:8px;border:1px solid #c9cdd3;background:#fff;color:#33373d;font:600 14px sans-serif');
          b.type = 'button'; b.textContent = armedId === j.id ? 'Tap again to remove' : 'Remove from this list';
          if (armedId === j.id) b.dataset.armed = j.id;
          b.onclick = function () {
            if (!b.dataset.armed) { b.dataset.armed = j.id; b.textContent = 'Tap again to remove'; return; }
            drop(j.id).then(function () { paint(); });
          };
          row.appendChild(b);
        }
        list.appendChild(row);
      });
      bar.appendChild(list);
    }
    document.body.style.marginBottom = (top.offsetHeight + 24) + 'px';  // never sits on top of a Save button
  }

  // ---- the video box on the final check ----
  function boxes(l) {
    document.querySelectorAll('.wv[data-start]').forEach(function (box) {
      var u = box.querySelector('.wvu');
      if (!box.dataset.job && u && !u.value) {  // picked before, page left or save turned back: this phone still has it
        var mine = l.filter(function (j) {
          return j.startUrl === box.dataset.start && j.kept && j.status !== 'error' && known[j.uid] && !known[j.uid].saved;
        }).pop();
        if (mine) { box.dataset.job = mine.id; u.value = mine.uid; ready(box, mine); }
      }
      var j = l.filter(function (x) { return x.id === box.dataset.job; })[0];
      if (!j || box.dataset.busy === 'copy') return;
      var off = live[j.id] ? live[j.id].off : j.off || 0;
      bar(box, j.status === 'done' || j.status === 'checking' ? 1 : off / j.size);
      if (j.status === 'error') { if (u) u.value = ''; box.classList.remove('done'); box.dataset.busy = ''; say(box, line(j)); return; }
      if (box.dataset.busy === 'stay') {
        if (j.status === 'checking' || j.status === 'done') { box.dataset.busy = ''; ready(box, j); }
        else { say(box, line(j) + '. This phone has no room to keep the video, so stay on this page until it says Uploaded.'); return; }
      }
      if (j.status === 'done' || j.status === 'checking') say(box, 'Uploaded ' + mb(j.size) + (u ? '. You can save the check now.' : '. The car passes as soon as it plays.'));
      else say(box, 'Kept on this phone ✓ ' + (u ? 'Save the check and go to the next car' : 'You can go to the next car') + ' while it sends (' + line(j) + '). Keep Jimmy open.');
    });
  }
  function say(box, t) { box.querySelector('.wvp').style.display = 'block'; var e = box.querySelector('.wvt'); if (e.textContent !== t) e.textContent = t; }
  function bar(box, f) { box.querySelector('.wvbar span').style.width = (100 * f).toFixed(1) + '%'; }
  function ready(box, j) {
    var u = box.querySelector('.wvu'); if (u) u.value = j.uid;
    box.classList.add('done'); box.querySelector('.wvl').textContent = '✓ Video ready (tap to replace)';
  }
  function picked(box, file) {
    var u = box.querySelector('.wvu'), q = box.querySelector('.wvq'), form = box.closest('form');
    var me = form ? (form.querySelector('input[name=me]') || {}).value || '' : box.dataset.me || '';
    var Q = +box.dataset.q || 720, before = box.dataset.job, old = (u && u.value) || box.dataset.replace || '';
    if (box.dataset.busy === 'copy') return;
    if (u) u.value = '';
    box.dataset.job = ''; box.dataset.busy = 'copy'; box.classList.remove('done'); q.style.display = 'none';
    bar(box, 0); say(box, 'Getting the video ready...');
    function stop(t) { box.dataset.busy = ''; say(box, t); }
    info(file).then(function (m) {
      if (m.secs > +box.dataset.max) return stop('That video is ' + Math.round(m.secs / 60) + ' minutes long. The limit is ' + (box.dataset.max / 60) + ': film a shorter walkaround.');
      var s = Math.min(m.w, m.h), bps = m.secs ? file.size / m.secs : 0;
      if (s > Q || bps > (Q > 720 ? 4e6 : 2.5e6)) {
        q.textContent = 'This video is ' + (s > 1080 ? '4K' : s > Q ? s + 'p' : 'very high quality') + ' (' + mb(file.size) + '), bigger than the ' + Q +
          'p we use, so it takes longer to send. Next time set the camera to ' + Q + 'p HD at 30 fps (iPhone: Settings > Camera > Record Video).';
        q.style.display = 'block';
      }
      return post(box.dataset.start, { me: me, size: file.size, name: file.name, replaces: old, about: m }).then(function (s2) {
        if (s2.error) return stop(s2.error);
        var j = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 8), uid: s2.uid, url: s2.url, size: file.size, name: file.name,
          stock: box.dataset.stock, car: box.dataset.car, startUrl: box.dataset.start, me: me, kept: false, off: 0,
          status: 'sending', ts: Date.now(), beat: Date.now() };
        files[j.id] = file; memJobs[j.id] = j; box.dataset.job = j.id;
        if (!u) box.dataset.replace = s2.uid;
        return (before ? drop(before) : Promise.resolve())
          .then(function () { return tx('jobs', 'readwrite', function (st) { st.put(Object.assign({}, j)); }); })
          .then(function () { kick(false); return keep(box, j, file); })
          .then(function () { return patch(j.id, { kept: true }); })
          .then(function () { delete memJobs[j.id]; box.dataset.busy = ''; ready(box, j); paint(); },
            function () {  // no room, or private browsing: send it from this page, as before
              box.dataset.busy = 'stay'; dropChunks(j.id); kick(false); paint();
            });
      });
    }).catch(function () { stop('Could not start the upload. Check the signal and pick the video again.'); });
  }
  function keep(box, j, file) {
    var n = 0, total = Math.ceil(file.size / CH);
    function next() {
      if (n >= total) return;
      return file.slice(n * CH, (n + 1) * CH).arrayBuffer().then(function (buf) {
        return tx('chunks', 'readwrite', function (s) { s.put(buf, [j.id, n]); });
      }).then(function () {
        n++; bar(box, n / total); say(box, 'Keeping it on this phone... ' + Math.round(100 * n / total) + '%. Stay on this page a moment.');
        return patch(j.id, { beat: Date.now() });
      }).then(next);
    }
    return Promise.resolve(next());
  }
  document.addEventListener('change', function (e) {
    var f = e.target, box = f && f.classList && f.classList.contains('wvf') && f.closest('.wv[data-start]');
    if (box && f.files[0]) picked(box, f.files[0]);
  });
  document.addEventListener('submit', function (e) {
    var box = e.target.querySelector && e.target.querySelector('.wv[data-busy]');
    if (!box || !box.dataset.busy) return;
    var failed = e.target.querySelector('.ic input[type=radio][value=fail]:checked:not([name=parts])');
    if (box.dataset.busy === 'stay' && failed) return;  // a failed check doesn't need the video
    e.preventDefault(); e.stopImmediatePropagation();
    box.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, true);

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) return;
    wakeUp(); lastPoll = 0;
    if (running) screenOn(true);
    jobs().then(function (l) { if (l.some(sendable)) kick(true); });
    tick();
  });
  window.addEventListener('online', wakeUp);
  window.addEventListener('pageshow', function (e) { if (e.persisted) { lastPoll = 0; tick(true); } });
  setInterval(tick, 4000);
  window.JimmyVideos = { jobs: jobs };
  jobs().then(function (l) { if (l.some(sendable)) kick(true); return tick(true); });
})();
