"""إعدادات التطبيق: Flask app، قاعدة البيانات، الجلسات، CSRF، الـ rate limit، الإيميل، الفلاتر."""
import os
import re
import math
import base64
import pandas as pd
from functools import wraps
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort, session, jsonify, g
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
from sqlalchemy.engine import make_url
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_mail import Mail
from clinical_models import register_clinical_models



# ==========================================
# إعدادات التطبيق
# ==========================================
app = Flask(__name__)

# Flask بيسيب مستوى اللوج WARNING، فسطور INFO (زي تتبّع استعادة كلمة السر) كانت بتختفي في Render
import logging as _logging
app.logger.setLevel(_logging.INFO)


# ==========================================
# سياسة الاشتراك (غيّر الأرقام من هنا فقط)
# ==========================================
TRIAL_DAYS = 7           # التجربة المجانية: 7 أيام فقط، مرة واحدة لكل حساب (بتتحسب من تاريخ إنشاء الحساب)

INSTAPAY_URL = os.environ.get('INSTAPAY_URL', 'https://ipn.eg/S/physioexpert8/instapay/7YV2qY')

INSTAPAY_HANDLE = os.environ.get('INSTAPAY_HANDLE', 'physioexpert8@instapay')

SUB_DAYS = 30            # مدة الاشتراك الشهري

PRINT_WAIT_HOURS = 24    # الطباعة تتفتح بعد أول 24 ساعة من الاشتراك المدفوع


# استخدام متغير البيئة للمفتاح السري، أو قيمة احتياطية عشوائية للأمان
# In hosted environments, never fall back to a public/default signing key.
SECRET_KEY = os.environ.get('SECRET_KEY')

if os.environ.get('RENDER') and (not SECRET_KEY or len(SECRET_KEY) < 32):
    raise RuntimeError("A strong SECRET_KEY (at least 32 characters) must be configured in Render.")

app.secret_key = SECRET_KEY or os.urandom(32)


# Secure session and request defaults. HTTPS-only cookies are enabled on Render.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=bool(os.environ.get('RENDER')),
    SESSION_COOKIE_SAMESITE='Lax',
    REMEMBER_COOKIE_DURATION=timedelta(days=30),
    REMEMBER_COOKIE_HTTPONLY=True,
    REMEMBER_COOKIE_SECURE=bool(os.environ.get('RENDER')),
    REMEMBER_COOKIE_SAMESITE='Lax',
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,
)


# ==========================================
# إعدادات الذكاء الاصطناعي (مؤمنة)
# ==========================================
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')


# التحقق من وجود المفتاح قبل تشغيل التطبيق
if not GEMINI_API_KEY:
    # هذا التنبيه سيظهر في السجلات (Logs) إذا نسينا وضع المفتاح في Render
    print("Warning: GEMINI_API_KEY not found in environment variables.")
else:
    pass


# Official, actively maintained Google Gen AI SDK client.
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-flash-latest')


# ==========================================
# إعدادات قاعدة البيانات
# ==========================================
db_url = os.environ.get('DATABASE_URL', 'sqlite:///physio.db')


db_url = os.environ.get('DATABASE_URL', 'sqlite:///physio.db')


if db_url.startswith(('postgres://', 'postgresql://', 'postgresql+psycopg://', 'postgresql+psycopg2://')):
    parsed_url = make_url(db_url)
    db_url = parsed_url.set(
        drivername='postgresql+psycopg2'
    ).render_as_string(hide_password=False)


app.config['SQLALCHEMY_DATABASE_URI'] = db_url

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {"pool_pre_ping": True}



# ده السطر القديم اللي موجود عندك، خليه زي ما هو
db = SQLAlchemy(app)

CLINICAL_MODELS = register_clinical_models(db)


login_manager = LoginManager()

login_manager.init_app(app)

login_manager.login_view = 'login'


# Behind Render's proxy the real client IP is in X-Forwarded-For. Without this,
# every visitor would share the proxy's IP and rate limiting would lock out everyone.
if os.environ.get('RENDER') or os.environ.get('TRUST_PROXY'):
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)

limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri=os.environ.get('RATELIMIT_STORAGE_URI', 'memory://'),
    default_limits=[],
    enabled=os.environ.get('RATELIMIT_ENABLED', '1') != '0',
)

app.config.update(
    MAIL_SERVER=os.environ.get('MAIL_SERVER', ''),
    MAIL_PORT=int(os.environ.get('MAIL_PORT', '587')),
    MAIL_USE_TLS=os.environ.get('MAIL_USE_TLS', '1') != '0',
    MAIL_USERNAME=os.environ.get('MAIL_USERNAME') or None,
    MAIL_PASSWORD=os.environ.get('MAIL_PASSWORD') or None,
    MAIL_DEFAULT_SENDER=os.environ.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_USERNAME'),
    MAIL_SUPPRESS_SEND=os.environ.get('MAIL_SUPPRESS_SEND') == '1',  # للاختبارات: بيسجّل الرسائل بدل ما يبعتها
)

mail = Mail(app)


# لما يتحدد دومين رسمي في SITE_URL: أي زيارة على عنوان onrender.com القديم تتحوّل (301) لنفس الصفحة على
# الدومين الجديد، فالروابط القديمة اللي اتبعتت للناس تفضل شغالة. لا يشتغل لو SITE_URL فاضي أو لسه onrender.
@app.before_request
def redirect_old_host():
    from urllib.parse import urlsplit
    site = (os.environ.get('SITE_URL') or '').strip().rstrip('/')
    if not site or request.method not in ('GET', 'HEAD') or request.path == '/health':
        return None
    target = urlsplit(site)
    host = (request.host or '').split(':')[0].lower()
    if (target.scheme in ('http', 'https') and target.hostname
            and not target.hostname.endswith('.onrender.com')
            and host.endswith('.onrender.com') and host != target.hostname.lower()):
        url = f"{target.scheme}://{target.netloc}{request.full_path.rstrip('?')}"
        return redirect(url, code=301)
    return None


# CSRF protection for every state-changing POST form.
@app.before_request
def enforce_csrf():
    if request.method == "POST" and request.path in ("/admin/exercise-images/bulk", "/admin/restore"):
        request.max_content_length = 64 * 1024 * 1024   # ملف ZIP للصور أكبر من حد الصفحات العادية
    if request.method == "POST" and request.path != "/webhooks/paymob":
        supplied = request.form.get("csrf_token", "")
        expected = session.get("_csrf_token", "")
        if not supplied or not expected or not hmac.compare_digest(supplied, expected):
            abort(400, description="CSRF validation failed.")


@app.context_processor
def inject_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return {"csrf_token": session["_csrf_token"]}


def sanitize_rich_html(value):
    # class على <p> مسموح (علشان phase-goal بتاع أهداف المراحل). باقي الـ attributes ممنوعة.
    return nh3.clean(
        value or "",
        tags={"b", "strong", "i", "em", "u", "p", "br", "ul", "ol", "li", "h4", "h5", "hr", "span"},
        attributes={"p": {"class"}},
        url_schemes=set(),
        strip_comments=True,
    )


def read_safe_image_upload(upload):
    if not upload or not upload.filename:
        return ""
    raw = upload.stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Image exceeds the 2 MB limit.")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        raise ValueError("Only valid PNG, JPEG, or WEBP image files are accepted.")
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


# ... هنا يكمل باقي الكود الخاص بالـ Routes والـ Functions ...
# --- بيانات الموقع الثابتة ---
@app.before_request
def make_csp_nonce():
    g.csp_nonce = secrets.token_urlsafe(16)


@app.context_processor
def inject_csp_nonce():
    return {'csp_nonce': getattr(g, 'csp_nonce', '')}


_CDNS = "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com"


@app.after_request
def add_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    nonce = getattr(g, 'csp_nonce', '')
    response.headers.setdefault('Content-Security-Policy',
        "default-src 'self' https: data:; img-src 'self' https: data: blob:; "
        f"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com {_CDNS}; "
        f"script-src 'self' 'nonce-{nonce}' 'wasm-unsafe-eval' {_CDNS}; script-src-attr 'none'; worker-src 'self' blob:; object-src 'none'; "
        f"font-src 'self' data: https://fonts.gstatic.com {_CDNS}; "
        "frame-ancestors 'self'; base-uri 'self'; form-action 'self'")
    if os.environ.get('RENDER'):
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    return response


@app.context_processor
def inject_global_vars():
    return dict(
        support_email="physioexpert8@gmail.com",
        disclaimer="Disclaimer: For educational purposes only."
    )


# --- الفلاتر ---
@app.template_filter('split_list')
def split_list_filter(s):
    if not s: return []
    return [item.strip() for item in s.split(',')]

@app.template_filter('split_currents')
def split_currents_filter(s):
    """يقسّم اسم التيار الكهربي لأكتر من تيار: (القائمة, 'OR'|'AND').
    الفاصل + أو & أو and = AND ، أما الفاصلة/؛/سطر جديد/or = OR. الفواصل داخل الأقواس مش بتقسّم."""
    text = str(s or '').strip()
    if not text:
        return ([], 'OR')
    parts, buf, depth, and_seen = [], '', 0, False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        if depth == 0:
            rest = text[i:]
            m = re.match(r'\s*(?:\+|&)\s*', rest) or re.match(r'\s+and\s+(?=[A-Z])', rest)
            if m:
                and_seen = True
                parts.append(buf); buf = ''; i += m.end(); continue
            m = re.match(r'(?:\s*[;\n\r]\s*)|(?:,\s+(?=[A-Z0-9]))|(?:\s+or\s+(?=[A-Z]))', rest)
            if m:
                parts.append(buf); buf = ''; i += m.end(); continue
        buf += ch
        i += 1
    parts.append(buf)
    items = [x.strip(' ,;') for x in parts if x.strip(' ,;')]
    return (items or [text], 'AND' if and_seen else 'OR')


@app.template_filter('param_items')
def param_items_filter(s):
    """يحوّل نص المعاملات إلى أزواج (الاسم, القيمة) لعرضها في جدول مرتب.
    يفصل على السطر الجديد و | ، وعلى ; أو , لو بعدها "اسم:" فقط (علشان الجمل العادية متتقطعش)."""
    if not s:
        return []
    out = []
    for part in re.split(r'[\r\n|]+', str(s)):
        pieces = re.split(r';\s*(?=[^;:]{1,40}:)|,\s*(?=[A-Za-z][A-Za-z _/()\-]{1,30}:\s)', part)
        for seg in pieces:
            seg = seg.strip(' ;,')
            if not seg:
                continue
            if ':' in seg:
                k, v = seg.split(':', 1)
                if k.strip() and v.strip() and len(k.strip()) <= 40:
                    out.append((k.strip(), v.strip()))
                    continue
            out.append(('', seg))
    return out
