/* محوّل صور لـ WebP بيشتغل بالكامل في متصفح الأدمن: مفيش رفع للسيرفر ولا قاعدة البيانات.
   المتصفح بيفك الصورة ويصغّرها ويرمّزها، وبعدين تنزّلها واحدة واحدة أو كلها في ZIP. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  if (!$('wc-files')) return;
  var IMG_RE = /\.(png|jpe?g|webp|bmp|gif|avif)$/i;
  var items = [], busy = false;

  function fmt(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }
  function stem(n) { return n.replace(/\.[A-Za-z0-9]+$/, ''); }
  function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }

  var canWebp = (function () {
    try { var c = document.createElement('canvas'); c.width = c.height = 1; return c.toDataURL('image/webp').indexOf('data:image/webp') === 0; }
    catch (e) { return false; }
  })();
  if (!canWebp) { $('wc-unsupported').classList.remove('d-none'); $('wc-go').disabled = true; }

  function add(files) {
    Array.prototype.forEach.call(files, function (f) {
      if (!IMG_RE.test(f.name) && !/^image\//.test(f.type)) return;
      items.push({ file: f, status: 'waiting', out: null, outName: '' });
    });
    render();
  }

  function render() {
    var tb = $('wc-rows'); tb.textContent = '';
    var before = 0, after = 0, done = 0;
    items.forEach(function (it, i) {
      var tr = document.createElement('tr');
      function td(txt, cls) { var c = document.createElement('td'); c.textContent = txt; if (cls) c.className = cls; tr.appendChild(c); return c; }
      td(it.file.name, 'ps-3 text-break');
      td(fmt(it.file.size), 'text-end text-muted');
      td(it.out ? fmt(it.out.size) : '-', 'text-end');
      var saved = it.out ? Math.round((1 - it.out.size / it.file.size) * 100) : null;
      td(saved === null ? '' : (saved > 0 ? '-' + saved + '%' : (saved === 0 ? '0%' : '+' + (-saved) + '%')), 'text-end ' + (saved > 0 ? 'text-success fw-semibold' : 'text-muted'));
      var st = td(it.status, it.status === 'done' ? 'text-success' : (it.status === 'failed' ? 'text-danger' : 'text-muted'));
      var a = td('', 'text-end pe-3');
      if (it.out) {
        var link = document.createElement('a'); link.className = 'btn btn-sm btn-outline-primary';
        link.href = it.url || (it.url = URL.createObjectURL(it.out)); link.download = it.outName; link.textContent = 'Download';
        a.appendChild(link);
      } else {
        var x = document.createElement('button'); x.type = 'button'; x.className = 'btn btn-sm btn-outline-secondary'; x.textContent = 'Remove'; x.disabled = busy;
        x.addEventListener('click', function () { items.splice(i, 1); render(); });
        a.appendChild(x);
      }
      tb.appendChild(tr);
      if (it.out) { before += it.file.size; after += it.out.size; done++; }
    });
    $('wc-table').classList.toggle('d-none', !items.length);
    $('wc-summary').textContent = done ? (done + ' converted: ' + fmt(before) + ' -> ' + fmt(after) + ' (saved ' + Math.max(0, Math.round((1 - after / before) * 100)) + '%)') : '';
    $('wc-zip').disabled = busy || !done;
    $('wc-go').disabled = busy || !canWebp || !items.some(function (i) { return !i.out && i.status !== 'failed'; });
    $('wc-clear').disabled = busy || !items.length;
  }

  function loadBitmap(file) {
    if (window.createImageBitmap) return createImageBitmap(file, { imageOrientation: 'from-image' });
    return new Promise(function (ok, bad) {
      var u = URL.createObjectURL(file), im = new Image();
      im.onload = function () { URL.revokeObjectURL(u); ok(im); };
      im.onerror = function () { URL.revokeObjectURL(u); bad(new Error('unreadable')); };
      im.src = u;
    });
  }

  async function convertOne(it, maxSide, quality, white) {
    var bmp = await loadBitmap(it.file);
    var w = bmp.width || bmp.naturalWidth, h = bmp.height || bmp.naturalHeight;
    var k = Math.min(1, maxSide / Math.max(w, h));
    var cw = Math.max(1, Math.round(w * k)), ch = Math.max(1, Math.round(h * k));
    var isWebp = /\.webp$/i.test(it.file.name) || it.file.type === 'image/webp';
    if (isWebp && k === 1 && it.file.size <= 150000) {           // WebP صغير أصلًا: نسيبه زي ما هو
      if (bmp.close) bmp.close();
      return it.file;
    }
    var c = document.createElement('canvas'); c.width = cw; c.height = ch;
    var g = c.getContext('2d');
    if (white) { g.fillStyle = '#fff'; g.fillRect(0, 0, cw, ch); }
    g.imageSmoothingQuality = 'high';
    g.drawImage(bmp, 0, 0, cw, ch);
    if (bmp.close) bmp.close();
    var blob = await new Promise(function (r) { c.toBlob(r, 'image/webp', quality); });
    c.width = c.height = 1;                                       // حرّر الذاكرة
    if (!blob || blob.type !== 'image/webp') throw new Error('this browser cannot encode WebP');
    if (isWebp && blob.size >= it.file.size) return it.file;      // الناتج أكبر من الأصل: نحتفظ بالأصل
    return blob;
  }

  function uniqueName(base, used) {
    var n = base + '.webp', i = 2;
    while (used[n.toLowerCase()]) n = base + '__' + (i++) + '.webp';
    used[n.toLowerCase()] = 1;
    return n;
  }

  async function run() {
    busy = true; render();
    var maxSide = Math.max(200, Math.min(4000, parseInt($('wc-max').value, 10) || 1000));
    var quality = Math.max(0.3, Math.min(1, (parseInt($('wc-quality').value, 10) || 80) / 100));
    var white = $('wc-white').checked, used = {}, n = 0;
    items.forEach(function (i) { if (i.outName) used[i.outName.toLowerCase()] = 1; });
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (it.out || it.status === 'failed') continue;
      it.status = 'converting'; n++; $('wc-status').textContent = 'Converting ' + it.file.name + '...'; render(); await tick();
      try {
        it.out = await convertOne(it, maxSide, quality, white);
        it.outName = uniqueName(stem(it.file.name), used);
        it.status = 'done';
      } catch (e) { it.status = 'failed'; it.out = null; }
    }
    busy = false; $('wc-status').textContent = 'Finished.'; render();
  }

  /* ---------- ZIP بدون مكتبة (تخزين بدون ضغط: الصور مضغوطة أصلًا) ---------- */
  var CRC = (function () { var t = [], c, n, k; for (n = 0; n < 256; n++) { c = n; for (k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
  function crc32(u8) { var c = 0xFFFFFFFF; for (var i = 0; i < u8.length; i++) c = CRC[(c ^ u8[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; }
  function u16(v) { return [v & 255, (v >>> 8) & 255]; }
  function u32(v) { return [v & 255, (v >>> 8) & 255, (v >>> 16) & 255, (v >>> 24) & 255]; }

  async function buildZip(entries) {
    var enc = new TextEncoder(), parts = [], central = [], offset = 0, d = new Date();
    var time = (d.getHours() << 11) | (d.getMinutes() << 5) | (d.getSeconds() >> 1);
    var date = ((d.getFullYear() - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate();
    for (var i = 0; i < entries.length; i++) {
      var name = enc.encode(entries[i].name), buf = new Uint8Array(await entries[i].blob.arrayBuffer()), crc = crc32(buf);
      var head = new Uint8Array([].concat([0x50, 0x4B, 3, 4], u16(20), u16(0x0800), u16(0), u16(time), u16(date), u32(crc), u32(buf.length), u32(buf.length), u16(name.length), u16(0)));
      parts.push(head, name, buf);
      central.push(new Uint8Array([].concat([0x50, 0x4B, 1, 2], u16(20), u16(20), u16(0x0800), u16(0), u16(time), u16(date), u32(crc), u32(buf.length), u32(buf.length), u16(name.length), u16(0), u16(0), u16(0), u16(0), u32(0), u32(offset))), name);
      offset += head.length + name.length + buf.length;
      if (i % 20 === 19) await tick();
    }
    var cSize = central.reduce(function (s, p) { return s + p.length; }, 0);
    var end = new Uint8Array([].concat([0x50, 0x4B, 5, 6], u16(0), u16(0), u16(entries.length), u16(entries.length), u32(cSize), u32(offset), u16(0)));
    return new Blob(parts.concat(central, [end]), { type: 'application/zip' });
  }

  $('wc-files').addEventListener('change', function () { add(this.files); this.value = ''; });
  $('wc-folder').addEventListener('change', function () { add(this.files); this.value = ''; });
  var drop = $('wc-drop');
  ['dragenter', 'dragover'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('drag'); }); });
  ['dragleave', 'drop'].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('drag'); }); });
  drop.addEventListener('drop', function (e) { if (e.dataTransfer && e.dataTransfer.files) add(e.dataTransfer.files); });
  $('wc-quality').addEventListener('input', function () { $('wc-qv').textContent = this.value; });
  $('wc-go').addEventListener('click', run);
  $('wc-clear').addEventListener('click', function () { items.forEach(function (i) { if (i.url) URL.revokeObjectURL(i.url); }); items = []; $('wc-status').textContent = ''; render(); });
  $('wc-zip').addEventListener('click', async function () {
    var ready = items.filter(function (i) { return i.out; });
    if (!ready.length) return;
    $('wc-status').textContent = 'Building ZIP...'; $('wc-zip').disabled = true;
    var zip = await buildZip(ready.map(function (i) { return { name: i.outName, blob: i.out }; }));
    var u = URL.createObjectURL(zip), a = document.createElement('a');
    a.href = u; a.download = 'webp_images.zip'; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(u); }, 60000);
    $('wc-status').textContent = 'ZIP ready (' + fmt(zip.size) + ').'; render();
  });
  render();
})();
