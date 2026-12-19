"""تسجيل الدخول والتسجيل واستعادة كلمة المرور."""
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
import mailer
import password_reset
import threading
from diagnosis_names import display_title, english_for
import paymob
from billing import (PRICE_REGULAR_EGP, PRICE_STUDENT_EGP, EXTRA_PRINT_EGP,
                     INCLUDED_PRINTS, subscription_price, print_decision)
from flask_mail import Message as MailMessage

from core import app, db, limiter, mail
from models import User


@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("5 per minute;30 per hour", methods=["POST"])
def login():
    disease = (request.values.get('disease') or '').strip()[:200]
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password, password):
            login_user(user, remember=True)
            return redirect(url_for('home', disease=disease) if disease else url_for('home'))
        flash('Login Failed. Check email/password', 'danger')
        return render_template('login.html', email=email, disease=disease), 401
    return render_template('login.html', disease=disease)



def mail_configured():
    """الإيميل جاهز لو فيه مرسِل + (Brevo API أو سيرفر SMTP)."""
    return bool(app.config.get('MAIL_DEFAULT_SENDER') and (mailer.api_enabled() or app.config.get('MAIL_SERVER')))


def send_email(subject, recipients, body):
    """بيبعت عبر Brevo API لو متظبط، وإلا عبر SMTP. بيرمي exception لو فشل."""
    if mailer.api_enabled():
        mailer.send_brevo(subject, recipients, body, sender=app.config['MAIL_DEFAULT_SENDER'])
    else:
        mail.send(MailMessage(subject=subject, recipients=recipients, body=body))



def _reset_link_base():
    """Base URL for reset links. On Render we require SITE_URL so a forged Host header can't poison the link."""
    site = (os.environ.get('SITE_URL') or '').rstrip('/')
    if site:
        return site
    if os.environ.get('RENDER'):
        return None
    return request.url_root.rstrip('/')



def _build_reset_message(user):
    """بيبني الرسالة (والرابط) جوه الطلب نفسه: url_for وrequest مش متاحين في thread منفصل."""
    base = _reset_link_base()
    if not base:
        app.logger.error('Password reset email not sent: SITE_URL is not configured.')
        return None
    token = password_reset.make_token(user, app.secret_key)
    link = f"{base}{url_for('reset_password', token=token)}"
    return MailMessage(subject=password_reset.RESET_SUBJECT, recipients=[user.email],
                       body=password_reset.reset_email_body(link))


def _dispatch_reset_email(user):
    """الرسالة بتتبني هنا، وإرسال SMTP البطيء بيحصل في thread: وقت الرد واحد سواء الحساب موجود أو لأ."""
    try:
        msg = _build_reset_message(user)
    except Exception:
        app.logger.exception('Unable to build password reset email')
        return
    if msg is None:
        return

    def work():
        with app.app_context():          # Flask-Mail محتاج app context بس
            try:
                send_email(msg.subject, msg.recipients, msg.body)
                app.logger.info('Password reset email handed to mail provider (%s)',
                                'Brevo API' if mailer.api_enabled() else app.config.get('MAIL_SERVER'))
            except Exception:
                app.logger.exception('Unable to send password reset email')

    if app.config.get('TESTING') and not app.config.get('FORCE_ASYNC_MAIL'):
        work()                       # في الاختبارات متزامن عشان النتيجة تتفحص فورًا
    else:
        threading.Thread(target=work, daemon=True).start()


@app.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    enabled = mail_configured()
    if request.method == 'POST' and enabled:
        email = request.form.get('email', '').strip().lower()
        user = User.query.filter(db.func.lower(User.email) == email).first() if email else None
        if user:
            app.logger.info('Password reset requested for user #%s: sending email', user.id)
            _dispatch_reset_email(user)
        else:
            # بيتسجّل في اللوج بس (السيرفر)، والمستخدم بيشوف نفس الرسالة في الحالتين
            app.logger.info('Password reset requested for an email with no account: nothing sent')
        # Same answer whether or not the account exists, so emails can't be enumerated.
        flash('لو الإيميل ده مسجّل عندنا، هتوصلك رسالة فيها رابط إعادة تعيين كلمة المرور خلال دقائق.', 'success')
        return redirect(url_for('forgot_password'))
    return render_template('forgot_password.html', mail_enabled=enabled)



@app.route('/reset-password/<token>', methods=['GET', 'POST'], endpoint='reset_password')
@limiter.limit("10 per hour", methods=["POST"])
def reset_password(token):
    user = password_reset.read_token(token, app.secret_key, lambda uid: db.session.get(User, uid) if uid else None)
    if user is None:
        flash('الرابط غير صالح أو انتهت مدته. اطلب رابط جديد.', 'danger')
        return redirect(url_for('forgot_password'))
    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm = request.form.get('confirm', '')
        if len(password) < 12:
            flash('كلمة المرور لازم تكون 12 حرف على الأقل.', 'danger')
            return render_template('reset_password.html', token=token), 400
        if password != confirm:
            flash('كلمتا المرور غير متطابقتين.', 'danger')
            return render_template('reset_password.html', token=token), 400
        user.password = generate_password_hash(password, method='pbkdf2:sha256')
        db.session.commit()
        flash('تم تغيير كلمة المرور. سجّل الدخول بالكلمة الجديدة.', 'success')
        return redirect(url_for('login'))
    return render_template('reset_password.html', token=token)



_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+$")


def _valid_email(email):
    """إيميل بصيغة عادية فقط (من غير علامات اقتباس أو مسافات أو رموز خاصة)."""
    return bool(email) and len(email) <= 150 and bool(_EMAIL_RE.match(email))


@app.route('/register', methods=['GET', 'POST'])
@limiter.limit("10 per hour", methods=["POST"])
def register():
    disease = (request.values.get('disease') or '').strip()[:200]
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        if len(password) < 12:
            flash('Password must be at least 12 characters.', 'danger')
            return render_template('register.html', email=email, disease=disease), 400
        if not _valid_email(email):
            flash('Enter a valid email address.', 'danger')
            return render_template('register.html', email=email, disease=disease), 400
        if User.query.filter_by(email=email).first() or _email_alias_taken(email):
            flash('This email is already registered. Please log in.', 'danger')
            return render_template('register.html', email=email, disease=disease), 400
        try:
            user = User(email=email, password=generate_password_hash(password, method='pbkdf2:sha256'))
            db.session.add(user)
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash('Unable to create account. Please try again.', 'danger')
            return render_template('register.html', email=email, disease=disease), 400
        login_user(user, remember=True)
        return redirect(url_for('home', disease=disease) if disease else url_for('home'))
    return render_template('register.html', disease=disease)



def _canonical_email(e):
    e = (e or '').strip().lower()
    if '@' not in e:
        return e
    local, domain = e.rsplit('@', 1)
    if domain in ('gmail.com', 'googlemail.com'):
        local = local.split('+')[0].replace('.', '')
        domain = 'gmail.com'
    else:
        local = local.split('+')[0]
    return f'{local}@{domain}'



def _email_alias_taken(email):
    """التجربة المجانية لمرة واحدة: نفس الإيميل بنقاط أو +alias يتحسب حساب مكرر."""
    target = _canonical_email(email)
    for (e,) in db.session.query(User.email).all():
        if _canonical_email(e) == target:
            return True
    return False



@app.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

# Disabled: this legacy GET endpoint overwrites legacy protocols by flattening phases.
@app.route('/admin/update-content')
@login_required
def update_content():
    abort(405)


# Permanently disabled: the old route executed db.drop_all() and embedded admin credentials.
@app.route('/setup-sys-secure-hmna12-4-2026')
def setup_system():
    abort(404)


# ==========================================
# دالة استيراد ملف JSON المولد (للعمل على Render)
# ==========================================
# Disabled: legacy importer writes flattened data through GET and can overwrite records.
@app.route('/admin/import-generated-json')
@login_required
def import_generated_json():
    abort(405)
