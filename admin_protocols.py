"""لوحة الأدمن وإدارة البروتوكولات."""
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

from models import AIProtocol, ElectrodeImage, Protocol, User, admin_required
from core import app, db, read_safe_image_upload, sanitize_rich_html
from ai import ai_candidate_names


@app.route('/admin')
@admin_required
def admin_dashboard():
    protocols = Protocol.query.all()
    users = User.query.all()
    images = (ElectrodeImage.query.with_entities(ElectrodeImage.id, ElectrodeImage.condition_label,
              ElectrodeImage.caption, ElectrodeImage.created_at).order_by(ElectrodeImage.id.desc()).all())
    ai_drafts = (AIProtocol.query.with_entities(AIProtocol.id, AIProtocol.name_en, AIProtocol.created_at,
                 AIProtocol.promoted).order_by(AIProtocol.id.desc()).limit(100).all())
    backup_count = Protocol.query.filter(Protocol.exercises_backup.isnot(None)).count()
    return render_template('admin.html', protocols=protocols, users=users, images=images,
                           ai_drafts=ai_drafts, condition_names=ai_candidate_names(), backup_count=backup_count)


# Password reset is POST-only; password is never placed in a URL.
@app.route('/admin/reset-user-password/<int:user_id>', methods=['POST'])
@admin_required
def manual_reset(user_id):
    user = User.query.get_or_404(user_id)
    new_password = request.form.get("new_password", "")
    if len(new_password) < 12:
        flash("Password must be at least 12 characters.", "danger")
        return redirect(url_for("admin_dashboard"))
    user.password = generate_password_hash(new_password, method="pbkdf2:sha256")
    db.session.commit()
    flash(f"Password updated for {user.email}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route('/admin/add-manual', methods=['POST'])
@admin_required
def add_manual():
    try:
        image_data = read_safe_image_upload(request.files.get("electrode_image"))
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin_dashboard"))

    form = request.form
    disease_name = form.get("disease_name", "").strip()
    if not disease_name:
        flash("Disease name is required.", "danger")
        return redirect(url_for("admin_dashboard"))

    p = Protocol(
        disease_name=disease_name,
        category=form.get("category", "General").strip() or "General",
        keywords=form.get("keywords", "").strip(),
        description=form.get("description", "").strip(),
        estim_type=form.get("estim_type", "").strip(),
        estim_params=form.get("estim_params", "").strip(),
        estim_role=form.get("estim_role", "").strip(),
        # These fields are optional because the current admin form does not include them.
        us_type=form.get("us_type", "").strip(),
        us_params=form.get("us_params", "").strip(),
        us_role=form.get("us_role", "").strip(),
        exercises_list=sanitize_rich_html(form.get("exercises_list", "")),
        exercises_role=form.get("exercises_role", "").strip(),
        ex_frequency=form.get("ex_frequency"),
        ex_intensity=form.get("ex_intensity"),
        ex_progression=form.get("ex_progression"),
        evidence_level=form.get("evidence_level", "Grade A"),
        source_ref=form.get("source_ref", "").strip(),
        video_link=form.get("video_link", "").strip(),
        notes=form.get("notes", "").strip(),
        electrode_image=image_data,
    )
    try:
        db.session.add(p)
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Unable to add manual protocol")
        flash("Unable to save the protocol. Please review the entered data.", "danger")
        return redirect(url_for("admin_dashboard"))

    flash("Manual Protocol Added Successfully!", "success")
    return redirect(url_for("admin_dashboard"))


@app.route('/admin/edit/<int:id>', methods=['GET', 'POST'])
@admin_required
def edit_protocol(id):
    p = Protocol.query.get_or_404(id)
    if request.method == 'POST':
        form = request.form
        p.disease_name = form.get('disease_name', p.disease_name).strip()
        p.category = form.get('category', p.category)
        p.description = form.get('description', p.description)
        p.keywords = form.get('keywords', p.keywords)
        p.estim_type = form.get('estim_type', p.estim_type)
        p.estim_params = form.get('estim_params', p.estim_params)
        p.estim_role = form.get('estim_role', p.estim_role)
        p.us_type = form.get('us_type', p.us_type)
        p.us_params = form.get('us_params', p.us_params)
        p.us_role = form.get('us_role', p.us_role)
        p.exercises_list = sanitize_rich_html(form.get('exercises_list', p.exercises_list or ''))
        p.exercises_role = form.get('exercises_role', p.exercises_role)
        p.ex_frequency = form.get('ex_frequency', p.ex_frequency)
        # Preserve these existing values unless a future form explicitly submits them.
        if 'ex_intensity' in form:
            p.ex_intensity = form.get('ex_intensity')
        if 'ex_progression' in form:
            p.ex_progression = form.get('ex_progression')
        if 'evidence_level' in form:
            p.evidence_level = form.get('evidence_level')
        p.source_ref = form.get('source_ref', p.source_ref)
        p.video_link = form.get('video_link', p.video_link)
        p.notes = form.get('notes', p.notes)
        if 'reviewed_present' in form:
            p.reviewed = bool(form.get('reviewed'))

        try:
            uploaded_image = read_safe_image_upload(request.files.get("electrode_image"))
            if uploaded_image:
                p.electrode_image = uploaded_image
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_template("edit_protocol.html", protocol=p), 400

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception("Unable to update protocol %s", id)
            flash("Unable to update the protocol. Please review the entered data.", "danger")
            return render_template("edit_protocol.html", protocol=p), 400

        flash('Protocol Updated Successfully!', 'success')
        return redirect(url_for('admin_dashboard'))

    return render_template('edit_protocol.html', protocol=p)


@app.route('/admin/export-data')
@admin_required
def export_data():
    protocols = Protocol.query.all()
    p_data = [{
        'disease_name': p.disease_name,
        'category': p.category,
        'description': p.description,
        'notes': p.notes
    } for p in protocols]
    
    df_protocols = pd.DataFrame(p_data)
    
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df_protocols.to_excel(writer, sheet_name='Protocols', index=False)
        users = User.query.all()
        u_data = [{'email': u.email, 'is_admin': u.is_admin} for u in users]
        df_users = pd.DataFrame(u_data)
        df_users.to_excel(writer, sheet_name='Users', index=False)

    output.seek(0)
    
    return send_file(
        output, 
        download_name=f'physio_backup_{datetime.now().strftime("%Y-%m-%d")}.xlsx',
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
