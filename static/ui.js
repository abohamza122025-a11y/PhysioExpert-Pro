/* واجهة عامة بدون inline handlers (عشان CSP من غير unsafe-inline للسكريبت) */
document.addEventListener('submit', function (e) {
  var m = e.target && e.target.getAttribute && e.target.getAttribute('data-confirm');
  if (m && !window.confirm(m)) { e.preventDefault(); }
}, true);
document.addEventListener('change', function (e) {
  var t = e.target;
  if (t && t.hasAttribute && t.hasAttribute('data-autosubmit') && t.form) { t.form.submit(); }
});
