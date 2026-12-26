"""صور الإلكترود وصور التمارين."""
import hashlib
import os
import re
import time
import math
import base64
import pandas as pd
from functools import wraps
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort, session, jsonify
from sqlalchemy import text, inspect, func
from html import escape as html_escape
from html.parser import HTMLParser
from markupsafe import escape
from io import BytesIO
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from google import genai
from google.genai import types
import json
import secrets
import hmac
import nh3
import billing
import password_reset
from diagnosis_names import display_title, english_for
import paymob
from billing import (PRICE_REGULAR_EGP, PRICE_STUDENT_EGP, EXTRA_PRINT_EGP,
                     INCLUDED_PRINTS, subscription_price, print_decision)
from flask_mail import Message as MailMessage

from clinical_rules import _norm_name
from core import CLINICAL_MODELS, app, db
from image_match import aliases_for, clean_label_from_filename, split_aliases, strip_number_prefix
import storage
from models import BulkImageHash, ElectrodeImage, ExerciseImage, Protocol, SiteSetting, admin_required
from excel_io import exercises_to_rows





# ==========================================
# صور الإلكترود (من لوحة الأدمن)
# ==========================================
def read_image_bytes(upload, max_bytes=2 * 1024 * 1024):
    if not upload or not upload.filename:
        raise ValueError("Choose an image file.")
    raw = upload.stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"{upload.filename}: image exceeds the 2 MB limit.")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        raise ValueError(f"{upload.filename}: only valid PNG, JPEG or WEBP files are accepted.")
    return raw, mime



def electrode_images_for(result):
    """يرجّع صور الإلكترود المرتبطة بالحالة (بأي اسم من أسمائها)."""
    if not result:
        return []
    get = (lambda k: result.get(k)) if isinstance(result, dict) else (lambda k: getattr(result, k, None))
    keys = {_norm_name(get('disease_name') or '')}
    for n in (get('match_names') or []):
        keys.add(_norm_name(n))
    keys.discard('')
    if not keys:
        return []
    try:
        rows = (ElectrodeImage.query.with_entities(ElectrodeImage.id, ElectrodeImage.caption, ElectrodeImage.condition_label)
                .filter(ElectrodeImage.condition_key.in_(list(keys))).order_by(ElectrodeImage.id.asc()).all())
    except Exception as exc:
        app.logger.exception("electrode image lookup failed: %s", exc)
        return []
    return [{'id': r.id, 'url': url_for('electrode_image_file', image_id=r.id),
             'caption': r.caption or r.condition_label} for r in rows]



def _discard_uploaded(keys):
    """العملية فشلت بعد رفع ملفات لـ S3: امسحها عشان ما تفضلش يتيمة."""
    for key in keys:
        storage.delete_key(key, app.logger)


def _image_bytes_or_404(img):
    try:
        return storage.load(img)
    except storage.StorageError:
        app.logger.exception('Image storage read failed for %s #%s', type(img).__name__, img.id)
        abort(404)


@app.route('/electrode-image/<int:image_id>', endpoint='electrode_image_file')
@login_required
def serve_electrode_image(image_id):
    img = ElectrodeImage.query.get_or_404(image_id)
    resp = send_file(BytesIO(_image_bytes_or_404(img)), mimetype=img.mime, max_age=86400)
    resp.cache_control.public = False
    resp.cache_control.private = True
    return resp



@app.route('/admin/electrode-images/add', methods=['POST'], endpoint='admin_add_electrode_image')
@admin_required
def admin_add_electrode_image():
    label = (request.form.get('condition') or '').strip()[:250]
    caption = (request.form.get('caption') or '').strip()[:250]
    files = [f for f in request.files.getlist('image') if f and f.filename][:6]
    if not label or not files:
        flash('Choose a condition and at least one image.', 'danger')
        return redirect(url_for('admin_dashboard') + '#electrode-images')
    added = 0
    created = []
    try:
        for f in files:
            raw, mime = read_image_bytes(f)
            row = ElectrodeImage(condition_key=_norm_name(label), condition_label=label,
                                 caption=caption, mime=mime, data=b"")
            storage.store_new(row, raw, mime, 'electrode', created)
            db.session.add(row)
            added += 1
        db.session.commit()
        flash(f'{added} electrode image(s) saved for "{label}".', 'success')
    except ValueError as exc:
        db.session.rollback()
        _discard_uploaded(created)
        flash(str(exc), 'danger')
    except Exception:
        db.session.rollback()
        _discard_uploaded(created)
        app.logger.exception("Unable to save electrode image")
        flash('Unable to save the image.', 'danger')
    return redirect(url_for('admin_dashboard') + '#electrode-images')



@app.route('/admin/toggle-reviewed/<int:protocol_id>', methods=['POST'], endpoint='admin_toggle_reviewed')
@admin_required
def admin_toggle_reviewed(protocol_id):
    p = Protocol.query.get_or_404(protocol_id)
    p.reviewed = not bool(p.reviewed)
    db.session.commit()
    state = 'REVIEWED (shown before the generic library)' if p.reviewed else 'not reviewed'
    flash(f'"{p.disease_name}" is now {state}.', 'success' if p.reviewed else 'info')
    return redirect(url_for('admin_dashboard') + '#protocols')



@app.route('/admin/electrode-images/<int:image_id>/delete', methods=['POST'], endpoint='admin_delete_electrode_image')
@admin_required
def admin_delete_electrode_image(image_id):
    img = ElectrodeImage.query.get_or_404(image_id)
    key = img.storage_key
    db.session.delete(img)
    db.session.commit()
    storage.delete_key(key, app.logger)
    if request.headers.get('X-Requested-With') == 'fetch':
        return jsonify(ok=True)
    flash('Electrode image deleted.', 'warning')
    if request.form.get('back') == 'page':
        return redirect(url_for('admin_electrode_images'))
    return redirect(url_for('admin_dashboard') + '#electrode-images')



# ==========================================
# صور التمارين (بطاقات الشرح) - من لوحة الأدمن
# ==========================================
def ex_key(s):
    """مفتاح التمرين: حروف صغيرة وبدون رموز (لازم يطابق دالة key() في index.html)."""
    return re.sub(r'[\W_]+', ' ', str(s or '').casefold()).strip()



IMG_MAX_SIDE = 1000         # أكبر بُعد بالبكسل (العمود على الموقع بيعرض لحد 560px، فده كفاية حتى للشاشات الكبيرة)
IMG_WEBP_QUALITY = 80       # جودة WebP: الفرق عن 88 مش باين والحجم أقل بشكل ملحوظ
IMG_KEEP_WEBP_BYTES = 450_000


def process_exercise_image(upload, max_raw=6 * 1024 * 1024):
    """يتحقق من الصورة ويضغطها (WEBP) علشان قاعدة البيانات متتقلش. بدون Pillow بتتخزن زي ما هي (لحد 3 ميجا)."""
    if not upload or not upload.filename:
        raise ValueError("Choose an image file.")
    raw = upload.stream.read(max_raw + 1)
    if len(raw) > max_raw:
        raise ValueError(f"{upload.filename}: image exceeds the 6 MB limit.")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        raise ValueError(f"{upload.filename}: only valid PNG, JPEG or WEBP files are accepted.")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError(f"{upload.filename}: over 3 MB. Add Pillow to requirements.txt so images are compressed automatically.")
        return raw, mime
    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        probe = Image.open(BytesIO(raw))
        if probe.format == 'WEBP' and max(probe.size) <= IMG_MAX_SIDE and len(raw) <= IMG_KEEP_WEBP_BYTES:
            probe.load()                      # صورة WEBP جاهزة ومناسبة: نتحقق منها بس من غير إعادة ضغط (أسرع بكتير)
            return raw, 'image/webp'
        im = ImageOps.exif_transpose(Image.open(BytesIO(raw)))
        if im.mode in ('RGBA', 'LA', 'P'):
            im = im.convert('RGBA')
            bg = Image.new('RGB', im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert('RGB')
        im.thumbnail((IMG_MAX_SIDE, IMG_MAX_SIDE))
        out = BytesIO()
        im.save(out, 'WEBP', quality=IMG_WEBP_QUALITY, method=4)
        return out.getvalue(), 'image/webp'
    except Exception:
        raise ValueError(f"{upload.filename}: unreadable or unsafe image.")



def collect_exercise_names():
    """كل التمارين الموجودة في المكتبات (القديمة والسريرية): {key: [label, عدد البروتوكولات]}"""
    names = {}

    def add(label):
        label = (label or '').strip()
        k = ex_key(label)
        if not k or label.lower() == 'exercise program':
            return
        if k in names:
            names[k][1] += 1
        else:
            names[k] = [label, 1]

    try:
        for (html_,) in db.session.query(Protocol.exercises_list).yield_per(20):
            for row in exercises_to_rows(html_ or ''):
                add(row[2])
    except Exception as exc:
        app.logger.exception("collect legacy exercises failed: %s", exc)
    try:
        CE = CLINICAL_MODELS["ClinicalExercise"]
        try:    # الاسم بس من غير تحميل باقي المحتوى (أخف بكتير في الذاكرة)
            for (nm,) in db.session.query(CE.content_en['name'].as_string()).yield_per(200):
                add(nm)
        except Exception:
            db.session.rollback()
            for (c,) in db.session.query(CE.content_en).yield_per(50):
                if isinstance(c, dict):
                    add(c.get('name'))
    except Exception as exc:
        app.logger.exception("collect clinical exercises failed: %s", exc)
    return names



def _image_keys(label, aliases):
    keys = {ex_key(label)}
    keys |= {ex_key(a) for a in split_aliases(aliases)}
    keys.discard('')
    return keys



def exercise_images_for(result):
    """{مفتاح التمرين: [ {url, alt} ]} للتمارين الموجودة في البروتوكول المعروض."""
    if not result:
        return {}
    html_ = result.get('exercises_list') if isinstance(result, dict) else getattr(result, 'exercises_list', '')
    wanted = {ex_key(r[2]) for r in exercises_to_rows(html_ or '') if r[2]}
    wanted.discard('')
    if not wanted:
        return {}
    try:
        recs = (ExerciseImage.query.with_entities(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases,
                ExerciseImage.caption, ExerciseImage.updated_at)
                .order_by(ExerciseImage.sort_order, ExerciseImage.id).all())
    except Exception as exc:
        app.logger.exception("exercise image lookup failed: %s", exc)
        return {}
    out = {}
    for r in recs:
        ts = int(r.updated_at.timestamp()) if r.updated_at else 0
        for k in _image_keys(r.exercise_label, r.aliases) & wanted:
            out.setdefault(k, []).append({'url': url_for('exercise_image_file', image_id=r.id, v=ts),
                                          'alt': r.caption or r.exercise_label})
    return out



@app.route('/exercise-image/<int:image_id>', endpoint='exercise_image_file')
@login_required
def serve_exercise_image(image_id):
    img = ExerciseImage.query.get_or_404(image_id)
    resp = send_file(BytesIO(_image_bytes_or_404(img)), mimetype=img.mime, max_age=31536000)  # الرابط فيه ?v= بيتغير مع كل تعديل
    resp.cache_control.public = False
    resp.cache_control.private = True
    return resp



def _exercise_images_redirect():
    q = (request.form.get('q') or '').strip()
    return redirect(url_for('admin_exercise_images', q=q) if q else url_for('admin_exercise_images'))



def _upload_batches():
    """الصور متجمعة باليوم (UTC) اللي اترفعت فيه، عشان تقدر تحذف دفعة كاملة."""
    rows = (db.session.query(func.date(ExerciseImage.created_at), func.count(ExerciseImage.id))
            .group_by(func.date(ExerciseImage.created_at)).order_by(func.date(ExerciseImage.created_at).desc()).all())
    return [(str(d), n) for d, n in rows if d]


def _coverage_catalog(rows=None):
    """كل التمارين اللي في البروتوكولات + عدد صورها: [ {label, uses, n, img_id} ] (الناقصة الأول)."""
    if rows is None:
        rows = (ExerciseImage.query.with_entities(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases)
                .order_by(ExerciseImage.sort_order, ExerciseImage.id).all())
    counts, first = {}, {}
    for r in rows:
        for k in _image_keys(r.exercise_label, r.aliases):
            counts[k] = counts.get(k, 0) + 1
            first.setdefault(k, r.id)
    cat = [dict(label=lbl, uses=cnt, n=counts.get(k, 0), img_id=first.get(k))
           for k, (lbl, cnt) in collect_exercise_names().items()]
    cat.sort(key=lambda c: (c['n'] > 0, -c['uses'], c['label'].lower()))
    return cat


def _unmatched_images(rows, catalog):
    """صور مش مربوطة بأي تمرين في البروتوكولات (الاسم/الأسماء البديلة مش مطابقة)، مجمّعة بالاسم، مع أقرب تمارين مقترحة."""
    from difflib import SequenceMatcher
    from image_match import _core
    known = collect_exercise_names()
    groups = {}
    for r in rows:
        keys = _image_keys(r.exercise_label, r.aliases)
        if keys & set(known):
            continue
        g = groups.setdefault(ex_key(r.exercise_label), dict(label=r.exercise_label, n=0, img_id=r.id))
        g['n'] += 1
    missing = [c['label'] for c in catalog if not c['n']] or [c['label'] for c in catalog]
    cores = {m: ' '.join(sorted(_core(m))) for m in missing}
    out = []
    for g in groups.values():
        me = ' '.join(sorted(_core(g['label'])))
        scored = sorted(((SequenceMatcher(None, me, cm).ratio(), m) for m, cm in cores.items() if cm and me), reverse=True)[:3]
        g['suggestions'] = [m for sc, m in scored if sc >= 0.5]
        out.append(g)
    out.sort(key=lambda g: (-g['n'], g['label'].lower()))
    return out


@app.route('/admin/exercise-images/link', methods=['POST'], endpoint='admin_link_exercise_images')
@admin_required
def admin_link_exercise_images():
    """ربط صور اسمها مش مطابق بتمرين في البروتوكول: بنضيف اسم التمرين كاسم بديل لكل صور المجموعة.
    من الصفحة بيشتغل بـ fetch (من غير إعادة تحميل) وبيرجّع JSON."""
    from flask import jsonify
    wants_json = request.headers.get('X-Requested-With') == 'fetch'
    src = ex_key((request.form.get('label') or '').strip())
    target = (request.form.get('exercise') or '').strip()[:250]
    if not src or not target:
        if wants_json:
            return jsonify(ok=False, error='Choose the exercise to link to.'), 400
        flash('Choose the exercise to link to.', 'danger')
        return redirect(url_for('admin_unmatched_images'))
    rows = ExerciseImage.query.filter_by(exercise_key=src).all()
    for r in rows:
        existing = split_aliases(r.aliases or '')
        if ex_key(target) not in {ex_key(a) for a in existing}:
            r.aliases = ' | '.join(existing + [target])[:2000]
    db.session.commit()
    if wants_json:
        return jsonify(ok=True, linked=len(rows), exercise=target)
    flash(f'{len(rows)} image(s) linked to "{target}".', 'success')
    return redirect(url_for('admin_unmatched_images'))


def _suggest_names(text, names):
    """(exact, near) من أسماء التمارين لنص مقروء من صورة. exact = مطابقة مؤكدة، near = الأقرب."""
    from difflib import SequenceMatcher
    from image_match import _core, same_exercise
    me = ' '.join(sorted(_core(text)))
    exact = [n for n in names if same_exercise(text, n)]
    scored = sorted(((SequenceMatcher(None, me, ' '.join(sorted(_core(n)))).ratio(), n) for n in names if me and _core(n)), reverse=True)
    near = [n for sc, n in scored if sc >= 0.5 and n not in exact][:5]
    return exact[:5], near


@app.route('/admin/exercise-images/suggest', endpoint='admin_suggest_exercise')
@admin_required
def admin_suggest_exercise():
    """أقرب تمارين البروتوكولات لنص (مثلاً الاسم المقروء من الصورة): JSON فيه exact (مطابقة مؤكدة) و matches."""
    from flask import jsonify
    text = re.sub(r'\s+', ' ', (request.args.get('text') or '')).strip()[:250]
    if len(text) < 3:
        return jsonify(ok=True, text=text, exact=[], matches=[])
    names = sorted({v[0] for v in collect_exercise_names().values()}, key=str.lower)
    exact, near = _suggest_names(text, names)
    return jsonify(ok=True, text=text, exact=exact, matches=near)


# ---------- مراجعة كل الصور: هل الاسم المكتوب في الصورة = التمرين المربوطة بيه؟ ----------
@app.route('/admin/exercise-images/verify', endpoint='admin_verify_images')
@admin_required
def admin_verify_images():
    rows = (ExerciseImage.query.with_entities(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases,
            ExerciseImage.updated_at).order_by(ExerciseImage.exercise_label, ExerciseImage.id).all())
    items = [dict(id=r.id, label=r.exercise_label, aliases=r.aliases or '',
                  url=url_for('exercise_image_file', image_id=r.id, v=int(r.updated_at.timestamp()) if r.updated_at else 0))
             for r in rows]
    names = sorted({v[0] for v in collect_exercise_names().values()}, key=str.lower)
    return render_template('admin_verify_images.html', items=items, exercise_names=names)


@app.route('/admin/exercise-images/verify-check', methods=['POST'], endpoint='admin_verify_images_check')
@admin_required
def admin_verify_images_check():
    """بياخد [{id, text}] (الاسم اللي المتصفح قراه من كل صورة) وبيقارنه باسم الصورة وأسمائها البديلة.
    بيرجّع لكل صورة: ok، أو mismatch مع أسماء مقترحة. مبيغيّرش حاجة في القاعدة."""
    from flask import jsonify
    from image_match import same_exercise
    try:
        items = json.loads(request.form.get('items') or '[]')
    except ValueError:
        items = []
    if not isinstance(items, list) or len(items) > 25:
        return jsonify(ok=False, error='Bad request'), 400
    ids = [int(i['id']) for i in items if isinstance(i, dict) and str(i.get('id', '')).isdigit()]
    imgs = {r.id: r for r in db.session.query(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases)
            .filter(ExerciseImage.id.in_(ids)).all()} if ids else {}
    names = None
    out = []
    for it in items:
        if not isinstance(it, dict) or not str(it.get('id', '')).isdigit() or int(it['id']) not in imgs:
            continue
        r = imgs[int(it['id'])]
        text = re.sub(r'\s+', ' ', str(it.get('text') or '')).strip()[:250]
        own = [r.exercise_label] + split_aliases(r.aliases or '')
        tk = ex_key(text)
        # القراءة ساعات بتتقطع في آخر الاسم (الجزء العربي أو طول الشريط): بداية الاسم نفسه (كلمتين+) تعتبر مطابقة
        prefix = len(text.split()) >= 2 and len(tk) >= 8 and any(ex_key(n).startswith(tk) for n in own)
        if len(text) >= 3 and (prefix or any(same_exercise(text, n) for n in own)):
            out.append(dict(id=r.id, status='ok', text=text))
            continue
        if names is None:
            names = sorted({v[0] for v in collect_exercise_names().values()}, key=str.lower)
        exact, near = _suggest_names(text, names)
        out.append(dict(id=r.id, status='mismatch', text=text, exact=exact, near=near))
    return jsonify(ok=True, results=out)


@app.route('/admin/exercise-images/<int:image_id>/relabel', methods=['POST'], endpoint='admin_relabel_exercise_image')
@admin_required
def admin_relabel_exercise_image(image_id):
    """يغيّر التمرين المربوطة بيه الصورة (بعد ما الأدمن يختار الاسم الصح). JSON."""
    from flask import jsonify
    img = ExerciseImage.query.get_or_404(image_id)
    target = re.sub(r'\s+', ' ', (request.form.get('exercise') or '')).strip()[:250]
    if len(target) < 3:
        return jsonify(ok=False, error='Choose the exercise name.'), 400
    known = collect_exercise_names()
    key = ex_key(target)
    img.exercise_label = target
    img.exercise_key = key
    if key in known:
        img.aliases = ''
    else:
        img.aliases = ' | '.join(a for a in aliases_for(target, sorted({v[0] for v in known.values()})) if ex_key(a) != key)[:2000]
    img.updated_at = datetime.utcnow()
    db.session.commit()
    app.logger.warning("exercise image %s relabeled to %r by %s", image_id, target, current_user.email)
    return jsonify(ok=True, id=image_id, exercise=target)


@app.route('/admin/exercise-images/unmatched', endpoint='admin_unmatched_images')
@admin_required
def admin_unmatched_images():
    """صفحة منفصلة: الصور اللي اسمها مش مطابق لأي تمرين، مع ربط بضغطة من غير إعادة تحميل."""
    rows = (ExerciseImage.query.with_entities(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases)
            .order_by(ExerciseImage.exercise_label, ExerciseImage.id).all())
    catalog = _coverage_catalog(rows)
    groups = _unmatched_images(rows, catalog)
    q = (request.args.get('q') or '').strip()
    if q:
        qk = q.casefold()
        groups = [g for g in groups if qk in g['label'].casefold()]
    for g in groups[:300]:
        g['thumb'] = url_for('exercise_image_file', image_id=g['img_id'])
    return render_template('admin_unmatched_images.html', groups=groups[:300], total=len(groups), q=q,
                           images_total=sum(g['n'] for g in groups),
                           exercise_names=sorted({c['label'] for c in catalog}, key=str.lower))


def _render_admin_images(q='', prefill='', report=None, show='all'):
    qk = q.casefold()
    rows = (ExerciseImage.query.with_entities(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases,
            ExerciseImage.caption, ExerciseImage.sort_order, ExerciseImage.size_kb, ExerciseImage.updated_at)
            .order_by(ExerciseImage.exercise_label, ExerciseImage.sort_order, ExerciseImage.id).all())
    images = []
    for r in rows:
        item = dict(id=r.id, label=r.exercise_label, aliases=r.aliases or '', caption=r.caption or '',
                    order=r.sort_order or 0, size_kb=r.size_kb or 0, updated=r.updated_at,
                    url=url_for('exercise_image_file', image_id=r.id, v=int(r.updated_at.timestamp()) if r.updated_at else 0))
        if not qk or qk in f"{item['label']} {item['aliases']} {item['caption']}".casefold():
            images.append(item)
    catalog = _coverage_catalog(rows)
    unmatched = _unmatched_images(rows, catalog)
    total = len(catalog)
    with_n = sum(1 for c in catalog if c['n'])
    show = show if show in ('all', 'with', 'without') else 'all'
    view = [c for c in catalog
            if (not qk or qk in c['label'].casefold())
            and (show == 'all' or (show == 'with') == bool(c['n']))]
    for c in view:
        if c['img_id']:
            c['thumb'] = url_for('exercise_image_file', image_id=c['img_id'])
    return render_template('admin_exercise_images.html', images=images, catalog=view[:1000], catalog_shown=len(view),
                           unmatched_total=len(unmatched), unmatched_images=sum(g['n'] for g in unmatched),
                           show=show, with_total=with_n, without_total=total - with_n,
                           total=total, covered=with_n, prefill=prefill, q=q, report=report,
                           names_with=sorted((c['label'] for c in catalog if c['n']), key=str.lower),
                           names_without=sorted((c['label'] for c in catalog if not c['n']), key=str.lower),
                           exercise_names=sorted({c['label'] for c in catalog}, key=str.lower),
                           batches=_upload_batches())


@app.route('/admin/exercise-images/download', endpoint='admin_download_exercise_images')
@admin_required
def admin_download_exercise_images():
    """ZIP فيه كل صور التمارين بس (من غير قاعدة البيانات). الأسماء بنفس نظام الرفع (Name.webp, Name__2.webp)
    فنفس الملف ينفع يترفع تاني من صفحة الرفع. مع index.csv فيه الاسم والأسماء البديلة والتعليق."""
    import csv
    import io as _io
    import tempfile
    import zipfile
    from types import SimpleNamespace
    ext = {'image/webp': 'webp', 'image/png': 'png', 'image/jpeg': 'jpg'}
    rows = (db.session.query(ExerciseImage.id, ExerciseImage.exercise_label, ExerciseImage.aliases, ExerciseImage.caption,
                             ExerciseImage.sort_order, ExerciseImage.mime, ExerciseImage.storage_key)
            .order_by(ExerciseImage.exercise_label, ExerciseImage.sort_order, ExerciseImage.id).all())
    tmp = tempfile.TemporaryFile()
    used, per_label, index, problems = set(), {}, [], []
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_STORED) as z:          # الصور مضغوطة أصلًا: التخزين أسرع
        for r in rows:
            try:
                blob = _image_bytes_light(r.id, r.storage_key)
            except Exception:
                blob = None
            if not blob:
                problems.append(f"#{r.id} {r.exercise_label}: file missing")
                continue
            base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '-', r.exercise_label or f'image-{r.id}').strip(' .-')[:120] or f'image-{r.id}'
            n = per_label[base] = per_label.get(base, 0) + 1
            name = f"{base}.{ext.get(r.mime, 'bin')}" if n == 1 else f"{base}__{n}.{ext.get(r.mime, 'bin')}"
            while name.lower() in used:
                n = per_label[base] = per_label[base] + 1
                name = f"{base}__{n}.{ext.get(r.mime, 'bin')}"
            used.add(name.lower())
            z.writestr(name, blob)
            index.append([name, r.exercise_label, r.aliases or '', r.caption or '', r.sort_order or 0])
        sio = _io.StringIO()
        w = csv.writer(sio)
        w.writerow(['file', 'exercise', 'aliases', 'caption', 'order'])
        w.writerows(index)
        z.writestr('index.csv', '\ufeff' + sio.getvalue())
        if problems:
            z.writestr('problems.txt', "\n".join(problems))
    tmp.seek(0)
    app.logger.info("Exercise images ZIP downloaded: %d files, %d problems, by %s", len(index), len(problems), current_user.email)
    return send_file(tmp, mimetype='application/zip', as_attachment=True,
                     download_name=f"exercise_images_{datetime.now():%Y-%m-%d_%H%M}.zip")


RECOMPRESS_TIME_BUDGET = 50


def recompress_bytes(raw):
    """يرجّع بايتات WebP أصغر (1000px، جودة 80) أو None لو الصورة أصلًا صغيرة ومفيش مكسب يستاهل."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 40_000_000
    im0 = Image.open(BytesIO(raw))
    big = max(im0.size) > IMG_MAX_SIDE
    if not big and im0.format == 'WEBP' and len(raw) <= IMG_KEEP_WEBP_BYTES:
        return None
    im = ImageOps.exif_transpose(im0)
    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA')
        bg = Image.new('RGB', im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert('RGB')
    im.thumbnail((IMG_MAX_SIDE, IMG_MAX_SIDE))
    out = BytesIO()
    im.save(out, 'WEBP', quality=IMG_WEBP_QUALITY, method=4)
    new = out.getvalue()
    return new if len(new) <= len(raw) * 0.85 else None          # لازم يوفّر 15% على الأقل


@app.route('/admin/exercise-images/recompress', methods=['POST'], endpoint='admin_recompress_exercise_images')
@admin_required
def admin_recompress_exercise_images():
    """يصغّر الصور القديمة (أكبر من 1000px أو غير WebP أو تقيلة) لتوفير المساحة. صورة صورة، وبحد زمني: كرر الضغط للمتابعة."""
    apply_ = (request.form.get('confirm') or '').strip() == 'DELETE'
    started = time.monotonic()
    rows = (db.session.query(ExerciseImage.id, ExerciseImage.storage_key, ExerciseImage.size_kb)
            .order_by(ExerciseImage.size_kb.desc(), ExerciseImage.id).all())
    done = skipped = failed = 0
    saved = 0
    stopped = False
    for r in rows:
        if time.monotonic() - started > RECOMPRESS_TIME_BUDGET:
            stopped = True
            break
        try:
            raw = _image_bytes_light(r.id, r.storage_key)
            new = recompress_bytes(raw) if raw else None
        except Exception:
            app.logger.exception("recompress: image %s unreadable", r.id)
            failed += 1
            continue
        if not new:
            skipped += 1
            continue
        done += 1
        saved += len(raw) - len(new)
        if not apply_:
            continue
        created = []
        try:
            img = db.session.get(ExerciseImage, r.id)
            old_key = storage.store_new(img, new, 'image/webp', 'exercise', created)
            img.size_kb = max(1, len(new) // 1024)
            img.updated_at = datetime.utcnow()
            db.session.commit()
        except Exception:
            db.session.rollback()
            for k in created:
                storage.delete_key(k, app.logger)
            app.logger.exception("recompress: image %s failed", r.id)
            failed += 1
            done -= 1
            saved -= len(raw) - len(new)
            continue
        storage.delete_key(old_key, app.logger)
        db.session.expunge_all()
    mb = saved / 1048576
    if apply_:
        msg = f'Compressed {done} image(s), saved about {mb:.1f} MB.'
        if stopped:
            msg += ' Time limit reached - press again to continue.'
    else:
        msg = f'Preview only - {done} image(s) can be compressed (about {mb:.1f} MB saved), {skipped} already small.'
        if stopped:
            msg += ' (Time limit reached: the preview covers only part of the list.)'
        msg += ' Type DELETE and press the button to apply (the originals are replaced).'
    if failed:
        msg += f' ({failed} failed.)'
    flash(msg, 'warning' if apply_ else 'info')
    return _exercise_images_redirect()


@app.route('/admin/image-converter', endpoint='admin_image_converter')
@admin_required
def admin_image_converter():
    """أداة تحويل صور لـ WebP بتشتغل كلها في متصفح الأدمن (السيرفر بيعرض الصفحة بس)."""
    return render_template('admin_image_converter.html')


@app.route('/admin/exercise-images/coverage.csv', endpoint='admin_exercise_coverage_csv')
@admin_required
def admin_exercise_coverage_csv():
    """قائمة التمارين (كلها / اللي ليها صور / اللي ملهاش) كملف CSV يتفتح في Excel."""
    import csv
    from flask import Response
    show = request.args.get('show', 'all')
    out = BytesIO()
    out.write(b'\xef\xbb\xbf')
    import io as _io
    sio = _io.StringIO()
    w = csv.writer(sio)
    w.writerow(['exercise', 'used_in_protocols', 'images', 'status'])
    for c in _coverage_catalog():
        if show == 'without' and c['n']:
            continue
        if show == 'with' and not c['n']:
            continue
        w.writerow([c['label'], c['uses'], c['n'], 'has image' if c['n'] else 'missing'])
    out.write(sio.getvalue().encode('utf-8'))
    return Response(out.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename=exercise_images_{show}.csv'})


@app.route('/admin/exercise-images')
@admin_required
def admin_exercise_images():
    return _render_admin_images((request.args.get('q') or '').strip(), (request.args.get('exercise') or '').strip()[:250],
                                show=request.args.get('show', 'all'))


class _ZipMember:
    """ملف من جوه الـ ZIP بنفس شكل الـ upload اللي process_exercise_image بتتوقعه."""
    def __init__(self, filename, raw):
        self.filename = filename
        self.stream = BytesIO(raw)


# ---------- كشف التكرار بالشكل (مش بحجم الملف): نفس الصورة بعد ضغط مختلف تتعرف ----------
DUP_HASH_SIZE = 16          # شبكة 16x16 = 256 بت
DUP_MAX_BITS = 14           # فرق أقل من ~5% = نفس الصورة (إعادة ضغط/تغيير حجم)


def visual_hash(raw):
    """بصمة بصرية (dHash) للصورة. بترجع None لو Pillow مش موجود أو الصورة مش مقروءة."""
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(BytesIO(raw)))
        if im.mode in ('RGBA', 'LA', 'P'):
            im = im.convert('RGBA')
            bg = Image.new('RGB', im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        n = DUP_HASH_SIZE
        im = im.convert('L').resize((n + 1, n), Image.LANCZOS)
        px = list(im.getdata())
        bits = 0
        for y in range(n):
            row = px[y * (n + 1):(y + 1) * (n + 1)]
            for x in range(n):
                bits = (bits << 1) | (1 if row[x] > row[x + 1] + 3 else 0)   # +3: يتجاهل ضوضاء الضغط
        return bits
    except Exception:
        return None


def is_visual_duplicate(h1, h2):
    return h1 is not None and h2 is not None and bin(h1 ^ h2).count('1') <= DUP_MAX_BITS


def _known_hashes(ctx, key):
    """بصمات الصور الموجودة فعلًا لنفس التمرين (بتتحسب مرة واحدة لكل تمرين في الرفعة)."""
    cache = ctx.setdefault('vh', {})
    if key not in cache:
        hashes = []
        for img in ExerciseImage.query.filter(ExerciseImage.exercise_key == key).all():
            try:
                h = visual_hash(storage.load(img))
            except Exception:
                h = None
            if h is not None:
                hashes.append(h)
        cache[key] = hashes
    return cache[key]


def _ingest_one(fname, raw_in, ctx, label_override=None):
    """معالجة صورة واحدة (من ZIP أو رفع مباشر): تحقق + ترميز لو لازم + ربط بالتمارين + حفظ.
    بترجّع dict فيه status: added / skipped / preview / error."""
    label = clean_label_from_filename(fname)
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
        if sha in ctx['seen']:          # اترفعت قبل كده: نتخطاها من غير ترميز (سريع)
            info.update(status='skipped', note='already uploaded'); return info
        key = ex_key(label)
        if ctx['preview']:              # المعاينة بتطابق الأسماء بس، من غير ترميز
            info.update(aliases=[a for a in aliases_for(label, ctx['names']) if ex_key(a) != key], status='preview')
            return info
        raw, mime = process_exercise_image(_ZipMember(fname, raw_in))
    except ValueError as exc:
        info.update(status='error', note=str(exc)); return info
    size_kb = max(1, len(raw) // 1024)
    al = [a for a in aliases_for(label, ctx['names']) if ex_key(a) != key]
    info['aliases'] = al
    vh = visual_hash(raw)
    if vh is not None:
        # الحكم بالشكل: نفس الصورة بأي حجم/ضغط = مكررة، وصورتين مختلفتين بنفس الحجم = مش مكررة
        if any(is_visual_duplicate(vh, h) for h in _known_hashes(ctx, key)):
            info.update(status='skipped', note='same picture already uploaded for this exercise'); return info
    elif (key, size_kb) in ctx['existing']:      # بدون Pillow: الحل القديم (الحجم بالكيلوبايت)
        info.update(status='skipped', note='already uploaded'); return info
    try:
        base = db.session.query(func.count(ExerciseImage.id)).filter(ExerciseImage.exercise_key == key).scalar() or 0
        row = ExerciseImage(exercise_key=key, exercise_label=label, aliases=' | '.join(al)[:2000] if al else '',
                            caption='', sort_order=base, mime=mime, data=b"", size_kb=size_kb)
        storage.store_new(row, raw, mime, 'exercise', ctx['created'])
        db.session.add(row)
        db.session.flush()
        db.session.add(BulkImageHash(sha1=sha, image_id=row.id))
        ctx['seen'].add(sha)
        ctx['existing'].add((key, size_kb))
        if vh is not None:
            _known_hashes(ctx, key).append(vh)
        info.update(status='added')
    except Exception:
        db.session.rollback()
        _discard_uploaded(ctx['created']); ctx['created'].clear()
        app.logger.exception("Image ingest failed: %s", fname)
        info.update(status='error', note='could not save')
    return info


BULK_MAX_FILES = 500
BULK_MAX_MEMBER = 8 * 1024 * 1024
BULK_MAX_TOTAL = 200 * 1024 * 1024
BULK_TIME_BUDGET = 45       # ثواني: بعدها نوقف ونكمل في رفعة تانية (الصور اللي اترفعت بتتخطى)
_IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp')


@app.route('/admin/exercise-images/bulk', methods=['POST'], endpoint='admin_bulk_exercise_images')
@admin_required
def admin_bulk_exercise_images():
    """رفع ZIP صور تمارين: اسم كل ملف = اسم التمرين، والربط بالتمارين الموجودة تلقائي. preview = معاينة بدون حفظ."""
    import zipfile
    up = request.files.get('archive')
    preview = bool(request.form.get('preview'))
    if not up or not up.filename or not up.filename.lower().endswith('.zip'):
        flash('Choose a .zip file of exercise images.', 'danger')
        return redirect(url_for('admin_exercise_images'))
    try:
        zf = zipfile.ZipFile(up.stream)
    except zipfile.BadZipFile:
        flash('This is not a valid ZIP file.', 'danger')
        return redirect(url_for('admin_exercise_images'))
    members = [m for m in zf.infolist()
               if not m.is_dir() and m.filename.lower().endswith(_IMG_EXT)
               and '__macosx' not in m.filename.lower() and not m.filename.rsplit('/', 1)[-1].startswith('.')]
    if not members:
        flash('No images (jpg/png/webp) found inside the ZIP.', 'danger')
        return redirect(url_for('admin_exercise_images'))
    if len(members) > BULK_MAX_FILES or sum(m.file_size for m in members) > BULK_MAX_TOTAL:
        flash(f'ZIP too large: up to {BULK_MAX_FILES} images / {BULK_MAX_TOTAL // 1024 // 1024} MB uncompressed.', 'danger')
        return redirect(url_for('admin_exercise_images'))
    names = sorted({v[0] for v in collect_exercise_names().values()}, key=str.lower)
    existing = {(r.exercise_key, r.size_kb) for r in db.session.query(ExerciseImage.exercise_key, ExerciseImage.size_kb).all()}
    seen_hashes = {h for (h,) in db.session.query(BulkImageHash.sha1)
                   .join(ExerciseImage, ExerciseImage.id == BulkImageHash.image_id).all()}
    report, created = [], []
    added = skipped = failed = 0
    started = time.monotonic()
    leftover = 0
    ctx = dict(names=names, existing=existing, seen=seen_hashes, created=created, preview=preview)
    for m in sorted(members, key=lambda x: x.filename.lower()):
        if not preview and time.monotonic() - started > BULK_TIME_BUDGET:
            leftover += 1
            continue
        fname = m.filename.rsplit('/', 1)[-1]
        if m.file_size > BULK_MAX_MEMBER:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='error', note='over 8 MB'))
            failed += 1
            continue
        row_info = _ingest_one(fname, zf.read(m), ctx)
        report.append(row_info)
        st = row_info['status']
        added += st == 'added'; skipped += st == 'skipped'; failed += st == 'error'
        if st == 'added' and added % 8 == 0:
            db.session.commit(); created.clear()
    if not preview:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback(); _discard_uploaded(created)
            app.logger.exception("Bulk exercise image commit failed")
            flash('Unable to save the images.', 'danger')
            return redirect(url_for('admin_exercise_images'))
    if preview:
        flash(f'Preview only - nothing saved. {len(report)} files checked.', 'info')
    else:
        msg = f'Bulk upload done: {added} added, {skipped} skipped, {failed} failed.'
        if leftover:
            msg += f' Stopped early to stay within the time limit: {leftover} file(s) not processed yet - upload the same ZIP again to continue (finished images are skipped).'
        flash(msg, 'success' if not (failed or leftover) else 'warning')
    return _render_admin_images(report=report)



MULTI_MAX_FILES = 12
ADD_MAX_FILES = 50          # صور لتمرين واحد في الطلب؛ الطلب كله محدود بـ MAX_CONTENT_LENGTH (16MB)


@app.route('/admin/exercise-images/upload-multi', methods=['POST'], endpoint='admin_upload_multi_images')
@admin_required
def admin_upload_multi_images():
    """رفع صور مباشرة (من غير ZIP) على دفعات صغيرة؛ بيرجّع JSON. المتصفح بيحوّل الصور WebP قبل الرفع."""
    from flask import jsonify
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
    names = sorted({v[0] for v in collect_exercise_names().values()}, key=str.lower)
    existing = {(r.exercise_key, r.size_kb) for r in db.session.query(ExerciseImage.exercise_key, ExerciseImage.size_kb).all()}
    seen = {h for (h,) in db.session.query(BulkImageHash.sha1).join(ExerciseImage, ExerciseImage.id == BulkImageHash.image_id).all()}
    created = []
    ctx = dict(names=names, existing=existing, seen=seen, created=created, preview=False)
    started = time.monotonic()
    report = []
    for idx, f in enumerate(files):
        fname = f.filename.rsplit('/', 1)[-1]
        override = labels[idx] if idx < len(labels) and isinstance(labels[idx], str) else None
        if time.monotonic() - started > BULK_TIME_BUDGET:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='retry', note='time limit - send again'))
            continue
        raw = f.stream.read(BULK_MAX_MEMBER + 1)
        if len(raw) > BULK_MAX_MEMBER:
            report.append(dict(file=fname, label=clean_label_from_filename(fname), aliases=[], status='error', note='over 8 MB')); continue
        report.append(_ingest_one(fname, raw, ctx, override))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback(); _discard_uploaded(created)
        app.logger.exception("Multi image commit failed")
        return jsonify(ok=False, error='Unable to save the images.'), 500
    return jsonify(ok=True, report=report)


@app.route('/admin/exercise-images/add', methods=['POST'], endpoint='admin_add_exercise_image')
@admin_required
def admin_add_exercise_image():
    label = (request.form.get('exercise') or '').strip()[:250]
    aliases = (request.form.get('aliases') or '').strip()[:2000]
    caption = (request.form.get('caption') or '').strip()[:250]
    files = [f for f in request.files.getlist('image') if f and f.filename]
    if not label or not files:
        flash('Choose an exercise and at least one image.', 'danger')
        return _exercise_images_redirect()
    if len(files) > ADD_MAX_FILES:
        flash(f'Up to {ADD_MAX_FILES} images at a time (you chose {len(files)}). Nothing was saved - split them into smaller groups.', 'danger')
        return _exercise_images_redirect()
    created = []
    try:
        base = ExerciseImage.query.filter_by(exercise_key=ex_key(label)).count()
        for i, f in enumerate(files):
            raw, mime = process_exercise_image(f)
            row = ExerciseImage(exercise_key=ex_key(label), exercise_label=label, aliases=aliases, caption=caption,
                                sort_order=base + i, mime=mime, data=b"", size_kb=max(1, len(raw) // 1024))
            storage.store_new(row, raw, mime, 'exercise', created)
            db.session.add(row)
        db.session.commit()
        flash(f'{len(files)} image(s) saved for "{label}".', 'success')
    except ValueError as exc:
        db.session.rollback()
        _discard_uploaded(created)
        flash(str(exc), 'danger')
    except Exception:
        db.session.rollback()
        _discard_uploaded(created)
        app.logger.exception("Unable to save exercise image")
        flash('Unable to save the image.', 'danger')
    return _exercise_images_redirect()



@app.route('/admin/exercise-images/<int:image_id>/update', methods=['POST'], endpoint='admin_update_exercise_image')
@admin_required
def admin_update_exercise_image(image_id):
    img = ExerciseImage.query.get_or_404(image_id)
    label = (request.form.get('exercise_label') or '').strip()[:250] or img.exercise_label
    created = []
    old_key = None
    try:
        img.exercise_label = label
        img.exercise_key = ex_key(label)
        img.aliases = (request.form.get('aliases') or '').strip()[:2000]
        img.caption = (request.form.get('caption') or '').strip()[:250]
        try:
            img.sort_order = int(request.form.get('sort_order') or 0)
        except ValueError:
            img.sort_order = 0
        f = request.files.get('image')
        if f and f.filename:
            raw, mime = process_exercise_image(f)
            old_key = storage.store_new(img, raw, mime, 'exercise', created)
            img.size_kb = max(1, len(raw) // 1024)
        img.updated_at = datetime.utcnow()
        db.session.commit()
        storage.delete_key(old_key, app.logger)
        flash(f'"{label}" updated.', 'success')
    except ValueError as exc:
        db.session.rollback()
        _discard_uploaded(created)
        flash(str(exc), 'danger')
    except Exception:
        db.session.rollback()
        _discard_uploaded(created)
        app.logger.exception("Unable to update exercise image")
        flash('Unable to update the image.', 'danger')
    return _exercise_images_redirect()



@app.route('/admin/exercise-images/<int:image_id>/delete', methods=['POST'], endpoint='admin_delete_exercise_image')
@admin_required
def admin_delete_exercise_image(image_id):
    img = ExerciseImage.query.get_or_404(image_id)
    key = img.storage_key
    db.session.delete(img)
    db.session.commit()
    storage.delete_key(key, app.logger)
    if request.headers.get('X-Requested-With') == 'fetch':
        from flask import jsonify
        return jsonify(ok=True)
    flash('Exercise image deleted.', 'warning')
    return _exercise_images_redirect()



@app.route('/admin/exercise-images/delete-day', methods=['POST'], endpoint='admin_delete_image_batch')
@admin_required
def admin_delete_image_batch():
    """حذف كل الصور اللي اترفعت في يوم معيّن (UTC). بيحتاج كتابة DELETE."""
    day = (request.form.get('day') or '').strip()
    if (request.form.get('confirm') or '').strip() != 'DELETE':
        flash('Type DELETE to confirm - nothing was removed.', 'danger')
        return _exercise_images_redirect()
    try:
        start = datetime.strptime(day, '%Y-%m-%d')
    except ValueError:
        flash('Bad date.', 'danger')
        return _exercise_images_redirect()
    imgs = ExerciseImage.query.filter(ExerciseImage.created_at >= start,
                                      ExerciseImage.created_at < start + timedelta(days=1)).all()
    keys = [i.storage_key for i in imgs]
    for i in imgs:
        db.session.delete(i)
    db.session.commit()
    for k in keys:
        storage.delete_key(k, app.logger)
    app.logger.warning("exercise image batch %s deleted (%d) by %s", day, len(imgs), current_user.email)
    flash(f'Deleted {len(imgs)} image(s) uploaded on {day}.', 'warning')
    return _exercise_images_redirect()


DEDUPE_TIME_BUDGET = 30     # ثواني (gunicorn timeout = 120): بعدها نوقف ونكمّل في الضغطة اللي بعدها


def _image_bytes_light(image_id, storage_key):
    """بايتات صورة واحدة من غير ما نحمّل كل الصفوف في الذاكرة."""
    from types import SimpleNamespace
    if storage_key:
        return storage.load(SimpleNamespace(storage_key=storage_key, data=None))
    data = db.session.query(ExerciseImage.data).filter(ExerciseImage.id == image_id).scalar()
    return bytes(data) if data is not None else None


@app.route('/admin/exercise-images/dedupe', methods=['POST'], endpoint='admin_dedupe_exercise_images')
@admin_required
def admin_dedupe_exercise_images():
    try:
        return _dedupe_impl()
    except Exception as exc:                      # بدل صفحة 500: رسالة مفهومة + تفاصيل في الـLogs
        db.session.rollback()
        app.logger.exception("exercise image cleanup failed")
        flash(f'Cleanup failed ({type(exc).__name__}: {str(exc)[:160]}). Nothing was lost - see the server log for details.', 'danger')
        return _exercise_images_redirect()


def _dedupe_impl():
    """تنظيف الصور اللي اترفعت قبل كده: (1) يشيل رقم الترتيب من أول الاسم ("004 Gluteal Bridges")
    ويربطها بالتمرين الصح، (2) يمسح الصور المكررة (نفس الشكل) ويسيب الأقدم.
    بدون كلمة DELETE = معاينة بس. شغّال على دفعات صغيرة في الذاكرة، ولو الوقت خلص كرر الضغط."""
    apply_ = (request.form.get('confirm') or '').strip() == 'DELETE'
    light = (db.session.query(ExerciseImage.id, ExerciseImage.exercise_key, ExerciseImage.exercise_label,
                              ExerciseImage.storage_key, ExerciseImage.sort_order)
             .order_by(ExerciseImage.sort_order, ExerciseImage.id).all())
    names, name_keys = [], set()
    groups, relabel = {}, 0
    for r in light:
        new_label = strip_number_prefix(r.exercise_label)
        key = ex_key(new_label)
        groups.setdefault(key, []).append((r, new_label))
        if new_label != r.exercise_label:
            relabel += 1
    started = time.monotonic()
    if apply_ and relabel:      # أسماء التمارين مطلوبة بس لما فيه أسماء هتتصلّح (بتقيل على السيرفر)
        _nm = collect_exercise_names()
        names = sorted({v[0] for v in _nm.values()}, key=str.lower)
        name_keys = set(_nm)
        del _nm
    drop_total = checked_keys = unreadable = 0
    stopped = False
    relabeled_now = 0
    for key, items in sorted(groups.items()):
        if time.monotonic() - started > DEDUPE_TIME_BUDGET:
            stopped = True
            break
        checked_keys += 1
        drop_ids, drop_keys, hashes = [], [], []
        group_cut = False
        if len(items) > 1:                                  # تمرين بصورة واحدة مفيهوش تكرار: مفيش داعي نفك الصورة
            for r, _lbl in items:
                if time.monotonic() - started > DEDUPE_TIME_BUDGET + 15:
                    group_cut = True                        # مجموعة كبيرة والوقت خلص: نسيبها للضغطة الجاية
                    break
                try:
                    h = visual_hash(_image_bytes_light(r.id, r.storage_key))
                except Exception:
                    h = None
                if h is None:
                    unreadable += 1
                    continue
                if any(is_visual_duplicate(h, k) for k in hashes):
                    drop_ids.append(r.id); drop_keys.append(r.storage_key)
                else:
                    hashes.append(h)
        if group_cut:
            stopped = True; checked_keys -= 1
            break
        drop_total += len(drop_ids)
        if not apply_:
            continue
        keep = [(r, lbl) for r, lbl in items if r.id not in set(drop_ids)]
        for n, (r, lbl) in enumerate(keep):
            vals = {'sort_order': n}
            if lbl != r.exercise_label:
                vals.update(exercise_label=lbl, exercise_key=key,
                            aliases='' if key in name_keys else
                            ' | '.join(a for a in aliases_for(lbl, names) if ex_key(a) != key)[:2000])
                relabeled_now += 1
            if vals['sort_order'] != (r.sort_order or 0) or len(vals) > 1:
                ExerciseImage.query.filter(ExerciseImage.id == r.id).update(vals, synchronize_session=False)
        if drop_ids:
            ExerciseImage.query.filter(ExerciseImage.id.in_(drop_ids)).delete(synchronize_session=False)
        db.session.commit()
        for k in drop_keys:
            storage.delete_key(k, app.logger)
    app.logger.info("exercise image cleanup (%s): %d images, %d exercises, checked %d, %.1fs",
                    'apply' if apply_ else 'preview', len(light), len(groups), checked_keys, time.monotonic() - started)
    if not apply_:
        msg = (f'Preview only - {relabel} image(s) have a number prefix to clean and {drop_total} duplicate(s) found '
               f'in {checked_keys} of {len(groups)} exercises. Type DELETE and press the button to apply.')
        if stopped:
            msg += ' (Time limit reached: the preview covers only part of the list; applying works in rounds.)'
    else:
        app.logger.warning("exercise image cleanup: relabeled %d, removed %d duplicates, by %s", relabeled_now, drop_total, current_user.email)
        msg = f'Done so far: {relabeled_now} name(s) cleaned, {drop_total} duplicate image(s) removed.'
        if stopped:
            msg += f' Stopped at the time limit ({checked_keys} of {len(groups)} exercises checked) - press again to continue.'
    if unreadable:
        msg += f' ({unreadable} unreadable image(s) skipped.)'
    flash(msg, 'warning' if apply_ else 'info')
    return _exercise_images_redirect()


# ---------- مقاس وحيّز صور التمارين (من لوحة الأدمن) ----------
EX_IMG_DEFAULTS = {'ex_img_col': 170, 'ex_img_scale': 100}
EX_IMG_LIMITS = {'ex_img_col': (120, 560), 'ex_img_scale': (40, 100)}


def _clamp_setting(key, raw):
    lo, hi = EX_IMG_LIMITS[key]
    try:
        return max(lo, min(hi, int(float(raw))))
    except (TypeError, ValueError):
        return EX_IMG_DEFAULTS[key]


def exercise_image_layout():
    """القيم الحالية (مع الحدود) أو الافتراضي لو الجدول لسه مش موجود."""
    vals = dict(EX_IMG_DEFAULTS)
    try:
        for row in db.session.query(SiteSetting).filter(SiteSetting.key.in_(list(EX_IMG_DEFAULTS))).all():
            vals[row.key] = _clamp_setting(row.key, row.value)
    except Exception:
        db.session.rollback()
    return vals


@app.context_processor
def inject_exercise_image_layout():
    return {'ex_img': exercise_image_layout()}


@app.route('/admin/exercise-images/layout', methods=['POST'], endpoint='admin_exercise_image_layout')
@admin_required
def admin_exercise_image_layout():
    if request.form.get('reset'):
        vals = dict(EX_IMG_DEFAULTS)
    else:
        vals = {k: _clamp_setting(k, request.form.get(k)) for k in EX_IMG_DEFAULTS}
    for k, v in vals.items():
        row = db.session.get(SiteSetting, k)
        if row:
            row.value = str(v)
        else:
            db.session.add(SiteSetting(key=k, value=str(v)))
    db.session.commit()
    flash('Exercise image layout saved.', 'success')
    return redirect(url_for('admin_exercise_images'))
