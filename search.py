"""البحث في المكتبة السريرية والبروتوكولات + ensure_columns."""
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

from core import CLINICAL_MODELS, GEMINI_MODEL, app, client, db
from clinical_rules import _norm_name
from models import Protocol


# ==========================================
# تحديث الأعمدة الناقصة تلقائيًا عند التشغيل (بدون مسح بيانات)
# ==========================================
def ensure_columns():
    try:
        insp = inspect(db.engine)
        wanted = {
            'user': [('can_print', 'BOOLEAN DEFAULT FALSE'), ('subscribed_at', 'TIMESTAMP'),
                     ('is_student', 'BOOLEAN DEFAULT FALSE'), ('prints_cycle_start', 'TIMESTAMP'),
                     ('extra_prints', 'INTEGER DEFAULT 0'), ('renewal_reminded_for', 'TIMESTAMP')],
            'payment': [('provider_order_id', 'VARCHAR(64)')],
            'search_log': [('user_hidden', 'BOOLEAN DEFAULT FALSE')],
            'electrode_image': [('storage_key', 'VARCHAR(120)')],
            'exercise_image': [('storage_key', 'VARCHAR(120)')],
            'protocol': [('video_link', 'TEXT'), ('notes', 'TEXT'), ('exercises_backup', 'TEXT'), ('reviewed', 'BOOLEAN DEFAULT FALSE')],
        }
        for table, cols in wanted.items():
            existing = {c['name'] for c in insp.get_columns(table)}
            for name, ctype in cols:
                if name in existing:
                    continue
                try:
                    with db.engine.begin() as conn:
                        conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN {name} {ctype}'))
                    print(f"schema: added {table}.{name}")
                except Exception as e:
                    print(f"schema: {table}.{name}: {e}")
    except Exception as e:
        print(f"schema check failed: {e}")


# --- دالة الذكاء الاصطناعي ---
# --- دالة الذكاء الاصطناعي (النسخة المحسنة والمفصلة) ---
# --- دالة الذكاء الاصطناعي (نسخة الاستشاري - Pro) ---
def get_ai_protocol(disease_search):
    try:
        # إعدادات لزيادة طول الإجابة وسماحية الإبداع
        # max_output_tokens=3000: يسمح بكتابة مقال طويل جداً
        # temperature=0.7: يجعل التمارين متنوعة وليست محفوظة
        if client is None:
            print("Warning: GEMINI_API_KEY is not configured; AI generation is unavailable.")
            return None

        config = types.GenerateContentConfig(
            temperature=0.7,
            max_output_tokens=3000,
        )

        prompt = f"""
        Act as a Senior Physiotherapist Consultant with 20 years of experience. 
        Create a HIGHLY DETAILED Treatment Protocol for: "{disease_search}".

        CRITICAL INSTRUCTIONS:
        1. DO NOT Summarize. Be verbose and detailed.
        2. Exercises: You MUST provide 6 to 8 distinct exercises.
        3. For EACH exercise, format it exactly like this:
           - <b>Exercise Name</b><br>
           - Sets: [Number] | Reps: [Number]<br>
           - Instructions: [Detailed how-to]<br><br>
        4. Modalities: Be specific (Hz, us, W/cm2).

        OUTPUT FORMAT: Return a raw JSON object ONLY.
        Keys required: 
        "disease_name", 
        "keywords" (comma separated string), 
        "description" (detailed paragraph), 
        "estim_type", "estim_params", "estim_role", 
        "us_type", "us_params", "us_role", 
        "exercises_list" (This must be a single String containing all exercises formatted with HTML tags <br> and <b> as requested above), 
        "exercises_role", 
        "source_ref",
        "video_link" (return null or empty string),
        "electrode_image" (return null or empty string).

        If input is not medical, return JSON with key "error".
        """
        
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        text_response = response.text.strip()
        
        # تنظيف الرد من علامات الـ Markdown
        if text_response.startswith("```json"): text_response = text_response[7:]
        if text_response.endswith("```"): text_response = text_response[:-3]
        
        data = json.loads(text_response)
        
        if "error" in data: return None
        return data

    except Exception as e:
        print(f"❌ AI Error: {e}")
        return None



# ==========================================
# Clinical Library: search + presentation adapter
# ==========================================
def _clinical_text(value):
    return " ".join(str(value or "").strip().casefold().split())



def _clinical_condition_score(condition, query):
    """Match canonical names, aliases, and preserved source names in EN/AR."""
    q = _clinical_text(query)
    if not q:
        return 0
    names = []
    canonical = condition.canonical_name or {}
    if isinstance(canonical, dict):
        names.extend([canonical.get("en", ""), canonical.get("ar", "")])
    aliases = condition.aliases or []
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, dict):
                names.extend([alias.get("en", ""), alias.get("ar", "")])
    source_records = condition.source_records or []
    if isinstance(source_records, list):
        names.extend(r.get("original_name", "") for r in source_records if isinstance(r, dict))

    best = 0
    for name in names:
        n = _clinical_text(name)
        if not n:
            continue
        if q == n:
            best = max(best, 100)
        elif q in n:
            best = max(best, 80)
        elif n in q:
            best = max(best, 65)
    return best



def _clinical_protocol_result(condition, protocol):
    """Adapt the normalized clinical tables to the existing index.html contract."""
    Models = CLINICAL_MODELS
    Phase = Models["ClinicalProtocolPhase"]
    Exercise = Models["ClinicalExercise"]
    PhaseExercise = Models["ClinicalPhaseExercise"]

    content = protocol.content_en or {}
    presentation = content.get("clinical_presentation") or {}
    notes = content.get("clinical_notes") or {}
    summary = content.get("summary") or {}
    electro = content.get("electrotherapy") or []
    ultrasound = content.get("ultrasound") or {}

    # Escape source strings before creating the small HTML fragment consumed by the template.
    phase_html = []
    phases = (Phase.query.filter_by(protocol_id=protocol.protocol_id)
              .order_by(Phase.sort_order.asc()).all())
    for phase in phases:
        phase_content = phase.content_en or {}
        phase_name = html_escape(str(phase_content.get("name") or phase.phase_key or "Phase"))
        phase_goal = html_escape(str(phase_content.get("goal") or ""))
        phase_html.append(f"<h4>{phase_name}{(': ' + phase_goal) if phase_goal else ''}</h4><ul>")
        linked = (db.session.query(Exercise, PhaseExercise)
                  .join(PhaseExercise, PhaseExercise.exercise_id == Exercise.exercise_id)
                  .filter(PhaseExercise.phase_id == phase.phase_id)
                  .order_by(PhaseExercise.sort_order.asc()).all())
        for exercise, link in linked:
            ex = exercise.content_en or {}
            ex_name = html_escape(str(ex.get("name") or "Exercise"))
            instructions = html_escape(str(ex.get("instructions") or ""))
            dosage = html_escape(str(ex.get("dosage") or ""))
            phase_html.append("<li><b>" + ex_name + "</b>" +
                              ("<span>" + instructions + "</span>" if instructions else "") +
                              ("<i>" + dosage + "</i>" if dosage else "") + "</li>")
        phase_html.append("</ul>")

    def _clean_caution(x):
        # يشيل بادئة الحالة الخام زي "not_indicated:" من نص الاحتياطات
        return re.sub(r"^\s*(not[_ ]indicated|indicated|optional|contraindicated|recommended)\s*:\s*",
                      "", str(x), flags=re.I).strip()

    us_cautions = [c for c in (_clean_caution(x) for x in (ultrasound.get("cautions") or [])) if c]
    us_status = str(ultrasound.get("status") or "").strip().lower().replace(" ", "_")

    electro_list = [i for i in (electro if isinstance(electro, list) else []) if isinstance(i, dict)]
    electro_types, electro_params, electro_goals = [], [], []
    for item in electro_list:
        if item.get("type"):
            electro_types.append(str(item["type"]))
        # لو فيه أكتر من وسيلة، نكتب اسم كل وسيلة كعنوان فوق معاملاتها عشان الصفوف متتلخبطش
        if len(electro_list) > 1 and item.get("type") and (item.get("parameters") or item.get("placement_guide")):
            electro_params.append(str(item["type"]))
        if item.get("parameters"):
            electro_params.append(str(item["parameters"]))
        if item.get("placement_guide"):
            electro_params.append("Placement: " + str(item["placement_guide"]))
        if item.get("goal"):
            electro_goals.append(str(item["goal"]))

    ultrasound_regimens = ultrasound.get("regimens") or []
    ultrasound_lines = []
    if ultrasound.get("summary"):
        ultrasound_lines.append(str(ultrasound["summary"]))
    for regimen in ultrasound_regimens:
        if isinstance(regimen, dict):
            ultrasound_lines.append(" | ".join(f"{k}: {v}" for k, v in regimen.items() if v not in (None, "")))
        else:
            ultrasound_lines.append(str(regimen))
    if us_status != "not_indicated":
        ultrasound_lines.extend(us_cautions)

    canonical = condition.canonical_name or {}
    # العرض: الاسم الإنجليزي ثم العربي بين قوسين
    _en = (canonical.get("en") if isinstance(canonical, dict) else None) or protocol.source_condition_name
    _ar = (canonical.get("ar") if isinstance(canonical, dict) else None) or ""
    display_name = display_title(_en, _ar)
    short_summary = summary.get("definition_short") or ""
    description = presentation.get("definition") or short_summary
    notes_text = "\n\n".join(part for part in [
        "Diagnosis: " + str(notes.get("assessment_diagnosis", "")) if notes.get("assessment_diagnosis") else "",
        "Manual Therapy: " + str(notes.get("manual_therapy", "")) if notes.get("manual_therapy") else "",
        "Precautions: " + str(notes.get("precautions", "")) if notes.get("precautions") else "",
        "Ultrasound cautions: " + "; ".join(us_cautions) if us_cautions else "",
    ] if part)

    match_names = []
    if isinstance(canonical, dict):
        match_names += [canonical.get("en", ""), canonical.get("ar", "")]
    for alias in (condition.aliases or []):
        if isinstance(alias, dict):
            match_names += [alias.get("en", ""), alias.get("ar", "")]
    match_names.append(protocol.source_condition_name or "")

    # صورة الإلكترود من الجدول القديم (فورم تعديل البروتوكول)
    legacy_image = ""
    try:
        keys = {_norm_name(n) for n in match_names if n}
        keys.discard("")
        if keys:
            row = (Protocol.query
                   .filter(func.lower(Protocol.disease_name).in_(list(keys)))
                   .filter(Protocol.electrode_image.isnot(None), Protocol.electrode_image != "")
                   .first())
            if row:
                legacy_image = row.electrode_image
    except Exception as exc:
        app.logger.exception("legacy electrode image lookup failed: %s", exc)

    return {
        "match_names": [n for n in match_names if n],
        "disease_name": display_name,
        "category": protocol.specialty or condition.specialty or "General",
        "keywords": ", ".join([display_name, protocol.source_condition_name or "", protocol.specialty or ""]),
        "description": description,
        "estim_type": ", ".join(electro_types),
        "estim_params": "\n".join(electro_params),
        "estim_role": "\n".join(electro_goals),
        "us_type": ultrasound.get("status") or ("Ultrasound" if ultrasound else ""),
        "us_params": "\n".join(ultrasound_lines),
        "us_role": ultrasound.get("goal") or "",
        "exercises_list": "".join(phase_html),
        "exercises_role": "Progressive rehabilitation phases",
        "ex_frequency": "",
        "ex_intensity": "",
        "ex_progression": "",
        "evidence_level": "",
        "source_ref": content.get("scientific_reference") or "",
        "electrode_image": legacy_image,
        "video_link": "",
        "notes": notes_text,
        "clinical_warning": "هذا البروتوكول قيد المراجعة ولم يحصل على اعتماد سريري. يجب مراجعته وتكييفه مع تقييم المريض والإرشادات المعتمدة قبل الاستخدام.",
        "clinical_status": protocol.clinical_approval_status or "not_approved",
        "is_clinical_library": True,
        "source_record_id": protocol.source_record_id,
    }



def find_clinical_protocol(query):
    """Search the 80-item registry in both languages and resolve via condition_id."""
    Models = CLINICAL_MODELS
    conditions = Models["ClinicalCondition"].query.all()
    scored = [( _clinical_condition_score(c, query), c) for c in conditions]
    scored = [(score, condition) for score, condition in scored if score > 0]
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)

    # Try the best-matching condition first. For consolidated diagnoses, prefer
    # the source protocol whose original name best matches the user's wording.
    best_score, condition = scored[0]
    protocols = Models["ClinicalProtocol"].query.filter_by(condition_id=condition.condition_id).all()
    if not protocols:
        return None
    q = _clinical_text(query)
    protocols.sort(key=lambda p: (100 if q == _clinical_text(p.source_condition_name) else
                                  80 if q in _clinical_text(p.source_condition_name) else 0), reverse=True)
    return _clinical_protocol_result(condition, protocols[0])



def search_protocol(q, reviewed_only=False, max_rank=None):
    """أفضل نتيجة: اسم مطابق، ثم كلمة مفتاحية مطابقة، ثم يبدأ بالكلمة، ثم يحتويها.
    reviewed_only: البروتوكولات اللي اتراجعت بس. max_rank: أقل تطابق مقبول (2 = يبدأ بالكلمة)."""
    ql = _norm_name(q)
    query = Protocol.query.filter(
        (Protocol.disease_name.ilike(f"%{q}%")) | (Protocol.keywords.ilike(f"%{q}%"))
    )
    if reviewed_only:
        query = query.filter(Protocol.reviewed.is_(True))
    rows = query.all()
    if not rows:
        return None

    def rank(p):
        n = _norm_name(p.disease_name)
        kws = [_norm_name(k) for k in (p.keywords or '').split(',')]
        if n == ql:
            return 0
        if ql in kws:
            return 1
        if n.startswith(ql):
            return 2
        if ql in n:
            return 3
        return 4
    rows.sort(key=lambda p: (rank(p), len(p.disease_name or '')))
    if max_rank is not None and rank(rows[0]) > max_rank:
        return None
    return rows[0]
