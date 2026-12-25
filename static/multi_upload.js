/* رفع صور تمارين مباشرة (من غير ZIP): الترميز لـ WebP بيتم في المتصفح، والسيرفر بيحفظ بس. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var input = $('mi-files'); if (!input) return;
  var MAXDIM = 1000, QUALITY = 0.80, BATCH_FILES = 12, BATCH_BYTES = 7 * 1024 * 1024;

  function stem(n) { return n.replace(/\.[A-Za-z0-9]+$/, ''); }

  function toWebp(file) {
    if (/\.webp$/i.test(file.name) && file.size <= 150000) return Promise.resolve(file);
    return new Promise(function (resolve) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        try {
          var k = Math.min(1, MAXDIM / Math.max(img.naturalWidth, img.naturalHeight));
          var c = document.createElement('canvas');
          c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
          var g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
          c.toBlob(function (b) {
            URL.revokeObjectURL(url);
            if (b && b.type === 'image/webp') resolve(new File([b], stem(file.name) + '.webp', { type: 'image/webp' }));
            else resolve(file);                 // المتصفح مش بيدعم WebP: نبعت الأصل والسيرفر يرمّزه
          }, 'image/webp', QUALITY);
        } catch (e) { URL.revokeObjectURL(url); resolve(file); }
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  }


  var readTitle = function (f) { return window.PhysioTitleOcr ? window.PhysioTitleOcr.readTitle(f) : Promise.resolve(''); };

  function row(tbody, r) {
    var tr = document.createElement('tr');
    [r.file, (r.label || '') + (r.source ? ' (' + r.source + ')' : ''), r.status + (r.note ? ' - ' + r.note : ''), (r.aliases || []).join(' | ')].forEach(function (t) {
      var td = document.createElement('td'); td.textContent = t; tr.appendChild(td);
    });
    tr.className = r.status === 'added' ? 'table-success' : r.status === 'error' ? 'table-danger' : r.status === 'retry' ? 'table-warning' : '';
    tbody.appendChild(tr);
  }

  function send(batch, labels) {
    var fd = new FormData();
    fd.append('labels', JSON.stringify(labels || []));
    fd.append('csrf_token', $('mi-csrf').value);
    batch.forEach(function (f) { fd.append('images', f, f.name); });
    return fetch($('mi-url').value, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (r) {
      var ct = r.headers.get('content-type') || '';
      if (ct.indexOf('json') < 0) throw new Error('Session expired or server error (' + r.status + ')');
      return r.json();
    });
  }

  $('mi-go').addEventListener('click', function () {
    var files = Array.prototype.slice.call(input.files || []);
    var status = $('mi-status'), tbody = $('mi-rows'), btn = $('mi-go');
    if (!files.length) { status.textContent = 'Choose images first.'; return; }
    btn.disabled = true; tbody.textContent = ''; $('mi-report').classList.remove('d-none');
    var convert = $('mi-convert').checked, useOcr = $('mi-ocr').checked, done = 0, added = 0, skipped = 0, failed = 0, queue = files.slice();

    function counts() { status.textContent = done + '/' + files.length + ' processed - ' + added + ' added, ' + skipped + ' skipped, ' + failed + ' failed'; }

    function next() {
      if (!queue.length) { btn.disabled = false; counts(); status.textContent += ' - finished.'; return; }
      var take = [], labels = [], bytes = 0;
      (function fill() {
        if (!queue.length || take.length >= BATCH_FILES || bytes >= BATCH_BYTES) return send_batch();
        var f = queue.shift();
        status.textContent = (useOcr ? 'Reading names from images... ' : 'Preparing... ') + done + '/' + files.length;
        (useOcr ? readTitle(f) : Promise.resolve('')).then(function (title) {
          return (convert ? toWebp(f) : Promise.resolve(f)).then(function (o) { take.push(o); labels.push(title); bytes += o.size; fill(); });
        });
      })();
      function send_batch() {
        send(take, labels).then(function (res) {
          if (!res.ok) throw new Error(res.error || 'Upload failed');
          var retry = [];
          res.report.forEach(function (r, i) {
            if (r.status === 'retry') { retry.push(take[i]); return; }
            row(tbody, r); done++;
            if (r.status === 'added') added++; else if (r.status === 'skipped') skipped++; else failed++;
          });
          queue = retry.concat(queue); counts(); next();
        }).catch(function (e) { status.textContent = 'Stopped: ' + e.message + ' (' + done + ' done). Run again - finished images are skipped.'; btn.disabled = false; });
      }
    }
    counts(); next();
  });
})();
