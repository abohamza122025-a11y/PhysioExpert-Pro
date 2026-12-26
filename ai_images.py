"""توليد صور (أماكن الإلكترود / التمارين) بـ OpenAI كمسودات: الأدمن بيراجع وبيوافق قبل ما تظهر للمستخدمين.

الإعدادات (في Render > Environment، مش في الشات):
  OPENAI_API_KEY          مفتاح الـ API (لازم)
  OPENAI_IMAGE_MODEL      اسم الموديل (الافتراضي gpt-image-1.5، غيّره لو الاسم اتغيّر في حسابك)
  AI_IMAGE_DAILY_LIMIT    أقصى عدد توليدات في اليوم (الافتراضي 20) علشان التكلفة
"""
import base64
import os
import re
from datetime import datetime
from io import BytesIO

import requests
from flask import flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func

import storage
from clinical_rules import _norm_name
from core import app, db
from electrode_admin import _Index, condition_catalog
from image_match import aliases_for
from images import _coverage_catalog, collect_exercise_names, ex_key
from models import AIImageDraft, ElectrodeImage, ExerciseImage, admin_required

OPENAI_URL = 'https://api.openai.com/v1/images'
SIZES = ('1024x1024', '1536x1024', '1024x1536')
QUALITIES = ('low', 'medium', 'high')
MAX_REFS = 4
MAX_REF_BYTES = 4 * 1024 * 1024
AI_CAPTION = 'رسم توضيحي مولَّد بالذكاء الاصطناعي'

SPEC_TEMPLATES = {
    'electrode': ('Clean medical illustration for physiotherapists showing electrode pad placement for "{t}". '
                  'Show the relevant body region in a clear anatomical view, electrode pads drawn as simple labeled rectangles '
                  '(channel 1 / channel 2, or +/-), flat vector style, white background, no patient face, no extra text.'),
    'exercise': ('Simple instructional illustration of the exercise "{t}". One image with the start and end positions, '
                 'neutral figure, clean line art, white background, arrows showing the movement direction, no text.'),
}


def _api_key():
    return (os.environ.get('OPENAI_API_KEY') or '').strip()


def _model():
    return (os.environ.get('OPENAI_IMAGE_MODEL') or 'gpt-image-1.5').strip()


def _daily_limit():
    try:
        return max(0, int(os.environ.get('AI_IMAGE_DAILY_LIMIT', '20')))
    except ValueError:
        return 20


def _used_today():
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.session.query(func.count(AIImageDraft.id)).filter(AIImageDraft.created_at >= start).scalar() or 0


def _openai_call(prompt, size, quality, refs):
    """بيرجّع bytes للصورة (PNG). refs = [(name, bytes, mime)]. بيرمي RuntimeError برسالة مفهومة."""
    headers = {'Authorization': f'Bearer {_api_key()}'}
    try:
        if refs:
            files = [('image[]', (n, b, m)) for n, b, m in refs]
            r = requests.post(f'{OPENAI_URL}/edits', headers=headers, timeout=100, files=files,
                              data={'model': _model(), 'prompt': prompt, 'size': size, 'quality': quality, 'n': '1'})
        else:
            r = requests.post(f'{OPENAI_URL}/generations', headers={**headers, 'Content-Type': 'application/json'}, timeout=100,
                              json={'model': _model(), 'prompt': prompt, 'size': size, 'quality': quality, 'n': 1})
    except requests.RequestException as exc:
        raise RuntimeError(f'Could not reach OpenAI ({type(exc).__name__}).')
    if r.status_code != 200:
        try:
            msg = (r.json().get('error') or {}).get('message') or ''
        except ValueError:
            msg = ''
        raise RuntimeError(f'OpenAI error {r.status_code}: {msg[:300] or "no details"}')
    try:
        return base64.b64decode(r.json()['data'][0]['b64_json'])
    except (ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError('OpenAI returned an unexpected response.')


def _to_webp(raw, max_side=1100):
    from PIL import Image
    im = Image.open(BytesIO(raw))
    im.load()
    im = im.convert('RGB')
    im.thumbnail((max_side, max_side))
    out = BytesIO()
    im.save(out, 'WEBP', quality=82, method=4)
    return out.getvalue()


def _read_refs():
    refs = []
    for f in request.files.getlist('refs')[:MAX_REFS]:
        if not f or not f.filename:
            continue
        raw = f.stream.read(MAX_REF_BYTES + 1)
        if len(raw) > MAX_REF_BYTES:
            raise ValueError(f'{f.filename}: reference image is over 4 MB.')
        if raw.startswith(b'\x89PNG\r\n\x1a\n'):
            mime = 'image/png'
        elif raw.startswith(b'\xff\xd8\xff'):
            mime = 'image/jpeg'
        elif raw.startswith(b'RIFF') and raw[8:12] == b'WEBP':
            mime = 'image/webp'
        else:
            raise ValueError(f'{f.filename}: reference must be PNG, JPEG or WEBP.')
        refs.append((re.sub(r'[^\w.\-]+', '_', f.filename)[:60] or 'ref.png', raw, mime))
    return refs


@app.route('/admin/ai-images/generate', methods=['POST'], endpoint='admin_ai_generate')
@admin_required
def admin_ai_generate():
    if not _api_key():
        return jsonify(ok=False, error='OPENAI_API_KEY is not set in the server environment.'), 400
    kind = request.form.get('kind') or ''
    target = re.sub(r'\s+', ' ', request.form.get('target') or '').strip()[:250]
    prompt = (request.form.get('prompt') or '').strip()[:3000]
    size = request.form.get('size') if request.form.get('size') in SIZES else '1024x1024'
    quality = request.form.get('quality') if request.form.get('quality') in QUALITIES else 'medium'
    if kind not in SPEC_TEMPLATES or len(target) < 3 or len(prompt) < 20:
        return jsonify(ok=False, error='Choose the target and write the specification (at least a sentence).'), 400
    if _used_today() >= _daily_limit():
        return jsonify(ok=False, error=f'Daily limit reached ({_daily_limit()} images). Raise AI_IMAGE_DAILY_LIMIT or try tomorrow.'), 429
    try:
        refs = _read_refs()
        raw = _openai_call(prompt, size, quality, refs)
        data = _to_webp(raw)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    except RuntimeError as exc:
        app.logger.warning("AI image generation failed: %s", exc)
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("AI image processing failed")
        return jsonify(ok=False, error='The generated image could not be processed.'), 500
    d = AIImageDraft(kind=kind, target_label=target, prompt=prompt, model=_model(), quality=quality, size=size,
                     refs=len(refs), mime='image/webp', data=data, created_by=current_user.email)
    db.session.add(d)
    db.session.commit()
    app.logger.info("AI image draft %s (%s: %s) by %s", d.id, kind, target, current_user.email)
    return jsonify(ok=True, id=d.id, url=url_for('admin_ai_draft_file', draft_id=d.id))


@app.route('/admin/ai-images/draft/<int:draft_id>.webp', endpoint='admin_ai_draft_file')
@admin_required
def admin_ai_draft_file(draft_id):
    d = AIImageDraft.query.get_or_404(draft_id)
    if not d.data:
        return ('', 404)
    resp = send_file(BytesIO(d.data), mimetype=d.mime or 'image/webp')
    resp.cache_control.private = True
    return resp


@app.route('/admin/ai-images/<int:draft_id>/approve', methods=['POST'], endpoint='admin_ai_approve')
@admin_required
def admin_ai_approve(draft_id):
    d = AIImageDraft.query.get_or_404(draft_id)
    if d.status != 'pending' or not d.data:
        return jsonify(ok=False, error='This draft is no longer pending.'), 400
    created = []
    try:
        if d.kind == 'electrode':
            final = _Index(condition_catalog()).resolve(d.target_label)
            label = final['label'] if final else d.target_label
            row = ElectrodeImage(condition_key=_norm_name(label), condition_label=label, caption=AI_CAPTION, mime='image/webp', data=b'')
        else:
            known = collect_exercise_names()
            label = d.target_label
            key = ex_key(label)
            al = [] if key in known else [a for a in aliases_for(label, sorted({v[0] for v in known.values()})) if ex_key(a) != key]
            base = db.session.query(func.count(ExerciseImage.id)).filter(ExerciseImage.exercise_key == key).scalar() or 0
            row = ExerciseImage(exercise_key=key, exercise_label=label, aliases=' | '.join(al)[:2000], caption=AI_CAPTION,
                                sort_order=base, mime='image/webp', data=b'', size_kb=max(1, len(d.data) // 1024))
        storage.store_new(row, d.data, 'image/webp', d.kind, created)
        db.session.add(row)
        d.status, d.data = 'approved', b''
        db.session.commit()
    except Exception:
        db.session.rollback()
        for k in created:
            storage.delete_key(k, app.logger)
        app.logger.exception("AI image approve failed")
        return jsonify(ok=False, error='Could not save the image.'), 500
    app.logger.warning("AI image draft %s approved as %s '%s' by %s", draft_id, d.kind, label, current_user.email)
    return jsonify(ok=True, label=label)


@app.route('/admin/ai-images/<int:draft_id>/reject', methods=['POST'], endpoint='admin_ai_reject')
@admin_required
def admin_ai_reject(draft_id):
    d = AIImageDraft.query.get_or_404(draft_id)
    if d.status == 'pending':
        d.status, d.data = 'rejected', b''
        db.session.commit()
    return jsonify(ok=True)


@app.route('/admin/ai-images', endpoint='admin_ai_images')
@admin_required
def admin_ai_images():
    q = (request.args.get('q') or '').strip().casefold()
    cat = condition_catalog()
    have = {r[0] for r in db.session.query(ElectrodeImage.condition_key).distinct().all()}
    idx = _Index(cat)
    covered = {e['label'] for k in have for e in [idx.entry_for_key(k)] if e}
    miss_el = sorted((e['label'] for e in cat if e['label'] not in covered), key=str.lower)
    miss_ex = [c['label'] for c in _coverage_catalog() if not c['n']]
    pending = (AIImageDraft.query.filter_by(status='pending').order_by(AIImageDraft.id.desc()).limit(60).all())
    pick = lambda xs: [x for x in xs if not q or q in x.casefold()][:200]    # noqa: E731
    return render_template('admin_ai_images.html', configured=bool(_api_key()), model=_model(),
                           used=_used_today(), limit=_daily_limit(), q=request.args.get('q') or '',
                           missing_electrode=pick(miss_el), missing_exercise=pick(miss_ex),
                           miss_el_total=len(miss_el), miss_ex_total=len(miss_ex), pending=pending,
                           templates=SPEC_TEMPLATES, sizes=SIZES, qualities=QUALITIES, caption=AI_CAPTION)
