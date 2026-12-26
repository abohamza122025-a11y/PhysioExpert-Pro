/* ربط صور الإلكترود غير المربوطة بحالة (بدون إعادة تحميل الصفحة) */
(function () {
  var csrf = document.getElementById('el-csrf'), url = document.getElementById('el-group-url'), msg = document.getElementById('el-msg');
  if (!csrf || !url) return;
  function say(t, good) { msg.className = 'small fw-bold mb-2 ' + (good ? 'text-success' : 'text-danger'); msg.textContent = t; }
  function link(tr, cond, btn) {
    if (!cond || cond.length < 3) { say('اختار أو اكتب اسم الحالة الأول.', false); return; }
    var fd = new FormData(); fd.append('csrf_token', csrf.value); fd.append('label', tr.getAttribute('data-label')); fd.append('condition', cond);
    btn.disabled = true;
    fetch(url.value, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || 'Failed'); return j; }); })
      .then(function (j) { tr.remove(); say('اتربطت ' + j.linked + ' صورة بـ "' + j.condition + '".', true); })
      .catch(function (e) { btn.disabled = false; say('فشل الربط: ' + e.message, false); });
  }
  document.addEventListener('click', function (ev) {
    var tr = ev.target.closest('tr[data-label]'); if (!tr) return;
    if (ev.target.classList.contains('el-pick')) link(tr, ev.target.textContent.trim(), ev.target);
    else if (ev.target.classList.contains('el-link')) link(tr, tr.querySelector('.el-cond').value.trim(), ev.target);
  });
})();
