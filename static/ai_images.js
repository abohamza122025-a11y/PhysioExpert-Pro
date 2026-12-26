/* مسودات الصور المولّدة: تعبئة النموذج، التوليد، الموافقة/الرفض (من غير inline handlers) */
(function () {
  var form = document.getElementById('ai-form'); if (!form) return;
  var $ = function (id) { return document.getElementById(id); };
  var tpl = {}; try { tpl = JSON.parse($('ai-templates').textContent); } catch (e) { /* فاضي */ }
  var msg = $('ai-msg'), csrf = $('ai-csrf').value;
  function say(t, good) { msg.className = 'small fw-bold ' + (good ? 'text-success' : 'text-danger'); msg.textContent = t; }
  function fill(kind, target, prompt) {
    $('ai-kind').value = kind; $('ai-target').value = target;
    $('ai-prompt').value = prompt || (tpl[kind] || '').replace('{t}', target);
    $('gen').scrollIntoView({ behavior: 'smooth' });
  }
  $('ai-kind').addEventListener('change', function () {
    var t = $('ai-target').value.trim(); if (t && !$('ai-prompt').value.trim()) fill(this.value, t);
  });
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest('button'); if (!b) return;
    if (b.classList.contains('ai-pick')) fill(b.getAttribute('data-kind'), b.getAttribute('data-target'));
    else if (b.classList.contains('ai-redo')) fill(b.getAttribute('data-kind'), b.getAttribute('data-target'), b.getAttribute('data-prompt'));
    else if (b.classList.contains('ai-approve') || b.classList.contains('ai-reject')) {
      var card = b.closest('.ai-draft'), ok = b.classList.contains('ai-approve');
      if (ok && !window.confirm('توافق إن الصورة دي تظهر للمستخدمين؟ اتأكد إنها صحيحة طبيًا.')) return;
      b.disabled = true;
      var fd = new FormData(); fd.append('csrf_token', csrf);
      fetch(card.getAttribute(ok ? 'data-approve' : 'data-reject'), { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
        .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || 'Failed'); return j; }); })
        .then(function (j) { card.remove(); say(ok ? 'اتقبلت وظهرت في "' + j.label + '".' : 'اترفضت.', true); })
        .catch(function (e) { b.disabled = false; say('فشل: ' + e.message, false); });
    }
  });
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var go = $('ai-go'); go.disabled = true; say('بيتولّد... ممكن ياخد لحد دقيقة.', true);
    fetch($('ai-url').value, { method: 'POST', body: new FormData(form), headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || ('Error ' + r.status)); return j; }); })
      .then(function () { say('اتولّدت المسودة. بتتحمّل في قايمة الانتظار...', true); window.location.hash = 'pending'; window.location.reload(); })
      .catch(function (e) { go.disabled = false; say(e.message, false); });
  });
})();
