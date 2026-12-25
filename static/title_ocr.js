/* قراءة عنوان التمرين من الصورة (OCR في المتصفح، tesseract.js من jsdelivr). بتتشارك بين رفع الصور وصفحة ربط الصور. */
(function () {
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
    var d = g.getImageData(x0, 0, x1 - x0, H).data, w = x1 - x0, best = null, run = null, runs = [];
    var gap = 0;
    for (var y = 0; y < H; y++) {
      var dark = 0;
      for (var x = 0; x < w; x += 3) { var i = (y * w + x) * 4; if (0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2] < 110) dark++; }
      if (dark / Math.ceil(w / 3) > 0.3) { if (!run) run = { y0: y, y1: y }; run.y1 = y; gap = 0; }   /* صفوف فيها حروف بيضا بتقلّل الغامق، فنسامح */
      else if (run && ++gap > 6) { runs.push(run); run = null; gap = 0; }
    }
    if (run) runs.push(run);
    /* العنوان في أعلى الصورة: نختار أعلى شريط حجمه قريب من أكبر شريط (مش بس الأطول، لأن في كروت فيها شرائط تانية زي USED IN PROTOCOLS) */
    runs = runs.filter(function (r) { return r.y1 - r.y0 >= H * 0.05 && r.y1 - r.y0 <= H * 0.5; });
    var maxH = runs.reduce(function (m, r) { return Math.max(m, r.y1 - r.y0); }, 0);
    runs.sort(function (a, b) { return a.y0 - b.y0; });
    for (var ri = 0; ri < runs.length; ri++) if (runs[ri].y1 - runs[ri].y0 >= maxH * 0.6) { best = runs[ri]; break; }
    if (!best) return null;
    if (!best || best.y1 - best.y0 < H * 0.05 || best.y1 - best.y0 > H * 0.5) return null;
    var pad = 6, y0 = Math.max(0, best.y0 - pad), h = Math.min(H, best.y1 + pad) - y0;
    /* نحدد المدى الأفقي للشريط الغامق نفسه (من غير اللوجو/الخلفية البيضا اللي على جنبه) */
    var d2 = g.getImageData(0, best.y0, W, Math.max(1, best.y1 - best.y0)).data, rowsN = Math.max(1, best.y1 - best.y0), cols = new Array(W), x;
    for (x = 0; x < W; x++) {
      var dk = 0;
      for (var yy = 0; yy < rowsN; yy += 2) { var j = (yy * W + x) * 4; if (0.299 * d2[j] + 0.587 * d2[j + 1] + 0.114 * d2[j + 2] < 110) dk++; }
      cols[x] = dk / Math.ceil(rowsN / 2) > 0.45;
    }
    var seg = null, cur = null, miss = 0;
    for (x = 0; x < W; x++) {
      if (cols[x]) { if (!cur) cur = { a: x, b: x }; cur.b = x; miss = 0; }
      else if (cur && ++miss > 10) { if (!seg || cur.b - cur.a > seg.b - seg.a) seg = cur; cur = null; miss = 0; }
    }
    if (cur && (!seg || cur.b - cur.a > seg.b - seg.a)) seg = cur;
    if (!seg || seg.b - seg.a < W * 0.2) seg = { a: 0, b: W - 1 };
    function piece(xa, xb) {
      var w = Math.max(8, xb - xa), sc = Math.max(1, Math.min(2, 1600 / w));
      var o = document.createElement('canvas'); o.width = Math.round(w * sc); o.height = Math.round(h * sc);
      var og = o.getContext('2d'); og.fillStyle = '#fff'; og.fillRect(0, 0, o.width, o.height);
      og.drawImage(c, xa, y0, w, h, 0, 0, o.width, o.height);
      return invertCanvas(o);
    }
    /* العنوان الإنجليزي بيكون في أول ~70% من الشريط؛ الجزء العربي في الآخر بيبوّظ القراءة، فنجرّب الجزء الأول الأول */
    return [piece(seg.a, seg.a + Math.round((seg.b - seg.a) * 0.7)), piece(seg.a, seg.b)];
  }
  function garbage(t) {   /* كلمة فيها حروف كبيرة وصغيرة متلخبطة (YsSsig) = قراءة غلط */
    return t.split(' ').some(function (w) { return (w.match(/[A-Z]/g) || []).length >= 2 && (w.match(/[a-z]/g) || []).length >= 2 && !/^[A-Z][a-z]+[A-Z][a-z]+$/.test(w) && !/^(Mc|Mac)[A-Z]/.test(w); }) || /\b(\w+) \1\b/i.test(t);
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
        var crops = bannerCrop(c) || [];
        function tryCrop(cv, psm) {
          return w.setParameters({ tessedit_pageseg_mode: psm }).then(function () { return w.recognize(cv); }).then(function (r) {
            var t = cleanTitle(r.data.text);
            return (r.data.confidence >= 65 && /[A-Za-z]{3}/.test(t) && !BRAND.test(t) && !garbage(t)) ? t : '';
          });
        }
        var first = Promise.resolve('');
        crops.forEach(function (cv) {
          first = first.then(function (t) { return t || tryCrop(cv, '7'); }).then(function (t) { return t || tryCrop(cv, '6'); });
        });
        return first.then(function (t) { return t || fullPage(w, c); })
          .then(function (t) { return t && t.length >= 5 && !garbage(t) ? t : ''; }).catch(function () { return ''; });
      });
    });
  }
  window.PhysioTitleOcr = { readTitle: readTitle };
})();
