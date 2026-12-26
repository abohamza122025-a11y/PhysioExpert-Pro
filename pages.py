"""الصفحة الرئيسية."""
import os
import re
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

from core import app, db, limiter, sanitize_rich_html, CLINICAL_MODELS
from models import SearchLog, SearchMiss, Protocol, admin_required
from images import electrode_images_for, exercise_images_for
from search import find_clinical_protocol, search_protocol
from ai import ai_retrieve_or_generate
from account import favorite_names, is_favorite, recent_searches



@app.route('/terms', endpoint='terms')
def terms():
    """صفحة الشروط والأحكام: عامة بدون تسجيل دخول، وصفحة GET بس فمفيش CSRF."""
    return render_template('terms.html')


@app.route('/privacy', endpoint='privacy')
def privacy():
    """صفحة سياسة الخصوصية: عامة بدون تسجيل دخول، وصفحة GET بس فمفيش CSRF."""
    return render_template('privacy.html')


@app.route('/', methods=['GET', 'POST'])
def home():
    # الزائر غير المسجل يشوف صفحة الهبوط
    if not current_user.is_authenticated:
        return render_template('landing.html')

    if not current_user.has_access:
        return redirect(url_for('subscription_expired'))

    days_left = "Unlimited (Admin)" if current_user.is_admin else current_user.days_left
    result = None
    ai_notice = None
    raw_query = request.args.get('disease') or request.form.get('disease')

    if raw_query:
        clean_query = " ".join(raw_query.strip().split())

        # 0) البروتوكولات اللي اتراجعت بإيدك بتتقدّم على المحتوى العام (لو الاسم/الكلمة المفتاحية مطابقة).
        try:
            result = search_protocol(clean_query, reviewed_only=True, max_rank=2)
        except Exception as exc:
            app.logger.exception("Reviewed protocol search failed: %s", exc)
            result = None

        # 1) المكتبة السريرية الجديدة: canonical names + aliases EN/AR.
        if not result:
            try:
                result = find_clinical_protocol(clean_query)
            except Exception as exc:
                # Keep the legacy system available, but expose the failure in logs.
                app.logger.exception("Clinical library search failed: %s", exc)
                result = None

        # 2) Legacy protocol table remains as a fallback (الأقرب للاسم أولًا).
        if not result:
            result = search_protocol(clean_query)

        # 2.5) اسم عربي معروف في قاموس التشخيصات: نبحث بمقابله الإنجليزي
        if not result:
            _en = english_for(clean_query)
            if _en:
                try:
                    result = find_clinical_protocol(_en) or search_protocol(_en)
                except Exception as exc:
                    app.logger.exception("Dictionary search failed: %s", exc)
                    result = None

        # 3) Gemini: كاش، ثم ربط ذكي بالمكتبات (عربي/اختصارات/أخطاء إملائية)، ثم توليد بروتوكول جديد.
        if not result:
            result, ai_notice = ai_retrieve_or_generate(clean_query)

        if result and not isinstance(result, dict):
            try:
                db.session.expunge(result)   # منع حفظ النص المعقّم في الداتابيز بالغلط
            except Exception:
                pass
            result.exercises_list = sanitize_rich_html(result.exercises_list or "")
        elif isinstance(result, dict) and not result.get("is_clinical_library"):
            result["exercises_list"] = sanitize_rich_html(result.get("exercises_list", ""))

    if raw_query:
        try:
            _q = " ".join(raw_query.strip().split())[:200]
            _mn = ''
            if result:
                _mn = (result.get('disease_name') if isinstance(result, dict) else getattr(result, 'disease_name', '')) or ''
            db.session.add(SearchLog(user_id=current_user.id, query=_q, found=bool(result), matched=_mn[:200] or None))
            if not result:
                db.session.add(SearchMiss(query=_q.lower(), user_id=current_user.id))
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            app.logger.warning("search log failed: %s", exc)

    electrode_images = electrode_images_for(result) if result else []
    exercise_images = exercise_images_for(result) if result else {}
    _name = (result.get('disease_name') if isinstance(result, dict) else getattr(result, 'disease_name', '')) if result else ''
    is_fav, fav_chips, recent_chips = False, [], []
    try:
        if result and _name:
            is_fav = is_favorite(current_user.id, _name)
        elif not result:
            fav_chips = favorite_names(current_user.id, limit=8)
            recent_chips = [h['query'] for h in recent_searches(current_user.id, limit=8, found_only=True)]
    except Exception as exc:
        db.session.rollback()
        app.logger.warning("favorites/history lookup failed: %s", exc)
    return render_template('index.html', result=result, user=current_user, days_left=days_left,
                           is_fav=is_fav, fav_chips=fav_chips, recent_chips=recent_chips,
                           electrode_images=electrode_images, exercise_images=exercise_images, ai_notice=ai_notice,
                           display_title=display_title(_name) if _name else '')


_SUGGEST_CACHE = {"t": 0, "names": []}


def _all_suggest_names():
    """أسماء للاقتراحات: القاموس + المكتبة السريرية + الجدول القديم (بتتخزن 10 دقايق)."""
    import time
    if time.time() - _SUGGEST_CACHE["t"] < 600 and _SUGGEST_CACHE["names"]:
        return _SUGGEST_CACHE["names"]
    from diagnosis_names import AR_NAMES
    names = set(AR_NAMES.keys()) | set(AR_NAMES.values())
    try:
        for (n,) in db.session.query(Protocol.disease_name).all():
            if n:
                names.add(n.strip())
        for c in CLINICAL_MODELS["ClinicalCondition"].query.all():   # (النسخة المرفوعة كانت بتستخدم اسم غير معرّف فبيتبلع الخطأ)
            cn = c.canonical_name if isinstance(c.canonical_name, dict) else {}
            for k in ("en", "ar"):
                if cn.get(k):
                    names.add(str(cn[k]).strip())
    except Exception as exc:
        app.logger.warning("suggest names failed: %s", exc)
    _SUGGEST_CACHE.update(t=time.time(), names=sorted(names))
    return _SUGGEST_CACHE["names"]


@app.route('/suggest', endpoint='suggest')
@login_required
def suggest():
    q = " ".join((request.args.get('q') or '').strip().lower().split())
    if len(q) < 2:
        return jsonify([])
    out = []
    for n in _all_suggest_names():
        if q in n.lower():
            out.append({"value": n, "label": display_title(n)})
            if len(out) >= 8:
                break
    return jsonify(out)


@app.route('/admin/missed-searches', endpoint='admin_missed_searches')
@admin_required
def admin_missed_searches():
    rows = (db.session.query(SearchMiss.query, func.count(SearchMiss.id).label('n'), func.max(SearchMiss.created_at))
            .group_by(SearchMiss.query).order_by(func.count(SearchMiss.id).desc()).limit(200).all())
    return render_template('admin_missed.html', rows=rows)


@app.context_processor
def inject_site_base():
    """رابط الموقع الأساسي لوسوم المعاينة (SITE_URL لو متضبط، وإلا الرابط الحالي)."""
    import os
    return {'site_base': (os.environ.get('SITE_URL') or request.url_root).rstrip('/')}


@app.route('/health', methods=['GET', 'HEAD'], endpoint='health_check')
@limiter.limit('120/minute')
def health_check():
    """للمراقبة (UptimeRobot): 200 لو التطبيق والقاعدة شغالين، 503 لو القاعدة مش بترد.
    مفيش أي بيانات حساسة في الرد."""
    try:
        db.session.execute(db.text('SELECT 1'))
        ok = True
    except Exception:
        db.session.rollback()
        app.logger.exception("health check: database unreachable")
        ok = False
    resp = app.response_class(json.dumps({'status': 'ok' if ok else 'error', 'db': 'ok' if ok else 'down'}),
                              status=200 if ok else 503, mimetype='application/json')
    resp.headers['Cache-Control'] = 'no-store'
    return resp


_STARTED_AT = datetime.utcnow()


@app.route('/status', methods=['GET', 'HEAD'], endpoint='status_page')
@limiter.limit('60/minute')
def status_page():
    """صفحة حالة عامة بسيطة (من غير بيانات حساسة): الموقع + قاعدة البيانات."""
    import time
    t0 = time.monotonic()
    try:
        db.session.execute(db.text('SELECT 1'))
        db_ok = True
    except Exception:
        db.session.rollback()
        app.logger.exception("status page: database unreachable")
        db_ok = False
    ms = int((time.monotonic() - t0) * 1000)
    up = datetime.utcnow() - _STARTED_AT
    resp = app.response_class(render_template('status.html', db_ok=db_ok, db_ms=ms, now=datetime.utcnow(),
                                              up_days=up.days, up_hours=up.seconds // 3600),
                              status=200 if db_ok else 503)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/manifest.webmanifest', endpoint='web_manifest')
def web_manifest():
    return app.response_class(json.dumps({
        "name": "Physio Expert Pro", "short_name": "PhysioExpert", "start_url": "/",
        "display": "standalone", "background_color": "#ffffff", "theme_color": "#2559c7",
        "icons": [{"src": "/static/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}],
    }), mimetype='application/manifest+json')
