"""أدوات صور أماكن الإلكترود في لوحة الأدمن (نفس أدوات صور التمارين):
رفع مباشر بقراءة الاسم من الصورة / رفع ZIP / حذف دفعة / تنظيف المكرر / تنزيل الكل / الحالات من غير صور /
الصور غير المربوطة / مراجعة كل الصور.

الصورة بتظهر في نتيجة البحث لما _norm_name(اسم الصورة) = أي اسم للحالة (الاسم الإنجليزي أو العربي أو بدائله)،
فكل رفع بيحوّل اسم الصورة لاسم الحالة الرسمي لو لقى مطابقة مؤكدة."""
import csv
import hashlib
import io
import json
import re
import tempfile
import time
import zipfile
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from io import BytesIO

from flask import flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func

import storage
from clinical_rules import _norm_name
from core import CLINICAL_MODELS, app, db
from image_match import clean_label_from_filename, same_exercise, strip_number_prefix
from images import (BULK_MAX_FILES, BULK_MAX_MEMBER, BULK_MAX_TOTAL, BULK_TIME_BUDGET, DEDUPE_TIME_BUDGET,
                    MULTI_MAX_FILES, _IMG_EXT, _ZipMember, _discard_uploaded, _suggest_names,
                    is_visual_duplicate, process_exercise_image, visual_hash)
from models import ElectrodeImage, ElectrodeImageHash, Protocol, admin_required


# ---------- كتالوج الحالات (الأسماء اللي ممكن الصورة تتربط بيها) ----------
def condition_catalog():
    """[{label, names: {norm: name}}]: كل حالة باسمها الرسمي وكل أسمائها (إنجليزي/عربي/بدائل)."""
    entries = {}

    def add(label, names):
        label = (label or '').strip()
        k = _norm_name(label)
        if not k:
            return
        e = entries.setdefault(k, dict(label=label, names={}))
        for n in [label] + list(names):
            n = (n or '').strip() if isinstance(n, str) else ''
            if n:
                e['names'][_norm_name(n)] = n

    try:
        for (name,) in db.session.query(Protocol.disease_name).yield_per(200):
            add(name, [])
    except Exception:
        app.logger.exception("electrode catalog: legacy protocols failed")
    try:
        CC = CLINICAL_MODELS["ClinicalCondition"]
        for canon, aliases in db.session.query(CC.canonical_name, CC.aliases).yield_per(200):
            canon = canon if isinstance(canon, dict) else {}
            names = [canon.get('en'), canon.get('ar')]
            for a in (aliases or []):
                if isinstance(a, dict):
                    names += [a.get('en'), a.get('ar')]
            add(canon.get('en') or canon.get('ar'), names)
    except Exception:
        db.session.rollback()
        app.logger.exception("electrode catalog: clinical conditions failed")
    return list(entries.values())


class _Index:
    """بحث سريع في الكتالوج: اسم -> الحالة."""
    def __init__(self, catalog):
        self.catalog = catalog
        self.exact = {}
        for e in catalog:
            for k in e['names']:
                self.exact.setdefault(k, e)

    def entry_for_key(self, key):
        return self.exact.get(key)

    def resolve(self, label):
        """الحالة اللي الاسم ده يخصها: مطابقة تامة أو تقريبية مؤكدة. None لو مفيش."""
        e = self.exact.get(_norm_name(label))
        if e:
            return e
        best, score = None, 0.0
        for e in self.catalog:
            if any(same_exercise(label, n) for n in e['names'].values()):
                sc = max(SequenceMatcher(None, _norm_name(label), k).ratio() for k in e['names'])
                if sc > score:
                    best, score = e, sc
        return best


def _canonical_label(idx, label):
    e = idx.resolve(label)
    return (e['label'] if e else label), bool(e)


# ---------- الرفع ----------
def _known_hashes(ctx, key):
    cache = ctx.setdefault('vh', {})
    if key not in cache:
        hashes = []
        for img in ElectrodeImage.query.filter(ElectrodeImage.condition_key == key).all():
            try:
                h = visual_hash(storage.load(img))
            except Exception:
                h = None
            if h is not None:
                hashes.append(h)
        cache[key] = hashes
    return cache[key]


def _ingest(fname, raw_in, ctx, label_override=None):
    label = strip_number_prefix(clean_label_from_filename(fname))
    source = 'file name'
    if label_override:
        lo = re.sub(r'\s+', ' ', str(label_override)).strip()[:250]
        if len(lo) >= 3:
            label, source = lo, 'image text'
    info = dict(file=fname, label=label, aliases=[], status='', note='', source=source)
    if not label:
        info.update(status='error', note='empty name'); return info
    try:
        sha = hashlib.sha1(raw_in).hexdigest()
        if sha in ctx['seen']:
            info.update(status='skipped', note='already uploaded'); return info
        final, linked = _canonical_label(ctx['idx'], label)
        if linked and final != label:
            info['aliases'] = [final]
        elif not linked:
            info['note'] = 'no matching condition - see "Unlinked images"'
        if ctx['preview']:
            info['status'] = 'preview'; return info
        raw, mime = process_exercise_image(_ZipMember(fname, raw_in))
    except ValueError as exc:
        info.update(status='error', note=str(exc)); return info
    key = _norm_name(final)
    vh = visual_hash(raw)
    if vh is not None and any(is_visual_duplicate(vh, h) for h in _known_hashes(ctx, key)):
        info.update(status='skipped', note='same picture already uploaded for this condition', aliases=[]); return info
    try:
        row = ElectrodeImage(condition_key=key, condition_label=final[:250], caption='', mime=mime, data=b"")
        storage.store_new(row, raw, mime, 'electrode', ctx['created'])
        db.session.add(row)
        db.session.flush()
        db.session.add(ElectrodeImageHash(sha1=sha, image_id=row.id))
        ctx['seen'].add(sha)
        if vh is not None:
            _known_hashes(ctx, key).append(vh)
        info['status'] = 'added'
    except Exception:
        db.session.rollback()
        _discard_uploaded(ctx['created']); ctx['created'].clear()
        app.logger.exception("Electrode image ingest failed: %s", fname)
        info.update(status='error', note='could not save')
    return info


def _new_ctx(preview=False):
    seen = {h for (h,) in db.session.query(ElectrodeImageHash.sha1)
            .join(ElectrodeImage, ElectrodeImage.id == ElectrodeImageHash.image_id).all()}
    return dict(idx=_Index(condition_catalog()), seen=seen, created=[], preview=preview)


def _back(report=None):
    if report is not None:
        return _render_page(report=report)
    return redirect(url_for('admin_electrode_images'))


@app.route('/admin/electrode-images/upload-multi', methods=['POST'], endpoint='admin_electrode_upload_multi')
@admin_required
def admin_electrode_upload_multi():
    files = [f for f in request.files.getlist('images') if f and f.filename]
    if not files:
        return jsonify(ok=False, error='No files'), 400
    try:
        labels = json.loads(request.form.get('labels') or '[]')
        labels = labels if isinstance(labels, list) else []
    except ValueError:
        labels = []
    if len(files) > MULTI_MAX_FILES:
        return jsonify(ok=False, error=f'Max {MULTI_MAX_FILES} files per request'), 400
    ctx = _new_ctx()
    started, report = time.monotonic(), []
    for i, f in enumerate(files):
        fname = f.filename.rsplit('/', 1)[-1]
        if time.monotonic() - started > BULK_TIME_BUDGET:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='retry', note='time limit - send again')); continue
        raw = f.stream.read(BULK_MAX_MEMBER + 1)
        if len(raw) > BULK_MAX_MEMBER:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='error', note='over 8 MB')); continue
        report.append(_ingest(fname, raw, ctx, labels[i] if i < len(labels) and isinstance(labels[i], str) else None))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback(); _discard_uploaded(ctx['created'])
        app.logger.exception("Electrode multi upload commit failed")
        return jsonify(ok=False, error='Unable to save the images.'), 500
    return jsonify(ok=True, report=report)


@app.route('/admin/electrode-images/bulk', methods=['POST'], endpoint='admin_electrode_bulk')
@admin_required
def admin_electrode_bulk():
    up = request.files.get('archive')
    preview = bool(request.form.get('preview'))
    if not up or not up.filename or not up.filename.lower().endswith('.zip'):
        flash('Choose a .zip file of electrode images.', 'danger'); return _back()
    try:
        zf = zipfile.ZipFile(up.stream)
    except zipfile.BadZipFile:
        flash('This is not a valid ZIP file.', 'danger'); return _back()
    members = [m for m in zf.infolist() if not m.is_dir() and m.filename.lower().endswith(_IMG_EXT)
               and '__macosx' not in m.filename.lower() and not m.filename.rsplit('/', 1)[-1].startswith('.')]
    if not members:
        flash('No images (jpg/png/webp) found inside the ZIP.', 'danger'); return _back()
    if len(members) > BULK_MAX_FILES or sum(m.file_size for m in members) > BULK_MAX_TOTAL:
        flash(f'ZIP too large: up to {BULK_MAX_FILES} images / {BULK_MAX_TOTAL // 1024 // 1024} MB uncompressed.', 'danger'); return _back()
    ctx = _new_ctx(preview)
    report, started, leftover = [], time.monotonic(), 0
    added = skipped = failed = 0
    for m in sorted(members, key=lambda x: x.filename.lower()):
        if not preview and time.monotonic() - started > BULK_TIME_BUDGET:
            leftover += 1; continue
        fname = m.filename.rsplit('/', 1)[-1]
        if m.file_size > BULK_MAX_MEMBER:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='error', note='over 8 MB')); failed += 1; continue
        info = _ingest(fname, zf.read(m), ctx)
        report.append(info)
        added += info['status'] == 'added'; skipped += info['status'] == 'skipped'; failed += info['status'] == 'error'
        if info['status'] == 'added' and added % 8 == 0:
            db.session.commit(); ctx['created'].clear()
    if not preview:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback(); _discard_uploaded(ctx['created'])
            app.logger.exception("Electrode bulk commit failed")
            flash('Unable to save the images.', 'danger'); return _back()
    if preview:
        flash(f'Preview only - nothing saved. {len(report)} files checked.', 'info')
    else:
        msg = f'Bulk upload done: {added} added, {skipped} skipped, {failed} failed.'
        if leftover:
            msg += f' Stopped early at the time limit: {leftover} file(s) left - upload the same ZIP again (finished images are skipped).'
        flash(msg, 'success' if not (failed or leftover) else 'warning')
    return _back(report)


# ---------- الصفحة الرئيسية ----------
def _light_rows():
    return (db.session.query(ElectrodeImage.id, ElectrodeImage.condition_key, ElectrodeImage.condition_label,
                             ElectrodeImage.caption, ElectrodeImage.created_at)
            .order_by(ElectrodeImage.condition_label, ElectrodeImage.id).all())


def _batches():
    rows = (db.session.query(func.date(ElectrodeImage.created_at), func.count(ElectrodeImage.id))
            .group_by(func.date(ElectrodeImage.created_at)).order_by(func.date(ElectrodeImage.created_at).desc()).all())
    return [(str(d), n) for d, n in rows if d]


def _render_page(report=None):
    q = (request.args.get('q') or request.form.get('q') or '').strip()
    rows = _light_rows()
    idx = _Index(condition_catalog())
    counts, unlinked = {}, {}
    for r in rows:
        e = idx.entry_for_key(r.condition_key)
        if e:
            counts[e['label']] = counts.get(e['label'], 0) + 1
        else:
            g = unlinked.setdefault(r.condition_key, dict(label=r.condition_label, n=0, img_id=r.id))
            g['n'] += 1
    labels = [e['label'] for e in idx.catalog]
    missing = sorted((l for l in labels if not counts.get(l)), key=str.lower)
    unl = sorted(unlinked.values(), key=lambda g: (-g['n'], g['label'].lower()))[:200]
    for g in unl:
        me = _norm_name(g['label'])
        scored = sorted(((SequenceMatcher(None, me, _norm_name(l)).ratio(), l) for l in labels), reverse=True)[:3]
        g['suggestions'] = [l for sc, l in scored if sc >= 0.5]
    qk = q.casefold()
    images = [r for r in rows if not qk or qk in (r.condition_label or '').casefold()][:300]
    return render_template('admin_electrode_images.html', images=images, total=len(rows), q=q, report=report,
                           missing=[m for m in missing if not qk or qk in m.casefold()][:300], missing_total=len(missing),
                           catalog_total=len(labels), unlinked=unl, batches=_batches(), condition_names=sorted(labels, key=str.lower))


@app.route('/admin/electrode-images', endpoint='admin_electrode_images')
@admin_required
def admin_electrode_images():
    return _render_page()


# ---------- ربط مجموعة صور بحالة / تغيير حالة صورة ----------
def _apply_label(idx, target):
    target = re.sub(r'\s+', ' ', target or '').strip()[:250]
    final, _linked = _canonical_label(idx, target)
    return final, _norm_name(final)


@app.route('/admin/electrode-images/relabel-group', methods=['POST'], endpoint='admin_electrode_relabel_group')
@admin_required
def admin_electrode_relabel_group():
    src = _norm_name(request.form.get('label') or '')
    target = (request.form.get('condition') or '').strip()
    if not src or len(target) < 3:
        return jsonify(ok=False, error='Choose the condition.'), 400
    final, key = _apply_label(_Index(condition_catalog()), target)
    n = ElectrodeImage.query.filter(ElectrodeImage.condition_key == src).update(
        {'condition_key': key, 'condition_label': final}, synchronize_session=False)
    db.session.commit()
    return jsonify(ok=True, linked=n, condition=final)


@app.route('/admin/electrode-images/<int:image_id>/relabel', methods=['POST'], endpoint='admin_electrode_relabel')
@admin_required
def admin_electrode_relabel(image_id):
    img = ElectrodeImage.query.get_or_404(image_id)
    target = (request.form.get('exercise') or request.form.get('condition') or '').strip()
    if len(target) < 3:
        return jsonify(ok=False, error='Choose the condition name.'), 400
    final, key = _apply_label(_Index(condition_catalog()), target)
    img.condition_label, img.condition_key = final, key
    db.session.commit()
    app.logger.warning("electrode image %s relabeled to %r by %s", image_id, final, current_user.email)
    return jsonify(ok=True, id=image_id, exercise=final)


# ---------- حذف دفعة ----------
@app.route('/admin/electrode-images/delete-day', methods=['POST'], endpoint='admin_electrode_delete_day')
@admin_required
def admin_electrode_delete_day():
    if (request.form.get('confirm') or '').strip() != 'DELETE':
        flash('Type DELETE to confirm - nothing was removed.', 'danger'); return _back()
    try:
        start = datetime.strptime((request.form.get('day') or '').strip(), '%Y-%m-%d')
    except ValueError:
        flash('Bad date.', 'danger'); return _back()
    imgs = ElectrodeImage.query.filter(ElectrodeImage.created_at >= start, ElectrodeImage.created_at < start + timedelta(days=1)).all()
    keys = [i.storage_key for i in imgs]
    for i in imgs:
        db.session.delete(i)
    db.session.commit()
    for k in keys:
        storage.delete_key(k, app.logger)
    app.logger.warning("electrode image batch %s deleted (%d) by %s", start.date(), len(imgs), current_user.email)
    flash(f'Deleted {len(imgs)} image(s) uploaded on {start.date()}.', 'warning')
    return _back()


# ---------- تنظيف: شيل رقم الترتيب + الصور المكررة ----------
def _bytes_light(image_id, storage_key):
    from types import SimpleNamespace
    if storage_key:
        return storage.load(SimpleNamespace(storage_key=storage_key, data=None))
    data = db.session.query(ElectrodeImage.data).filter(ElectrodeImage.id == image_id).scalar()
    return bytes(data) if data is not None else None


@app.route('/admin/electrode-images/dedupe', methods=['POST'], endpoint='admin_electrode_dedupe')
@admin_required
def admin_electrode_dedupe():
    try:
        return _dedupe_impl()
    except Exception as exc:
        db.session.rollback()
        app.logger.exception("electrode image cleanup failed")
        flash(f'Cleanup failed ({type(exc).__name__}: {str(exc)[:160]}). See the server log.', 'danger')
        return _back()


def _dedupe_impl():
    apply_ = (request.form.get('confirm') or '').strip() == 'DELETE'
    light = (db.session.query(ElectrodeImage.id, ElectrodeImage.condition_key, ElectrodeImage.condition_label, ElectrodeImage.storage_key)
             .order_by(ElectrodeImage.id).all())
    groups, relabel = {}, 0
    for r in light:
        new_label = strip_number_prefix(r.condition_label)
        key = _norm_name(new_label)
        groups.setdefault(key, []).append((r, new_label))
        relabel += new_label != r.condition_label
    idx = _Index(condition_catalog()) if (apply_ and relabel) else None
    started = time.monotonic()
    dropped = checked = unreadable = relabeled = 0
    stopped = False
    for key, items in sorted(groups.items()):
        if time.monotonic() - started > DEDUPE_TIME_BUDGET:
            stopped = True; break
        drop_ids, drop_keys, hashes, cut = [], [], [], False
        if len(items) > 1:
            for r, _l in items:
                if time.monotonic() - started > DEDUPE_TIME_BUDGET + 15:
                    cut = True; break
                try:
                    h = visual_hash(_bytes_light(r.id, r.storage_key))
                except Exception:
                    h = None
                if h is None:
                    unreadable += 1; continue
                if any(is_visual_duplicate(h, k) for k in hashes):
                    drop_ids.append(r.id); drop_keys.append(r.storage_key)
                else:
                    hashes.append(h)
        if cut:
            stopped = True; break
        checked += 1
        dropped += len(drop_ids)
        if not apply_:
            continue
        for r, lbl in items:
            if r.id in set(drop_ids) or lbl == r.condition_label:
                continue
            final, nk = _apply_label(idx, lbl)
            ElectrodeImage.query.filter(ElectrodeImage.id == r.id).update(
                {'condition_label': final, 'condition_key': nk}, synchronize_session=False)
            relabeled += 1
        if drop_ids:
            ElectrodeImage.query.filter(ElectrodeImage.id.in_(drop_ids)).delete(synchronize_session=False)
        db.session.commit()
        for k in drop_keys:
            storage.delete_key(k, app.logger)
    if not apply_:
        msg = (f'Preview only - {relabel} image(s) have a number prefix to clean and {dropped} duplicate(s) found in '
               f'{checked} of {len(groups)} conditions. Type DELETE and press the button to apply.')
        if stopped:
            msg += ' (Time limit reached: the preview covers only part of the list; applying works in rounds.)'
    else:
        app.logger.warning("electrode image cleanup: relabeled %d, removed %d duplicates, by %s", relabeled, dropped, current_user.email)
        msg = f'Done so far: {relabeled} name(s) cleaned, {dropped} duplicate image(s) removed.'
        if stopped:
            msg += f' Stopped at the time limit ({checked} of {len(groups)} conditions checked) - press again to continue.'
    if unreadable:
        msg += f' ({unreadable} unreadable image(s) skipped.)'
    flash(msg, 'warning' if apply_ else 'info')
    return _back()


# ---------- تنزيل كل الصور ----------
@app.route('/admin/electrode-images/download', endpoint='admin_electrode_download')
@admin_required
def admin_electrode_download():
    ext = {'image/webp': 'webp', 'image/png': 'png', 'image/jpeg': 'jpg'}
    rows = (db.session.query(ElectrodeImage.id, ElectrodeImage.condition_label, ElectrodeImage.caption, ElectrodeImage.mime,
                             ElectrodeImage.storage_key).order_by(ElectrodeImage.condition_label, ElectrodeImage.id).all())
    tmp = tempfile.TemporaryFile()
    used, per, index, problems = set(), {}, [], []
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_STORED) as z:
        for r in rows:
            try:
                blob = _bytes_light(r.id, r.storage_key)
            except Exception:
                blob = None
            if not blob:
                problems.append(f"#{r.id} {r.condition_label}: file missing"); continue
            base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '-', r.condition_label or f'image-{r.id}').strip(' .-')[:120] or f'image-{r.id}'
            n = per[base] = per.get(base, 0) + 1
            name = f"{base}.{ext.get(r.mime, 'bin')}" if n == 1 else f"{base}__{n}.{ext.get(r.mime, 'bin')}"
            while name.lower() in used:
                n = per[base] = per[base] + 1
                name = f"{base}__{n}.{ext.get(r.mime, 'bin')}"
            used.add(name.lower())
            z.writestr(name, blob)
            index.append([name, r.condition_label, r.caption or ''])
        sio = io.StringIO()
        w = csv.writer(sio); w.writerow(['file', 'condition', 'caption']); w.writerows(index)
        z.writestr('index.csv', '\ufeff' + sio.getvalue())
        if problems:
            z.writestr('problems.txt', "\n".join(problems))
    tmp.seek(0)
    return send_file(tmp, mimetype='application/zip', as_attachment=True,
                     download_name=f"electrode_images_{datetime.now():%Y-%m-%d_%H%M}.zip")


# ---------- مراجعة كل الصور (القراءة الآلية في المتصفح + مقارنة هنا) ----------
@app.route('/admin/electrode-images/verify', endpoint='admin_electrode_verify')
@admin_required
def admin_electrode_verify():
    rows = (db.session.query(ElectrodeImage.id, ElectrodeImage.condition_label, ElectrodeImage.created_at)
            .order_by(ElectrodeImage.condition_label, ElectrodeImage.id).all())
    items = [dict(id=r.id, label=r.condition_label, aliases='', url=url_for('electrode_image_file', image_id=r.id))
             for r in rows]
    names = sorted({e['label'] for e in condition_catalog()}, key=str.lower)
    return render_template('admin_verify_images.html', items=items, exercise_names=names,
                           vf=dict(title='Verify electrode images against conditions', noun='الحالة',
                                   back_url=url_for('admin_electrode_images'), back_label='Electrode Images',
                                   check_url=url_for('admin_electrode_verify_check'),
                                   relabel_url=url_for('admin_electrode_relabel', image_id=0),
                                   delete_url=url_for('admin_delete_electrode_image', image_id=0),
                                   storage_key='vf_ok_electrode_v1'))


@app.route('/admin/electrode-images/verify-check', methods=['POST'], endpoint='admin_electrode_verify_check')
@admin_required
def admin_electrode_verify_check():
    try:
        items = json.loads(request.form.get('items') or '[]')
    except ValueError:
        items = []
    if not isinstance(items, list) or len(items) > 25:
        return jsonify(ok=False, error='Bad request'), 400
    ids = [int(i['id']) for i in items if isinstance(i, dict) and str(i.get('id', '')).isdigit()]
    imgs = {r.id: r for r in db.session.query(ElectrodeImage.id, ElectrodeImage.condition_label, ElectrodeImage.condition_key)
            .filter(ElectrodeImage.id.in_(ids)).all()} if ids else {}
    idx = _Index(condition_catalog())
    labels = sorted({e['label'] for e in idx.catalog}, key=str.lower)
    out = []
    for it in items:
        if not isinstance(it, dict) or not str(it.get('id', '')).isdigit() or int(it['id']) not in imgs:
            continue
        r = imgs[int(it['id'])]
        text = re.sub(r'\s+', ' ', str(it.get('text') or '')).strip()[:250]
        entry = idx.entry_for_key(r.condition_key)
        own = list(entry['names'].values()) if entry else [r.condition_label]
        tk = _norm_name(text)
        prefix = len(text.split()) >= 2 and len(tk) >= 8 and any(_norm_name(n).startswith(tk) for n in own)
        if len(text) >= 3 and (prefix or any(same_exercise(text, n) for n in own)):
            out.append(dict(id=r.id, status='ok', text=text)); continue
        exact, near = _suggest_names(text, labels)
        out.append(dict(id=r.id, status='mismatch', text=text, exact=exact, near=near))
    return jsonify(ok=True, results=out)
