"""جداول قاعدة البيانات + user_loader + admin_required."""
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
import password_reset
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

from core import PRINT_WAIT_HOURS, TRIAL_DAYS, db, login_manager





# --- 2. الجداول (Models) ---
class User(UserMixin, db.Model):
    def get_id(self):
        # بصمة هاش كلمة السر داخل الجلسة: أي تغيير للباسورد بيبطل كل الجلسات القديمة
        return f"{self.id}.{password_reset._fingerprint(self.password)}"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    subscription_end = db.Column(db.DateTime, nullable=True)
    # تاريخ بداية الاشتراك المدفوع (لحساب أول 24 ساعة قبل الطباعة)
    subscribed_at = db.Column(db.DateTime, nullable=True)
    # عمود can_print القديم بقى "استثناء يدوي من الأدمن" للمشتركين فقط
    can_print_override = db.Column('can_print', db.Boolean, default=False)
    # خصم الطلبة (الأدمن يفعّله بعد استلام إثبات الطالب على الإيميل)
    is_student = db.Column(db.Boolean, default=False)
    # بداية دورة الطباعة الحالية (بتتجدد مع كل دفع اشتراك) ورصيد الطباعات الإضافية المدفوعة
    prints_cycle_start = db.Column(db.DateTime, nullable=True)
    extra_prints = db.Column(db.Integer, default=0)
    # آخر نهاية اشتراك اتبعتله عليها تنبيه التجديد (عشان التنبيه يتبعت مرة واحدة لكل دورة)
    renewal_reminded_for = db.Column(db.DateTime, nullable=True)

    @property
    def trial_end(self):
        return (self.created_at or datetime.utcnow()) + timedelta(days=TRIAL_DAYS)

    @property
    def is_paid(self):
        return bool(
            self.subscription_end
            and self.subscription_end > datetime.utcnow()
        )

    @property
    def in_trial(self):
        return (
            not self.is_paid
            and datetime.utcnow() < self.trial_end
        )

    @property
    def has_access(self):
        return bool(self.is_admin or self.is_paid or self.in_trial)

    @property
    def days_left(self):
        if self.is_admin:
            return None

        end = self.subscription_end if self.is_paid else self.trial_end
        remaining = (end - datetime.utcnow()).total_seconds()

        return max(int((remaining + 86399) // 86400), 0)

    @property
    def can_print(self):
        """الطباعة: للأدمن دايمًا. للمشترك بعد 24 ساعة. التجربة المجانية: ممنوعة."""
        if self.is_admin:
            return True
        if not self.is_paid:
            return False
        if self.can_print_override:
            return True
        if self.subscribed_at is None:      # مشتركين قدام قبل إضافة التاريخ
            return True
        return datetime.utcnow() >= self.subscribed_at + timedelta(hours=PRINT_WAIT_HOURS)

    @property
    def status_label(self):
        if self.is_admin:
            return "Admin"
        if self.is_paid:
            return f"Paid - {self.days_left} days left"
        if self.in_trial:
            return f"Trial - {self.days_left} days left"
        return "Expired"



class Protocol(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # جعلنا التصنيف 200 للأمان
    category = db.Column(db.String(200), default="General") 
    disease_name = db.Column(db.String(200), nullable=False)
    
    # 👇👇 حولنا كل شيء يحتمل الطول إلى db.Text 👇👇
    keywords = db.Column(db.Text)
    description = db.Column(db.Text)
    
    estim_type = db.Column(db.String(200))
    estim_params = db.Column(db.Text)
    estim_role = db.Column(db.Text)
    
    us_type = db.Column(db.String(200))
    us_params = db.Column(db.Text)
    us_role = db.Column(db.Text)
    
    exercises_list = db.Column(db.Text)
    exercises_role = db.Column(db.Text)
    
    ex_frequency = db.Column(db.Text)
    ex_intensity = db.Column(db.Text)
    ex_progression = db.Column(db.Text)
    
    # ⚠️ دي كانت سبب المشكلة الأخيرة، حولناها لـ Text
    evidence_level = db.Column(db.Text) 
    
    source_ref = db.Column(db.Text)
    
    electrode_image = db.Column(db.Text)
    video_link = db.Column(db.Text) # أحياناً الروابط بتكون طويلة
    notes = db.Column(db.Text, nullable=True)
    # نسخة التمارين الأصلية قبل التحويل للصيغة المنظمة (للتراجع)
    exercises_backup = db.Column(db.Text, nullable=True)
    # تمت مراجعته: بيتقدّم على المحتوى العام من المكتبة السريرية لو الاسم مطابق
    reviewed = db.Column(db.Boolean, default=False)



class PrintLog(db.Model):
    """سجل الطباعة: بيتحسب عدد البروتوكولات المختلفة اللي اتطبعت في دورة الاشتراك."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    protocol_key = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)



class Payment(db.Model):
    """كل عملية دفع (اشتراك أو طباعة إضافية) وحالتها. التفعيل بيتم من الـ webhook بس."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)          # subscription | extra_print
    amount_egp = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(12), nullable=False, default='pending')   # pending | paid | failed
    provider = db.Column(db.String(20), default='paymob')
    provider_txn_id = db.Column(db.String(64), unique=True, nullable=True)
    # رقم الأوردر عند Paymob (موقّع داخل الـ HMAC): بيربط الـ webhook بالـ Payment الصح
    provider_order_id = db.Column(db.String(64), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    paid_at = db.Column(db.DateTime, nullable=True)



class WebhookEvent(db.Model):
    """سجل كل webhook وصل من Paymob وعدّى فحص الـ HMAC، ونتيجة معالجته.

    مش بنخزّن الـ payload الخام (فيه بيانات كارت مقنّعة وبيانات عميل)؛ بس الحقول اللازمة للمراجعة.
    """
    id = db.Column(db.Integer, primary_key=True)
    received_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    provider = db.Column(db.String(20), default='paymob')
    txn_id = db.Column(db.String(64), index=True)
    merchant_ref = db.Column(db.String(64), index=True)
    payment_id = db.Column(db.Integer, db.ForeignKey('payment.id'), nullable=True, index=True)
    success = db.Column(db.Boolean)
    pending = db.Column(db.Boolean)
    amount_cents = db.Column(db.Integer)
    currency = db.Column(db.String(8))
    # applied | duplicate | failed | pending | ignored | no_payment | amount_mismatch | not_applied | apply_error
    outcome = db.Column(db.String(24), nullable=False, index=True)
    note = db.Column(db.String(250))
    needs_attention = db.Column(db.Boolean, default=False, index=True)
    resolved = db.Column(db.Boolean, default=False)



class SearchMiss(db.Model):
    """بحثات ماطلعش لها بروتوكول: دي قايمة المحتوى الجاي."""
    id = db.Column(db.Integer, primary_key=True)
    query = db.Column(db.String(200), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class ElectrodeImage(db.Model):
    """صور أماكن وضع الإلكترود. الصورة بتتخزن كبايتات وبتتعرض من /electrode-image/<id>."""
    id = db.Column(db.Integer, primary_key=True)
    condition_key = db.Column(db.String(250), index=True, nullable=False)
    condition_label = db.Column(db.String(250), nullable=False)
    caption = db.Column(db.String(250))
    mime = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    storage_key = db.Column(db.String(120), nullable=True)   # لو الصورة متخزنة في S3: مفتاح الملف (و data فاضي)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)



class Favorite(db.Model):
    """بروتوكولات/حالات المستخدم المفضلة (بيرجع لها بسرعة)."""
    __tablename__ = 'favorite'
    __table_args__ = (db.UniqueConstraint('user_id', 'key', name='uq_favorite_user_key'),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    key = db.Column(db.String(200), nullable=False)        # الاسم بعد التوحيد (للمنع من التكرار)
    name = db.Column(db.String(200), nullable=False)       # الاسم زي ما بيتعرض (واللي بيتبحث بيه)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SiteSetting(db.Model):
    """إعدادات عامة بسيطة (مفتاح/قيمة) بيتحكم فيها الأدمن، زي مقاس صور التمارين."""
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.String(200), nullable=False, default='')


class ExerciseImage(db.Model):
    """صورة/بطاقة لتمرين معيّن (بتتعدّل وتتبدّل من لوحة الأدمن في أي وقت). الصور بتتخزن في قاعدة البيانات."""
    id = db.Column(db.Integer, primary_key=True)
    exercise_key = db.Column(db.String(250), index=True, nullable=False)
    exercise_label = db.Column(db.String(250), nullable=False)
    aliases = db.Column(db.Text)            # أسماء بديلة للتمرين (مفصولة بفاصلة)
    caption = db.Column(db.String(250))
    sort_order = db.Column(db.Integer, default=0)
    mime = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    storage_key = db.Column(db.String(120), nullable=True)   # لو الصورة متخزنة في S3: مفتاح الملف (و data فاضي)
    size_kb = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)



class AIProtocol(db.Model):
    """بروتوكولات ولّدها Gemini: بتتخزن (كمسودة) علشان تتعرض تاني من غير ما نسأل Gemini من جديد."""
    id = db.Column(db.Integer, primary_key=True)
    query_key = db.Column(db.String(250), index=True)
    name_key = db.Column(db.String(250), index=True)
    name_en = db.Column(db.String(250))
    payload = db.Column(db.Text, nullable=False)
    created_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    promoted = db.Column(db.Boolean, default=False)



class AIUsage(db.Model):
    """عدّاد استخدام Gemini لكل مستخدم في اليوم (حماية من الاستهلاك الزائد)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, index=True)
    day = db.Column(db.String(10), index=True)
    count = db.Column(db.Integer, default=0)



@login_manager.user_loader
def load_user(user_id):
    uid, _, fp = str(user_id).partition('.')
    if not uid.isdigit():
        return None
    user = db.session.get(User, int(uid))
    if user is None or fp != password_reset._fingerprint(user.password):
        return None          # كلمة السر اتغيّرت (أو جلسة قديمة قبل التحديث): لازم دخول من جديد
    return user


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Admin access required', 'danger')
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return decorated_function


class UserSession(db.Model):
    """جلسة زيارة: بتبدأ أول نشاط، وبتتقفل لما يعدّي 30 دقيقة من غير نشاط. المدة تقريبية."""
    __tablename__ = 'user_session'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    started_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    last_seen_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    @property
    def seconds(self):
        if not (self.started_at and self.last_seen_at):
            return 0
        return max(int((self.last_seen_at - self.started_at).total_seconds()), 0)


class SearchLog(db.Model):
    """كل بحث (لقى نتيجة أو لا)."""
    __tablename__ = 'search_log'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    query = db.Column(db.String(200), nullable=False)
    found = db.Column(db.Boolean, default=False)
    matched = db.Column(db.String(200))
    # المستخدم مسح سجله من صفحته: بيتخفي عنده بس، والإحصائيات (الأدمن) تفضل زي ما هي
    user_hidden = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class PrintEvent(db.Model):
    """كل محاولة طباعة (حتى لو الأدمن أو إعادة طباعة)، والنتيجة: allowed / blocked."""
    __tablename__ = 'print_event'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    title = db.Column(db.String(200))
    outcome = db.Column(db.String(40), default='allowed')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class AIImageDraft(db.Model):
    """صورة مولّدة بالذكاء الاصطناعي: مسودة فقط. مبتظهرش للمستخدمين غير لما الأدمن يوافق عليها."""
    __tablename__ = 'ai_image_draft'
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)             # 'electrode' | 'exercise'
    target_label = db.Column(db.String(250), nullable=False)
    prompt = db.Column(db.Text, nullable=False)
    model = db.Column(db.String(60))
    quality = db.Column(db.String(12))
    size = db.Column(db.String(12))
    refs = db.Column(db.Integer, default=0)                      # عدد صور المرجع المرفقة
    mime = db.Column(db.String(40), default='image/webp')
    data = db.Column(db.LargeBinary)                             # بيتفضّى بعد الموافقة/الرفض
    status = db.Column(db.String(12), default='pending', index=True)   # pending | approved | rejected
    created_by = db.Column(db.String(150))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class ElectrodeImageHash(db.Model):
    """مثل BulkImageHash لصور الإلكترود: إعادة رفع نفس الملف تتخطى من غير ترميز."""
    __tablename__ = 'electrode_image_hash'
    id = db.Column(db.Integer, primary_key=True)
    sha1 = db.Column(db.String(40), index=True, nullable=False)
    image_id = db.Column(db.Integer, index=True, nullable=False)


class BulkImageHash(db.Model):
    """بصمة الملف الأصلي لكل صورة اتضافت بالـ ZIP، عشان إعادة رفع نفس الـ ZIP تتخطى اللي خلص بسرعة (من غير إعادة ترميز)."""
    __tablename__ = 'bulk_image_hash'
    id = db.Column(db.Integer, primary_key=True)
    sha1 = db.Column(db.String(40), index=True, nullable=False)
    image_id = db.Column(db.Integer, index=True, nullable=False)
