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


  /* ---------- قراءة اسم التمرين من نص الصورة (OCR في المتصفح، tesseract.js من jsdelivr) ---------- */
  var TJS = 'https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/';
  var ocrWorker = null, ocrFailed = false;
  function loadScript(src) {
    return new Promise(function (ok, bad) {
      var el = document.createElement('script'); el.src = src; el.onload = ok; el.onerror = function () { bad(new Error('load ' + src)); };
      document.head.appendChild(el);
    });
  }
  function getOcr() {
    if (ocrFailed) return Promise.resolve(null);
    if (!ocrWorker) {
      ocrWorker = loadScript(TJS + 'tesseract.min.js').then(function () {
        return window.Tesseract.createWorker('eng', 1, {
          workerPath: TJS + 'worker.min.js',
          corePath: 'https://cdn.jsdelivr.net/npm/tesseract.js-core@5.1.1/',
          langPath: 'https://cdn.jsdelivr.net/npm/@tesseract.js-data/eng@1.0.0/4.0.0_best_int'
        }).then(function (w) {
          /* الافتراضي في tesseract.js هو "كتلة واحدة" (6) وبيفوّت العناوين الكبيرة؛ 3 = تحليل تلقائي للصفحة */
          return w.setParameters({ tessedit_pageseg_mode: '3' }).then(function () { return w; });
        });
      }).catch(function () { ocrFailed = true; return null; });
    }
    return ocrWorker;
  }
  function canvasFor(file, maxw) {
    return new Promise(function (resolve) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var k = Math.min(1, maxw / img.naturalWidth), c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
        var g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url); resolve(c);
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(null); };
      img.src = url;
    });
  }
  var BRAND = /physio\s*expert/i;
  /* العنوان = أكبر سطر نص في الصورة (وأي سطر متصل بيه بنفس الحجم تقريبًا) */
  function pickTitle(lines) {
    var L = (lines || []).map(function (l) {
      return { t: (l.text || '').replace(/[^A-Za-z0-9 \-\/()&,'.]+/g, ' ').replace(/\s+/g, ' ').trim(),
               h: l.bbox.y1 - l.bbox.y0, y0: l.bbox.y0, y1: l.bbox.y1, c: l.confidence };
    }).filter(function (l) { return l.t.length >= 3 && l.c >= 55 && /[A-Za-z]{3}/.test(l.t) && !(/[.:]$/.test(l.t) || l.t.split(' ').length > 9) && !BRAND.test(l.t); });
    if (!L.length) return '';
    var top = L.reduce(function (a, b) { return b.h > a.h ? b : a; });
    L.sort(function (a, b) { return a.y0 - b.y0; });
    var i = L.indexOf(top), from = i, to = i;
    while (from > 0 && L[from].y0 - L[from - 1].y1 < top.h * 0.8 && L[from - 1].h >= top.h * 0.7) from--;
    while (to < L.length - 1 && L[to + 1].y0 - L[to].y1 < top.h * 0.8 && L[to + 1].h >= top.h * 0.7) to++;
    return L.slice(from, to + 1).map(function (l) { return l.t; }).join(' ').slice(0, 200);
  }
  function invertCanvas(c) {
    var o = document.createElement('canvas'); o.width = c.width; o.height = c.height;
    var g = o.getContext('2d'); g.drawImage(c, 0, 0);
    var d = g.getImageData(0, 0, o.width, o.height), p = d.data;
    for (var i = 0; i < p.length; i += 4) { var v = 255 - Math.round(0.299 * p[i] + 0.587 * p[i + 1] + 0.114 * p[i + 2]); p[i] = p[i + 1] = p[i + 2] = v; }
    g.putImageData(d, 0, 0); return o;
  }
  function strong(lines) {   /* في سطر كبير وواضح؟ */
    return (lines || []).some(function (l) { return l.bbox.y1 - l.bbox.y0 >= 28 && l.confidence >= 70 && /[A-Za-z]{3}/.test(l.text) && !BRAND.test(l.text) && !/[.:]\s*$/.test(l.text.trim()); });
  }
  /* لافتة العنوان: أطول شريط أفقي غامق (نص أبيض عليه) - زي الكروت. بنقصّه ونقراه لوحده فبيبقى أدق بكتير */
  function bannerCrop(c) {
    var g = c.getContext('2d'), W = c.width, H = c.height, x0 = Math.round(W * 0.1), x1 = Math.round(W * 0.9);
    var d = g.getImageData(x0, 0, x1 - x0, H).data, w = x1 - x0, best = null, run = null;
    var gap = 0;
    for (var y = 0; y < H; y++) {
      var dark = 0;
      for (var x = 0; x < w; x += 3) { var i = (y * w + x) * 4; if (0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2] < 110) dark++; }
      if (dark / Math.ceil(w / 3) > 0.3) { if (!run) run = { y0: y, y1: y }; run.y1 = y; gap = 0; }   /* صفوف فيها حروف بيضا بتقلّل الغامق، فنسامح */
      else if (run && ++gap > 6) { if (!best || run.y1 - run.y0 > best.y1 - best.y0) best = run; run = null; gap = 0; }
    }
    if (run && (!best || run.y1 - run.y0 > best.y1 - best.y0)) best = run;
    if (!best || best.y1 - best.y0 < H * 0.05 || best.y1 - best.y0 > H * 0.5) return null;
    var pad = 6, y0 = Math.max(0, best.y0 - pad), h = Math.min(H, best.y1 + pad) - y0;
    var o = document.createElement('canvas'); o.width = W; o.height = h; o.getContext('2d').drawImage(c, 0, y0, W, h, 0, 0, W, h);
    return invertCanvas(o);
  }
  function cleanTitle(t) {
    return (t || '').replace(/[^A-Za-z0-9 \-\/()&,'.]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 200);
  }
  function fullPage(w, c) {
    return w.setParameters({ tessedit_pageseg_mode: '3' }).then(function () { return w.recognize(c); }).then(function (r) {
      var lines = r.data.lines || [];
      if (strong(lines)) return pickTitle(lines);
      return w.recognize(invertCanvas(c)).then(function (r2) { return pickTitle(lines.concat(r2.data.lines || [])); });
    });
  }
  function readTitle(file) {
    return getOcr().then(function (w) {
      if (!w) return '';
      return canvasFor(file, 1100).then(function (c) {
        if (!c) return '';
        var crop = bannerCrop(c);
        function tryBanner(psm) {
          return w.setParameters({ tessedit_pageseg_mode: psm }).then(function () { return w.recognize(crop); }).then(function (r) {
            var t = cleanTitle(r.data.text);
            return (r.data.confidence >= 70 && /[A-Za-z]{3}/.test(t) && !BRAND.test(t)) ? t : '';
          });
        }
        var first = crop ? tryBanner('6').then(function (t) { return t || tryBanner('7'); }) : Promise.resolve('');
        return first.then(function (t) { return t || fullPage(w, c); }).then(function (t) { return t && t.length >= 5 ? t : ''; }).catch(function () { return ''; });
      });
    });
  }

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
