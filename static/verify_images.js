/* مراجعة كل صور التمارين: قراءة العنوان من الصورة (PhysioTitleOcr) ومقارنته بالتمرين المربوطة بيه (الخادم بيقارن). */
(function () {
  var data;
  try { data = JSON.parse(document.getElementById('vf-data').textContent); } catch (e) { return; }
  var $ = function (id) { return document.getElementById(id); };
  var csrf = $('vf-csrf').value, checkUrl = $('vf-check-url').value;
  var relabelUrl = $('vf-relabel-url').value, deleteUrl = $('vf-delete-url').value;
  var rows = $('vf-rows'), msg = $('vf-msg'), bar = $('vf-bar');
  var KEY = ($('vf-key') && $('vf-key').value) || 'vf_ok_v1', ok = {}, results = {}, filter = 'mismatch', running = false, stopFlag = false;
  var byId = {}; data.forEach(function (it) { byId[it.id] = it; });

  function loadOk() { try { ok = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { ok = {}; } }
  function saveOk() { try { localStorage.setItem(KEY, JSON.stringify(ok)); } catch (e) { /* مش مهم */ } }
  function stamp(it) { return it.id + ':' + it.label; }   /* لو الاسم اتغيّر تتراجع من الأول */
  function say(t, good) { msg.className = 'small fw-bold mb-3 ' + (good ? 'text-success' : 'text-danger'); msg.textContent = t; }
  function post(url, fields) {
    var fd = new FormData(); fd.append('csrf_token', csrf);
    Object.keys(fields).forEach(function (k) { fd.append(k, fields[k]); });
    return fetch(url, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || j.ok === false) throw new Error(j.error || 'Failed'); return j; }); });
  }
  function counts() {
    var c = { mismatch: 0, unreadable: 0, ok: 0 };
    Object.keys(results).forEach(function (id) { c[results[id].status]++; });
    Object.keys(c).forEach(function (k) { $('c-' + k).textContent = c[k]; });
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function btn(label, cls, fn) { var b = el('button', 'btn btn-sm mb-1 me-1 ' + cls, label); b.type = 'button'; b.addEventListener('click', function () { fn(b); }); return b; }

  function setDone(id, status) { results[id].status = status; counts(); render(); }
  function relabel(id, name, b) {
    if (!name) { say('اختار أو اكتب اسم التمرين الأول.', false); return; }
    b.disabled = true;
    post(relabelUrl.replace('/0/', '/' + id + '/'), { exercise: name }).then(function (j) {
      byId[id].label = j.exercise; ok[stamp(byId[id])] = 1; saveOk(); delete results[id]; counts(); render();
      say('اتغيّر تمرين الصورة إلى "' + j.exercise + '".', true);
    }).catch(function (e) { b.disabled = false; say('فشل التغيير: ' + e.message, false); });
  }
  function del(id, b) {
    if (!window.confirm('تحذف الصورة دي نهائيًا؟')) return;
    b.disabled = true;
    post(deleteUrl.replace('/0/', '/' + id + '/'), {}).then(function () {
      delete results[id]; counts(); render(); say('اتحذفت الصورة.', true);
    }).catch(function (e) { b.disabled = false; say('فشل الحذف: ' + e.message, false); });
  }
  function keep(id) { ok[stamp(byId[id])] = 1; saveOk(); delete results[id]; counts(); render(); }

  function render() {
    var ids = Object.keys(results).filter(function (id) { return results[id].status === filter; });
    rows.textContent = '';
    if (!ids.length) {
      var tr0 = el('tr'), td0 = el('td', 'text-center text-muted py-4', Object.keys(results).length ? 'مفيش صور في القسم ده.' : 'اضغط "راجع كل الصور" للبدء.');
      td0.colSpan = 4; tr0.appendChild(td0); rows.appendChild(tr0); return;
    }
    ids.slice(0, 200).forEach(function (id) {
      var it = byId[id], r = results[id], tr = el('tr'), td;
      td = el('td'); var a = el('a'); a.href = it.url; a.target = '_blank'; a.rel = 'noopener';
      var im = el('img', 'vf-thumb'); im.src = it.url; im.loading = 'lazy'; im.alt = ''; a.appendChild(im); td.appendChild(a); tr.appendChild(td);
      td = el('td', '', it.label); td.setAttribute('dir', 'auto'); tr.appendChild(td);
      td = el('td', 'fw-bold', r.text || '—'); tr.appendChild(td);
      td = el('td');
      if (r.status === 'mismatch') {
        (r.exact || []).concat(r.near || []).forEach(function (n, i) {
          td.appendChild(btn('غيّر إلى: ' + n, i < (r.exact || []).length ? 'btn-success' : 'btn-outline-success', function (b) { relabel(id, n, b); }));
        });
      }
      var g = el('div', 'input-group input-group-sm mt-1'); g.style.maxWidth = '440px';
      var inp = el('input', 'form-control'); inp.setAttribute('list', 'vf-names'); inp.placeholder = 'اسم تمرين تاني...';
      g.appendChild(inp); g.appendChild(btn('غيّر', 'btn-outline-primary', function (b) { relabel(id, inp.value.trim(), b); }));
      td.appendChild(g);
      var act = el('div', 'mt-1');
      act.appendChild(btn('سيبها زي ما هي', 'btn-outline-secondary', function () { keep(id); }));
      act.appendChild(btn('احذف الصورة', 'btn-outline-danger', function (b) { del(id, b); }));
      td.appendChild(act); tr.appendChild(td); rows.appendChild(tr);
    });
    if (ids.length > 200) { var m = el('tr'), c = el('td', 'text-muted small text-center', 'بيتعرض أول 200 من ' + ids.length + '. عالج دول وهيظهر الباقي.'); c.colSpan = 4; m.appendChild(c); rows.appendChild(m); }
  }

  function flush(batch) {
    if (!batch.length) return Promise.resolve();
    return post(checkUrl, { items: JSON.stringify(batch) }).then(function (j) {
      j.results.forEach(function (r) {
        if (r.status === 'ok') { ok[stamp(byId[r.id])] = 1; results[r.id] = { status: 'ok', text: r.text }; }
        else results[r.id] = { status: 'mismatch', text: r.text, exact: r.exact, near: r.near };
      });
      saveOk(); counts(); render();
    });
  }
  function readOne(it) {
    return fetch(it.url, { credentials: 'same-origin' }).then(function (r) { if (!r.ok) throw new Error('img'); return r.blob(); })
      .then(function (b) { return window.PhysioTitleOcr.readTitle(new File([b], 'x.webp', { type: b.type || 'image/webp' })); })
      .catch(function () { return ''; });
  }
  function start() {
    if (running) return;
    if (!window.PhysioTitleOcr) { say('أداة القراءة لسه بتتحمّل، استنى ثواني وجرّب تاني.', false); return; }
    loadOk(); results = {};
    var queue = data.filter(function (it) { return !ok[stamp(it)]; });
    var skipped = data.length - queue.length, i = 0, batch = [];
    running = true; stopFlag = false; $('vf-start').disabled = true; $('vf-stop').disabled = false; counts(); render();
    (function step() {
      if (stopFlag || i >= queue.length) {
        flush(batch).catch(function (e) { say('فشل إرسال النتائج: ' + e.message, false); }).then(function () {
          running = false; $('vf-start').disabled = false; $('vf-stop').disabled = true; bar.style.width = '100%';
          var c = { m: $('c-mismatch').textContent, u: $('c-unreadable').textContent, o: $('c-ok').textContent };
          say((stopFlag ? 'اتوقف. ' : 'خلصت. ') + 'مطابقة: ' + c.o + ' | مش مطابقة: ' + c.m + ' | ما اتقراش: ' + c.u + (skipped ? ' | متخطّى (اتراجع قبل كده): ' + skipped : ''), !stopFlag);
        });
        return;
      }
      var it = queue[i++];
      bar.style.width = Math.round(i / queue.length * 100) + '%';
      say('بيراجع ' + i + ' / ' + queue.length + ' ...', true);
      readOne(it).then(function (text) {
        if (!text) { results[it.id] = { status: 'unreadable', text: '' }; counts(); return null; }
        batch.push({ id: it.id, text: text });
        if (batch.length >= 8) { var b = batch; batch = []; return flush(b); }
        return null;
      }).catch(function (e) { say('خطأ: ' + e.message, false); }).then(function () {
        if (filter === 'unreadable') render();
        step();
      });
    })();
  }
  $('vf-start').addEventListener('click', start);
  $('vf-stop').addEventListener('click', function () { stopFlag = true; });
  $('vf-reset').addEventListener('click', function () { ok = {}; saveOk(); say('اتمسحت الذاكرة. المراجعة الجاية هتبدأ من الأول.', true); });
  $('vf-tabs').addEventListener('click', function (ev) {
    var b = ev.target.closest('button[data-f]'); if (!b) return;
    filter = b.getAttribute('data-f'); render();
  });
})();
