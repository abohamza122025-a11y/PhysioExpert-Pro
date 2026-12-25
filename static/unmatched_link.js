(function () {
  var rows = document.getElementById('ul-rows'), msg = document.getElementById('ul-msg');
  if (!rows) return;
  var csrf = document.getElementById('ul-csrf').value, url = document.getElementById('ul-url').value;
  function say(text, ok) { msg.className = 'small fw-bold mb-2 ' + (ok ? 'text-success' : 'text-danger'); msg.textContent = text; }
  function bump(id, d) { var el = document.getElementById(id); el.textContent = Math.max(0, (parseInt(el.textContent, 10) || 0) + d); }
  function link(tr, exercise, btn) {
    if (!exercise) { say('اكتب أو اختار اسم التمرين الأول.', false); return; }
    var fd = new FormData();
    fd.append('csrf_token', csrf); fd.append('label', tr.getAttribute('data-label')); fd.append('exercise', exercise);
    tr.querySelectorAll('button').forEach(function (b) { b.disabled = true; });
    fetch(url, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok && j.ok, j: j }; }); })
      .then(function (res) {
        if (!res.ok) throw new Error((res.j && res.j.error) || 'Failed');
        bump('ul-count', -(parseInt(tr.getAttribute('data-n'), 10) || 0)); bump('ul-groups', -1);
        say('تم ربط ' + res.j.linked + ' صورة بـ "' + res.j.exercise + '"', true);
        tr.parentNode.removeChild(tr);
      })
      .catch(function (e) {
        tr.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
        say('فشل الربط: ' + e.message + ' (لو الصفحة قديمة حدّثها).', false);
      });
  }
  var search = document.getElementById('ul-search');
  if (search) search.addEventListener('input', function () {
    var k = search.value.trim().toLowerCase();
    rows.querySelectorAll('tr[data-label]').forEach(function (tr) {
      tr.style.display = !k || tr.getAttribute('data-label').toLowerCase().indexOf(k) !== -1 ? '' : 'none';
    });
  });
  var suggestUrl = document.getElementById('ul-suggest').value;
  function readOne(tr) {
    var out = tr.querySelector('.ul-read-out'), btn = tr.querySelector('.ul-read');
    if (!window.PhysioTitleOcr) { out.textContent = ' أداة القراءة لسه بتتحمل، جرّب تاني.'; return Promise.resolve(); }
    btn.disabled = true; out.textContent = ' بيقرأ...';
    return fetch(tr.getAttribute('data-img'), { credentials: 'same-origin' }).then(function (r) { return r.blob(); })
      .then(function (b) { return window.PhysioTitleOcr.readTitle(new File([b], 'x.webp', { type: b.type || 'image/webp' })); })
      .then(function (text) {
        if (!text) { out.textContent = ' ما قدرتش أقرأ اسم من الصورة.'; return; }
        return fetch(suggestUrl + '?text=' + encodeURIComponent(text), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
          out.textContent = ''; var lab = document.createElement('b'); lab.textContent = ' الاسم في الصورة: ' + text + ' '; out.appendChild(lab);
          var any = false;
          (j.exact || []).concat(j.matches || []).forEach(function (n, i) {
            any = true; var bt = document.createElement('button'); bt.type = 'button';
            bt.className = 'btn btn-sm mb-1 me-1 ul-link ' + (i < (j.exact || []).length ? 'btn-success' : 'btn-outline-success');
            bt.setAttribute('data-exercise', n); bt.textContent = n; out.appendChild(bt);
          });
          if (!any) out.appendChild(document.createTextNode('(مفيش تمرين مطابق لده في البروتوكولات)'));
        });
      })
      .catch(function () { out.textContent = ' فشلت القراءة.'; })
      .then(function () { btn.disabled = false; });
  }
  var allBtn = document.getElementById('ul-ocr-all');
  if (allBtn) allBtn.addEventListener('click', function () {
    var trs = Array.prototype.slice.call(rows.querySelectorAll('tr[data-label]')).filter(function (t) { return t.style.display !== 'none'; });
    allBtn.disabled = true; var i = 0;
    (function step() {
      if (i >= trs.length) { allBtn.disabled = false; say('خلصت قراءة ' + trs.length + ' صورة.', true); return; }
      say('بيقرأ ' + (i + 1) + ' / ' + trs.length + '...', true);
      readOne(trs[i++]).then(step);
    })();
  });
  rows.addEventListener('click', function (ev) {
    var b = ev.target.closest('button'); if (!b) return;
    var tr = b.closest('tr');
    if (b.classList.contains('ul-read')) readOne(tr);
    else if (b.classList.contains('ul-link')) link(tr, b.getAttribute('data-exercise'), b);
    else if (b.classList.contains('ul-link-custom')) link(tr, tr.querySelector('.ul-custom').value.trim(), b);
  });
})();
