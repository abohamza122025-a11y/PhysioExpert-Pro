"""إدارة اشتراكات المستخدمين من لوحة الأدمن."""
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

from core import SUB_DAYS, app, db
from models import Payment, Protocol, User, admin_required
from clinical_rules import apply_us_rule

# ==========================================
# 3. المسارات (Routes)
# ==========================================

# ⚠️ هام جداً: هذا الرابط بدون حماية لكي يعمل الإصلاح
# Disabled: database schema changes must be handled by reviewed migrations, not a public URL.
@app.route('/admin/update-db-schema')
def update_db_schema():
    abort(404)


# زر "Early print": استثناء يدوي للمشتركين فقط (قبل مرور 24 ساعة)
@app.route('/admin/toggle-print/<int:user_id>', methods=['POST'])
@admin_required
def toggle_print(user_id):
    user = User.query.get_or_404(user_id)
    user.can_print_override = not bool(user.can_print_override)
    db.session.commit()
    flash(f"Early-print exception updated for {user.email} (applies to paid users only).", "info")
    return redirect(url_for("admin_dashboard"))



# ---------- تفعيل / إلغاء الاشتراك (بعد تحويل InstaPay) ----------
@app.route('/admin/activate/<int:user_id>', methods=['POST'])
@admin_required
def admin_activate(user_id):
    u = User.query.get_or_404(user_id)
    now = datetime.utcnow()
    if u.is_paid:
        # تجديد وهو لسه مشترك: نمدد من تاريخ الانتهاء ومنلمسش تاريخ بداية الاشتراك
        u.subscription_end = u.subscription_end + timedelta(days=SUB_DAYS)
    else:
        u.subscribed_at = now
        u.subscription_end = now + timedelta(days=SUB_DAYS)
    u.prints_cycle_start = now
    db.session.add(Payment(user_id=u.id, kind='subscription', amount_egp=subscription_price(bool(u.is_student)),
                           status='paid', provider='instapay', paid_at=now))
    db.session.commit()
    flash(f'Subscription active for {u.email} until {u.subscription_end:%Y-%m-%d}', 'success')
    return redirect(url_for('admin_dashboard'))



@app.route('/admin/cancel-subscription/<int:user_id>', methods=['POST'])
@admin_required
def admin_cancel_subscription(user_id):
    u = User.query.get_or_404(user_id)
    u.subscription_end = None
    u.subscribed_at = None
    u.can_print_override = False
    db.session.commit()
    flash(f'Subscription cancelled for {u.email}', 'warning')
    return redirect(url_for('admin_dashboard'))



# ---------- تصحيح معاملات الـ Ultrasound في جدول البروتوكولات القديم ----------
@app.route('/admin/fix-ultrasound', methods=['POST'])
@admin_required
def fix_ultrasound():
    updated, unmatched = 0, []
    for p in Protocol.query.all():
        if apply_us_rule(p):
            updated += 1
        else:
            unmatched.append(p.disease_name)
    db.session.commit()
    msg = f'Ultrasound parameters updated for {updated} protocols.'
    if unmatched:
        msg += ' Not matched: ' + ', '.join(unmatched[:15]) + (' ...' if len(unmatched) > 15 else '')
    flash(msg, 'success' if not unmatched else 'warning')
    return redirect(url_for('admin_dashboard'))
