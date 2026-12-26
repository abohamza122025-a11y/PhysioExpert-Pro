"""نقطة الدخول: بتستورد كل الوحدات (اللي بتسجّل الـ routes على نفس الـ app) وبتشغّل التهيئة.
gunicorn app:app
"""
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

from core import (  # noqa: F401
    CLINICAL_MODELS,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    INSTAPAY_HANDLE,
    INSTAPAY_URL,
    PRINT_WAIT_HOURS,
    SECRET_KEY,
    SUB_DAYS,
    TRIAL_DAYS,
    add_security_headers,
    app,
    client,
    db,
    db_url,
    enforce_csrf,
    inject_csrf_token,
    inject_global_vars,
    limiter,
    login_manager,
    mail,
    param_items_filter,
    read_safe_image_upload,
    sanitize_rich_html,
    split_list_filter,
)
from clinical_rules import (  # noqa: F401
    EST_OVERRIDES,
    NONE3,
    TENS_CONV,
    US_RULES,
    _norm_name,
    apply_us_rule,
    find_rule_key,
)
from models import (  # noqa: F401
    SearchMiss,
    SearchLog,
    PrintEvent,
    UserSession,
    BulkImageHash,
    AIProtocol,
    AIUsage,
    ElectrodeImage,
    ExerciseImage,
    Favorite,
    Payment,
    PrintLog,
    Protocol,
    User,
    WebhookEvent,
    admin_required,
    load_user,
)
from search import (  # noqa: F401
    _clinical_condition_score,
    _clinical_protocol_result,
    _clinical_text,
    ensure_columns,
    find_clinical_protocol,
    get_ai_protocol,
    search_protocol,
)
import account  # noqa: F401  (المفضلة وسجل البحث)
import jobs  # noqa: F401  (تنبيه التجديد + التقرير الأسبوعي)
import admin_backup  # noqa: F401  (تنزيل نسخة كاملة من لوحة الأدمن)
import admin_restore  # noqa: F401  (استعادة من ملف التصدير)
import admin_activity  # noqa: F401  (نشاط المستخدمين + إدارة الأدمنز)
from admin_users import (  # noqa: F401
    admin_activate,
    admin_cancel_subscription,
    fix_ultrasound,
    toggle_print,
    update_db_schema,
)
from excel_io import (  # noqa: F401
    COND_COLS,
    COND_WIDTHS,
    EX_COLS,
    EX_WIDTHS,
    NOTE_HEADS,
    _ExParser,
    _cell,
    _import_legacy_df,
    _import_template_workbook,
    build_template_workbook,
    delete_protocol,
    download_template,
    exercises_to_rows,
    import_excel,
    join_notes,
    parse_template_workbook,
    rows_to_exercises_html,
    split_notes,
)
from auth import (  # noqa: F401
    _canonical_email,
    _email_alias_taken,
    _reset_link_base,
    _build_reset_message,
    forgot_password,
    import_generated_json,
    login,
    logout,
    mail_configured,
    register,
    reset_password,
    setup_system,
    update_content,
)
from images import (  # noqa: F401
    _exercise_images_redirect,
    _image_keys,
    admin_add_electrode_image,
    admin_add_exercise_image,
    admin_delete_electrode_image,
    admin_delete_exercise_image,
    admin_exercise_images,
    admin_bulk_exercise_images,
    _render_admin_images,
    admin_toggle_reviewed,
    admin_update_exercise_image,
    collect_exercise_names,
    electrode_images_for,
    ex_key,
    exercise_images_for,
    process_exercise_image,
    read_image_bytes,
    serve_electrode_image,
    serve_exercise_image,
)
import electrode_admin  # noqa: F401  (أدوات صور الإلكترود)
import ai_images  # noqa: F401  (مسودات صور بالذكاء الاصطناعي)
from exercises import (  # noqa: F401
    _plain_len,
    admin_normalize_exercises,
    admin_restore_exercises,
    normalize_exercises_html,
)
from ai import (  # noqa: F401
    AI_CATEGORIES,
    AI_DAILY_LIMIT,
    GEMINI_FALLBACK_MODEL,
    _ai_cache_get,
    _ai_cache_put,
    _extract_json,
    _gemini_call,
    _grounding_sources,
    _lines,
    _s,
    admin_delete_ai_draft,
    admin_promote_ai_draft,
    ai_budget_ok,
    ai_candidate_names,
    ai_generate_protocol,
    ai_match_condition,
    ai_retrieve_or_generate,
    build_ai_result,
)
from payments import (  # noqa: F401
    WEBHOOK_ALERT_OUTCOMES,
    _alert_admin,
    _apply_payment,
    _cycle_start,
    _protocol_key,
    _record_webhook,
    _site_url,
    admin_add_extra_print,
    admin_payments,
    admin_resolve_webhook,
    admin_toggle_student,
    checkout,
    get_print_quota,
    inject_print_quota,
    payment_anomalies,
    payment_return,
    paymob_webhook,
    print_authorize,
    subscription_expired,
)
from pages import (  # noqa: F401
    _SUGGEST_CACHE,
    _all_suggest_names,
    admin_missed_searches,
    suggest,
    home,
)
from admin_protocols import (  # noqa: F401
    add_manual,
    admin_dashboard,
    edit_protocol,
    export_data,
    manual_reset,
)

with app.app_context():
    db.create_all()
    ensure_columns()
    _admin_email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    if _admin_email:
        _u = User.query.filter(db.func.lower(User.email) == _admin_email).first()
        if _u and not _u.is_admin:
            _u.is_admin = True
            db.session.commit()
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=False)
