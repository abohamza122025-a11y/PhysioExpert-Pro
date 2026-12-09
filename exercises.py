"""تطبيع التمارين واسترجاعها."""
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

from core import app, db, sanitize_rich_html
from excel_io import exercises_to_rows, rows_to_exercises_html
from models import Protocol, admin_required





# ==========================================
# تحويل كل التمارين القديمة للصيغة المنظمة مرة واحدة (مع نسخة احتياطية وتراجع)
# ==========================================
def _plain_len(html_text):
    """طول النص بدون علامات ورموز - بنستخدمه نتأكد إن التحويل ماضيّعش محتوى."""
    t = re.sub(r'<[^>]+>', ' ', html_text or '')
    return len(re.sub(r'[\W_]+', '', t))



def normalize_exercises_html(old):
    """يرجّع (الحالة, النص الجديد). الحالات: empty / skip_format / skip_loss / unchanged / changed"""
    old = old or ''
    if not old.strip():
        return 'empty', old
    if '<li' not in old.lower():
        return 'skip_format', old            # نص عادي أو صيغة غير معروفة: مبنلمسهاش
    rows = [{'phase': r[0], 'phase_goal': r[1], 'exercise': r[2], 'instructions': r[3], 'dosage': r[4]}
            for r in exercises_to_rows(old)]
    if not rows:
        return 'skip_format', old
    new = sanitize_rich_html(rows_to_exercises_html(rows))
    if _plain_len(new) < 0.97 * _plain_len(old):
        return 'skip_loss', old              # التحويل هيضيّع جزء من المحتوى: يتراجع يدويًا
    return ('unchanged' if new == old else 'changed'), new



@app.route('/admin/normalize-exercises', methods=['POST'], endpoint='admin_normalize_exercises')
@admin_required
def admin_normalize_exercises():
    apply_changes = request.form.get('mode') == 'apply'
    counts = {'changed': 0, 'unchanged': 0, 'empty': 0, 'skip_format': 0, 'skip_loss': 0}
    skipped = []
    try:
        for p in Protocol.query.all():
            status, new = normalize_exercises_html(p.exercises_list)
            counts[status] += 1
            if status in ('skip_format', 'skip_loss'):
                skipped.append(p.disease_name)
            if apply_changes and status == 'changed':
                if not p.exercises_backup:
                    p.exercises_backup = p.exercises_list      # أول نسخة أصلية بس
                p.exercises_list = new
        if apply_changes:
            db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("normalize exercises failed")
        flash('Conversion failed. Nothing was changed.', 'danger')
        return redirect(url_for('admin_dashboard') + '#exercise-format')

    verb = 'Converted' if apply_changes else 'Preview - would convert'
    msg = (f"{verb} {counts['changed']} protocols. Already in the new format: {counts['unchanged']}. "
           f"Skipped: {counts['skip_format'] + counts['skip_loss']}.")
    if skipped:
        msg += ' Review manually: ' + ', '.join(skipped[:12]) + (' ...' if len(skipped) > 12 else '')
    if apply_changes and counts['changed']:
        msg += ' Originals are saved; use "Restore originals" to undo.'
    flash(msg, 'success' if apply_changes else 'info')
    return redirect(url_for('admin_dashboard') + '#exercise-format')



@app.route('/admin/restore-exercises', methods=['POST'], endpoint='admin_restore_exercises')
@admin_required
def admin_restore_exercises():
    restored = 0
    for p in Protocol.query.filter(Protocol.exercises_backup.isnot(None)).all():
        p.exercises_list = p.exercises_backup
        p.exercises_backup = None
        restored += 1
    db.session.commit()
    flash(f'Restored the original exercises for {restored} protocols.', 'warning')
    return redirect(url_for('admin_dashboard') + '#exercise-format')
