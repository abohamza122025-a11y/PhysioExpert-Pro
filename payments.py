"""الطباعة والحصص والدفع Paymob والـ webhook وتنبيهات الدفع."""
import os
import re
import math
import base64
import pandas as pd
from functools import wraps
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort, session, jsonify
from sqlalchemy.exc import IntegrityError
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

from core import INSTAPAY_HANDLE, INSTAPAY_URL, SUB_DAYS, app, db, mail
from models import Payment, PrintEvent, PrintLog, User, WebhookEvent, admin_required
from auth import mail_configured, _reset_link_base, send_email



# ==========================================
# الاشتراك والدفع والطباعة
# ==========================================
def _protocol_key(title):
    return re.sub(r'\s+', ' ', (title or '').strip().lower())[:200]



def _cycle_start(u):
    return u.prints_cycle_start or u.subscribed_at or (datetime.utcnow() - timedelta(days=SUB_DAYS))



def get_print_quota(u):
    """حالة الطباعة للمستخدم (للعرض في الواجهة وللقرار في السيرفر)."""
    if not getattr(u, 'is_authenticated', False):
        return None
    if u.is_admin:
        return {'unlimited': True, 'subscriber': True, 'included': INCLUDED_PRINTS, 'used': 0,
                'remaining': INCLUDED_PRINTS, 'extra': 0, 'extra_price': EXTRA_PRINT_EGP}
    used = (db.session.query(func.count(func.distinct(PrintLog.protocol_key)))
            .filter(PrintLog.user_id == u.id, PrintLog.created_at >= _cycle_start(u)).scalar() or 0)
    return {'unlimited': False, 'subscriber': bool(u.is_paid), 'included': INCLUDED_PRINTS,
            'used': used, 'remaining': billing.remaining_included(used),
            'extra': u.extra_prints or 0, 'extra_price': EXTRA_PRINT_EGP}



@app.context_processor
def inject_print_quota():
    return dict(print_quota=lambda: get_print_quota(current_user),
                price_regular=PRICE_REGULAR_EGP, price_student=PRICE_STUDENT_EGP,
                extra_print_price=EXTRA_PRINT_EGP, included_prints=INCLUDED_PRINTS,
                instapay_url=INSTAPAY_URL, instapay_handle=INSTAPAY_HANDLE)



def _log_print(title, outcome):
    try:
        db.session.add(PrintEvent(user_id=current_user.id, title=(title or '')[:200], outcome=outcome))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        app.logger.warning("print event log failed: %s", exc)


@app.route('/print/authorize', methods=['POST'], endpoint='print_authorize')
@login_required
def print_authorize():
    """بيتندهي قبل window.print(): بيخصم من الحصة ويسمح بالطباعة أو يرفض."""
    title = request.form.get('title')
    if current_user.is_admin:
        _log_print(title, 'allowed')
        return jsonify(ok=True)
    key = _protocol_key(title)
    if not key:
        return jsonify(ok=False, reason='bad_request'), 400
    if not current_user.can_print:
        _log_print(title, 'blocked')
        return jsonify(ok=False, reason='not_subscriber'), 403
    start = _cycle_start(current_user)
    already = db.session.query(PrintLog.id).filter(
        PrintLog.user_id == current_user.id, PrintLog.protocol_key == key,
        PrintLog.created_at >= start).first() is not None
    quota = get_print_quota(current_user)
    decision = print_decision(subscriber=True, already_printed=already, used=quota['used'],
                              extra_credits=quota['extra'])
    if decision == 'quota_exhausted':
        _log_print(title, 'blocked')
        return jsonify(ok=False, reason='quota_exhausted', price=EXTRA_PRINT_EGP), 402
    if decision in ('included', 'extra'):
        db.session.add(PrintLog(user_id=current_user.id, protocol_key=key))
        if decision == 'extra':
            current_user.extra_prints = max((current_user.extra_prints or 0) - 1, 0)
        db.session.commit()
    _log_print(title, 'allowed')
    q = get_print_quota(current_user)
    return jsonify(ok=True, remaining=q['remaining'], extra=q['extra'], decision=decision)



def _site_url(path):
    base = _reset_link_base()      # على Render لازم SITE_URL، عشان Host header مزوّر ما يغيّرش روابط Paymob
    if not base:
        raise RuntimeError('SITE_URL is not configured')
    return base + path



@app.route('/checkout/<kind>', methods=['POST'], endpoint='checkout')
@login_required
def checkout(kind):
    if kind not in ('subscription', 'extra-print'):
        abort(404)
    if kind == 'extra-print' and not current_user.is_paid:
        flash('الطباعة الإضافية متاحة للمشتركين فقط.', 'warning')
        return redirect(url_for('subscription_expired'))
    if not paymob.configured():
        flash('الدفع الإلكتروني لم يُفعَّل بعد. تواصل معنا على ' + 'physioexpert8@gmail.com' + ' لتفعيل اشتراكك.', 'warning')
        return redirect(url_for('subscription_expired'))
    amount = subscription_price(bool(current_user.is_student)) if kind == 'subscription' else EXTRA_PRINT_EGP
    pay = Payment(user_id=current_user.id, kind=kind.replace('-', '_'), amount_egp=amount)
    db.session.add(pay)
    db.session.commit()
    try:
        url, order_id = paymob.create_checkout(
            amount_egp=amount, reference=f'pep-{pay.id}', email=current_user.email,
            first_name=current_user.email.split('@')[0][:30],
            item_name='Physio Expert Pro - Monthly subscription' if kind == 'subscription' else 'Physio Expert Pro - Extra protocol print',
            notification_url=_site_url('/webhooks/paymob'),
            redirection_url=_site_url('/payment/return'))
        if order_id:
            pay.provider_order_id = order_id
            db.session.commit()
    except Exception as exc:
        app.logger.exception('Paymob checkout failed: %s', exc)
        pay.status = 'failed'
        db.session.commit()
        flash('تعذّر بدء عملية الدفع. حاول مرة تانية أو راسلنا.', 'danger')
        return redirect(url_for('subscription_expired'))
    return redirect(url)



def _apply_payment(pay):
    u = db.session.get(User, pay.user_id, with_for_update=True)   # (بيتجاهل على SQLite) يمنع ضياع تمديد لو دفعتين وصلوا مع بعض
    now = datetime.utcnow()
    if pay.kind == 'subscription':
        if u.is_paid:
            u.subscription_end = u.subscription_end + timedelta(days=SUB_DAYS)
        else:
            u.subscribed_at = now
            u.subscription_end = now + timedelta(days=SUB_DAYS)
        u.prints_cycle_start = now          # خمس طباعات جديدة مع كل تجديد
    elif pay.kind == 'extra_print':
        u.extra_prints = (u.extra_prints or 0) + 1



# حالات الـ webhook اللي لازم الأدمن يراجعها (بتتبعت عليها إنذار)
WEBHOOK_ALERT_OUTCOMES = {'no_payment', 'amount_mismatch', 'not_applied', 'apply_error', 'refunded',
                          'double_charge', 'order_mismatch', 'duplicate_txn'}



def _alert_admin(subject, body):
    """بيسجّل الإنذار في اللوج دايمًا، وبيبعته بالإيميل لو الإيميل متظبط."""
    app.logger.error('PAYMENT ALERT: %s | %s', subject, body)
    to = (os.environ.get('ADMIN_ALERT_EMAIL') or os.environ.get('ADMIN_EMAIL') or '').strip()
    if to and mail_configured():
        try:
            send_email(f'[Physio Expert Pro] {subject}', [to], body)
        except Exception:
            app.logger.exception('Unable to send payment alert email')



def _record_webhook(obj, outcome, *, ref='', pay=None, note=''):
    ev = WebhookEvent(
        txn_id=str(obj.get('id') or '')[:64] or None,
        merchant_ref=ref[:64] or None,
        payment_id=pay.id if pay is not None else None,
        success=obj.get('success') if isinstance(obj.get('success'), bool) else None,
        pending=obj.get('pending') if isinstance(obj.get('pending'), bool) else None,
        amount_cents=int(obj['amount_cents']) if str(obj.get('amount_cents') or '').isdigit() else None,
        currency=str(obj.get('currency') or '')[:8] or None,
        outcome=outcome, note=(note or '')[:250] or None,
        needs_attention=outcome in WEBHOOK_ALERT_OUTCOMES)
    db.session.add(ev)
    return ev



@app.route('/webhooks/paymob', methods=['POST'], endpoint='paymob_webhook')
def paymob_webhook():
    payload = request.get_json(silent=True) or {}
    obj = payload.get('obj') or {}
    secret = os.environ.get('PAYMOB_HMAC_SECRET', '')
    if not paymob.verify_hmac(obj, request.args.get('hmac', ''), secret):
        # مش بنكتبها في الجدول عشان حد مجهول ميقدرش يملّي قاعدة البيانات؛ اللوج كفاية
        app.logger.warning('Paymob webhook rejected: bad or missing HMAC (ip=%s)', request.remote_addr)
        abort(403)

    ref = str((obj.get('order') or {}).get('merchant_order_id') or '')
    if not ref.startswith('pep-'):
        ref = str((((obj.get('payment_key_claims') or {}).get('extra') or {}).get('payment_ref')) or '')
    paid_like = obj.get('success') is True and obj.get('pending') is False

    if not ref.startswith('pep-') or not ref[4:].isdigit():
        _record_webhook(obj, 'ignored', ref=ref, note='reference is not ours')
        db.session.commit()
        return jsonify(ok=True, ignored=True)

    # قفل الصف (على PostgreSQL) عشان webhook مكرر متزامن ميفعّلش الاشتراك مرتين
    pay = db.session.get(Payment, int(ref[4:]), with_for_update=True)
    if not pay:
        outcome = 'no_payment' if paid_like else 'ignored'
        ev = _record_webhook(obj, outcome, ref=ref, note='no matching Payment row')
        db.session.commit()
        if ev.needs_attention:
            _alert_admin('Payment received but no matching record',
                         f'Paymob reported a successful transaction {ev.txn_id} for reference {ref}, '
                         f'but there is no such Payment row. Amount: {ev.amount_cents} {ev.currency}.')
        return jsonify(ok=True, ignored=True)

    txn_id = str(obj.get('id') or '')

    if obj.get('is_refunded') or obj.get('is_voided'):
        ev = _record_webhook(obj, 'refunded', ref=ref, pay=pay, note='refund/void reported; subscription NOT changed automatically')
        db.session.commit()
        _alert_admin('Refund or void reported by Paymob',
                     f'Transaction {txn_id} for payment #{pay.id} (user #{pay.user_id}) was refunded/voided. '
                     'Review the user subscription manually.')
        return jsonify(ok=True)

    if pay.status == 'paid':
        if paid_like and txn_id and txn_id != (pay.provider_txn_id or txn_id):
            # عملية ناجحة تانية على طلب اتدفع قبل كده = العميل اتخصم مرتين
            _record_webhook(obj, 'double_charge', ref=ref, pay=pay,
                            note=f'already paid by txn {pay.provider_txn_id}; second successful txn {txn_id}')
            db.session.commit()
            _alert_admin('Possible double charge',
                         f'Payment #{pay.id} (user #{pay.user_id}) is already paid (txn {pay.provider_txn_id}) '
                         f'but Paymob reported another successful transaction {txn_id}. Consider a refund.')
            return jsonify(ok=True, flagged=True)
        _record_webhook(obj, 'duplicate', ref=ref, pay=pay)
        db.session.commit()
        return jsonify(ok=True, duplicate=True)

    signed_order = str((obj.get('order') or {}).get('id') or '')
    if pay.provider_order_id and signed_order != pay.provider_order_id:
        # الـ reference مش موقّع، لكن order.id موقّع: لو مش هو اللي اتفتح لده الطلب يبقى الـ payload اتنقل لطلب تاني
        _record_webhook(obj, 'order_mismatch', ref=ref, pay=pay,
                        note=f'expected order {pay.provider_order_id}, got {signed_order}')
        db.session.commit()
        _alert_admin('Webhook order mismatch',
                     f'Payment #{pay.id}: webhook carries Paymob order {signed_order} but checkout created order '
                     f'{pay.provider_order_id}. Payment was NOT activated; possible forged reference.')
        return jsonify(ok=True, flagged=True)

    if paid_like:
        if obj.get('currency') != 'EGP' or int(obj.get('amount_cents') or 0) != pay.amount_egp * 100:
            ev = _record_webhook(obj, 'amount_mismatch', ref=ref, pay=pay,
                                 note=f'expected {pay.amount_egp * 100} EGP cents, got {obj.get("amount_cents")} {obj.get("currency")}')
            db.session.commit()
            _alert_admin('Payment amount mismatch',
                         f'Transaction {txn_id} for payment #{pay.id}: expected {pay.amount_egp * 100} cents EGP, '
                         f'got {obj.get("amount_cents")} {obj.get("currency")}. Payment was NOT activated.')
            return jsonify(ok=True, flagged=True)
        pay_id = pay.id
        try:
            pay.status = 'paid'
            pay.provider_txn_id = txn_id or None
            pay.provider_order_id = pay.provider_order_id or signed_order or None
            pay.paid_at = datetime.utcnow()
            _apply_payment(pay)
            u = db.session.get(User, pay.user_id)
            activated = pay.kind != 'subscription' or bool(u and u.is_paid)
            ev = _record_webhook(obj, 'applied' if activated else 'not_applied', ref=ref, pay=pay,
                                 note='' if activated else 'paid but subscription is not active after applying')
            db.session.commit()
        except IntegrityError:
            # نفس txn_id مستخدم في Payment تانية: تكرار/تلاعب. 200 عشان Paymob ماتعيدش للأبد.
            db.session.rollback()
            ev = _record_webhook(obj, 'duplicate_txn', ref=ref, note=f'txn {txn_id} already used by another payment')
            ev.payment_id = pay_id
            db.session.commit()
            _alert_admin('Transaction id already used',
                         f'Webhook for payment #{pay_id} carries txn {txn_id}, which belongs to another payment. '
                         'Payment was NOT activated. Check Paymob for the real transaction.')
            return jsonify(ok=True, flagged=True)
        except Exception as exc:
            db.session.rollback()
            app.logger.exception('Applying Paymob payment #%s failed', pay_id)
            ev = _record_webhook(obj, 'apply_error', ref=ref, note=f'{type(exc).__name__}: {exc}')
            ev.payment_id = pay_id
            db.session.commit()
            _alert_admin('Failed to apply a successful payment',
                         f'Transaction {txn_id} for payment #{pay_id} succeeded at Paymob but applying it raised '
                         f'{type(exc).__name__}. Paymob will retry; check the logs.')
            return jsonify(ok=False), 500   # 500 => Paymob بيعيد المحاولة
        if not activated:
            _alert_admin('Paid but subscription not active',
                         f'Payment #{pay.id} (user #{pay.user_id}) is marked paid but the subscription is not active.')
        return jsonify(ok=True)

    if obj.get('success') is False and obj.get('pending') is False:
        pay.status = 'failed'
        _record_webhook(obj, 'failed', ref=ref, pay=pay)
    else:
        _record_webhook(obj, 'pending', ref=ref, pay=pay)
    db.session.commit()
    return jsonify(ok=True)



def payment_anomalies():
    """كل اللي محتاج مراجعة: أحداث webhook مش محلولة، ودفعات اتقبلت من غير تفعيل، وعمليات معلّقة."""
    now = datetime.utcnow()
    events = (WebhookEvent.query.filter_by(needs_attention=True, resolved=False)
              .order_by(WebhookEvent.id.desc()).limit(100).all())
    not_activated = []
    recent_paid = Payment.query.filter(Payment.status == 'paid', Payment.kind == 'subscription',
                                       Payment.provider == 'paymob',
                                       Payment.paid_at >= now - timedelta(days=7)).all()
    for p in recent_paid:
        u = db.session.get(User, p.user_id)
        if not u or not u.subscription_end or (p.paid_at and u.subscription_end < p.paid_at):
            not_activated.append((p, u))
    stale_pending = Payment.query.filter(Payment.status == 'pending', Payment.provider == 'paymob',
                                         Payment.created_at < now - timedelta(hours=1),
                                         Payment.created_at > now - timedelta(days=7)).order_by(Payment.id.desc()).all()
    return events, not_activated, stale_pending



@app.route('/admin/payments', endpoint='admin_payments')
@admin_required
def admin_payments():
    events, not_activated, stale_pending = payment_anomalies()
    recent = WebhookEvent.query.order_by(WebhookEvent.id.desc()).limit(50).all()
    return render_template('admin_payments.html', events=events, not_activated=not_activated,
                           stale_pending=stale_pending, recent=recent)



@app.route('/admin/payments/resolve/<int:event_id>', methods=['POST'], endpoint='admin_resolve_webhook')
@admin_required
def admin_resolve_webhook(event_id):
    ev = WebhookEvent.query.get_or_404(event_id)
    ev.resolved = True
    db.session.commit()
    flash('Marked as resolved.', 'success')
    return redirect(url_for('admin_payments'))



@app.route('/payment/return', endpoint='payment_return')
def payment_return():
    if current_user.is_authenticated and current_user.is_paid:
        flash('تم تفعيل اشتراكك. شكرًا لثقتك!', 'success')
    else:
        flash('استلمنا عملية الدفع، والتفعيل بيتم تلقائيًا خلال دقائق. لو اتأخر راسلنا على physioexpert8@gmail.com', 'info')
    return redirect(url_for('home') if current_user.is_authenticated else url_for('login'))



@app.route('/admin/add-extra-print/<int:user_id>', methods=['POST'], endpoint='admin_add_extra_print')
@admin_required
def admin_add_extra_print(user_id):
    """بعد ما المشترك يدفع 50 جنيه (إنستا باي) ويراسلنا: نضيف له طباعة إضافية واحدة."""
    u = User.query.get_or_404(user_id)
    u.extra_prints = (u.extra_prints or 0) + 1
    db.session.add(Payment(user_id=u.id, kind='extra_print', amount_egp=EXTRA_PRINT_EGP,
                           status='paid', provider='instapay', paid_at=datetime.utcnow()))
    db.session.commit()
    flash(f'+1 extra print for {u.email} (balance: {u.extra_prints})', 'success')
    return redirect(url_for('admin_dashboard'))



@app.route('/admin/toggle-student/<int:user_id>', methods=['POST'], endpoint='admin_toggle_student')
@admin_required
def admin_toggle_student(user_id):
    u = User.query.get_or_404(user_id)
    u.is_student = not bool(u.is_student)
    db.session.commit()
    flash(f'{u.email}: student discount {"ON (100 EGP)" if u.is_student else "OFF (150 EGP)"}', 'success' if u.is_student else 'info')
    return redirect(url_for('admin_dashboard'))



@app.route('/subscription')
def subscription_expired():
    return render_template('subscribe.html', payments_enabled=paymob.configured())
