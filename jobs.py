"""مهام دورية: تنبيه تجديد الاشتراك (قبل الانتهاء بأسبوع) + التقرير الأسبوعي للأدمن.

مفيش scheduler جوه التطبيق (Render المجاني بينام): بنشغّلها من cron خارجي مجاني (cron-job.org مثلًا)
بيفتح مرة في اليوم الرابط  /internal/cron/daily?token=<CRON_TOKEN>.
المهام idempotent: لو الرابط اتفتح أكتر من مرة، مفيش أي رسالة بتتبعت مرتين.
"""
import hmac
import os
from datetime import datetime, timedelta

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from sqlalchemy import func, or_

import paymob
from auth import mail_configured, send_email
from billing import subscription_price
from clinical_rules import _norm_name
from core import app, db, limiter
from models import ElectrodeImage, Protocol, SearchLog, SearchMiss, SiteSetting, User, admin_required

REMIND_DAYS = 7              # التنبيه بيتبعت لما يفضل على انتهاء الاشتراك 7 أيام أو أقل
REPORT_EVERY_DAYS = 7
REPORT_KEY = 'weekly_report_sent'
MAX_REMINDERS_PER_RUN = 200  # حماية من حد إرسال الإيميل (باقي المستخدمين بيتبعتلهم في التشغيل الجاي)


def site_base():
    """رابط الموقع للإيميلات: SITE_URL، وإلا الرابط الحالي لو جوه request."""
    site = (os.environ.get('SITE_URL') or '').strip().rstrip('/')
    if site:
        return site
    try:
        return request.url_root.rstrip('/')
    except RuntimeError:
        return ''


def admin_recipient():
    to = (os.environ.get('ADMIN_ALERT_EMAIL') or os.environ.get('ADMIN_EMAIL') or '').strip()
    if to:
        return to
    u = User.query.filter(User.is_admin.is_(True)).order_by(User.id).first()
    return u.email if u else ''


# ---------------------------------------------------------------- تنبيه التجديد
def renewal_candidates(now=None, days=REMIND_DAYS):
    now = now or datetime.utcnow()
    return (User.query
            .filter(or_(User.is_admin.is_(None), User.is_admin.is_(False)))
            .filter(User.subscription_end.isnot(None), User.subscription_end > now,
                    User.subscription_end <= now + timedelta(days=days))
            .filter(or_(User.renewal_reminded_for.is_(None), User.renewal_reminded_for != User.subscription_end))
            .order_by(User.subscription_end).all())


def renewal_email(user, base, now=None):
    now = now or datetime.utcnow()
    left = max(int((user.subscription_end - now).total_seconds() // 86400) + 1, 1)
    price = subscription_price(bool(user.is_student))
    when = user.subscription_end.strftime('%Y-%m-%d')
    link = f'{base}/subscription' if base else '/subscription'
    subject = f'اشتراكك في Physio Expert Pro بينتهي خلال {left} يوم'
    body = (f'أهلًا،\n\n'
            f'اشتراكك في Physio Expert Pro هينتهي يوم {when} (فاضل {left} يوم).\n'
            f'عشان تفضل بروتوكولاتك وتمارينك وصور الإلكترود متاحة من غير انقطاع، جدّد من هنا:\n{link}\n\n'
            f'سعر التجديد: {price} جنيه / شهر. والتجديد بيتضاف على المدة المتبقية، فمش هتخسر أي يوم.\n\n'
            f'لو عندك أي استفسار رد على الإيميل ده أو راسلنا على physioexpert8@gmail.com\n\n'
            f'Physio Expert Pro')
    return subject, body


def send_renewal_reminders(now=None, send=None, limit=MAX_REMINDERS_PER_RUN):
    """بيبعت لكل مشترك قرّب اشتراكه على الانتهاء، مرة واحدة لكل دورة. بيرجّع ملخص."""
    now = now or datetime.utcnow()
    send = send or send_email
    if send is send_email and not mail_configured():
        return {'sent': 0, 'failed': 0, 'error': 'mail not configured'}
    base = site_base()
    sent = failed = 0
    for u in renewal_candidates(now)[:limit]:
        subject, body = renewal_email(u, base, now)
        try:
            send(subject, [u.email], body)
        except Exception:
            failed += 1
            app.logger.exception('renewal reminder failed for user #%s', u.id)
            continue
        u.renewal_reminded_for = u.subscription_end
        db.session.commit()
        sent += 1
    return {'sent': sent, 'failed': failed}


# ---------------------------------------------------------------- التقرير الأسبوعي
def weekly_report_data(now=None):
    now = now or datetime.utcnow()
    since = now - timedelta(days=REPORT_EVERY_DAYS)
    not_admin = or_(User.is_admin.is_(None), User.is_admin.is_(False))
    d = {'now': now, 'since': since}
    d['users_total'] = User.query.filter(not_admin).count()
    new_users = User.query.filter(not_admin, User.created_at >= since).order_by(User.created_at.desc()).all()
    d['new_users'] = len(new_users)
    d['new_user_emails'] = [u.email for u in new_users[:25]]
    d['new_paid'] = User.query.filter(not_admin, User.subscribed_at >= since).count()
    d['paid_now'] = User.query.filter(not_admin, User.subscription_end > now).count()
    d['expiring'] = User.query.filter(not_admin, User.subscription_end > now,
                                      User.subscription_end <= now + timedelta(days=REMIND_DAYS)).count()
    d['expired_this_week'] = User.query.filter(not_admin, User.subscription_end > since, User.subscription_end <= now).count()
    d['searches'] = db.session.query(func.count(SearchLog.id)).filter(SearchLog.created_at >= since).scalar() or 0
    d['misses'] = db.session.query(func.count(SearchMiss.id)).filter(SearchMiss.created_at >= since).scalar() or 0
    d['top_misses'] = [(q, n) for q, n in (db.session.query(SearchMiss.query, func.count(SearchMiss.id))
                       .filter(SearchMiss.created_at >= since).group_by(SearchMiss.query)
                       .order_by(func.count(SearchMiss.id).desc(), SearchMiss.query).limit(15).all())]
    # حالات (بروتوكولات) من غير صور إلكترود
    have = {k for (k,) in db.session.query(ElectrodeImage.condition_key).distinct().all()}
    names = sorted({n.strip() for (n,) in db.session.query(Protocol.disease_name).all() if n and n.strip()}, key=str.lower)
    d['no_electrode'] = [n for n in names if _norm_name(n) not in have]
    d['conditions_total'] = len(names)
    # تمارين من غير صور (ممكن تفشل/تتقل: بنسيبها اختيارية)
    try:
        from images import _coverage_catalog
        cat = _coverage_catalog()
        d['exercises_total'] = len(cat)
        d['no_exercise_img'] = [c['label'] for c in cat if not c['n']]
    except Exception:
        app.logger.exception('weekly report: exercise coverage failed')
        d['exercises_total'] = None
        d['no_exercise_img'] = []
    return d


def format_weekly_report(d):
    f = lambda t: t.strftime('%Y-%m-%d')
    L = [f'تقرير Physio Expert Pro الأسبوعي ({f(d["since"])} → {f(d["now"])})', '',
         '== الإيراد والمشتركين ==',
         f'مستخدمين جدد: {d["new_users"]}',
         f'اشتراكات مدفوعة جديدة: {d["new_paid"]}',
         f'مشتركين نشطين دلوقتي: {d["paid_now"]} (من {d["users_total"]} مستخدم)',
         f'اشتراكات هتنتهي خلال {REMIND_DAYS} أيام: {d["expiring"]}',
         f'اشتراكات انتهت الأسبوع ده: {d["expired_this_week"]}']
    if d['new_user_emails']:
        L += ['', 'أحدث المسجلين:'] + [f'  - {e}' for e in d['new_user_emails']]
    L += ['', '== البحث ==', f'عدد البحثات: {d["searches"]}',
          f'بحثات من غير نتيجة: {d["misses"]}']
    if d['top_misses']:
        L += ['أكتر البحثات اللي مالقتش نتيجة (دي المحتوى الجاي):'] + [f'  - {q} ({n})' for q, n in d['top_misses']]
    L += ['', '== حالات من غير صور ==']
    ne = d['no_electrode']
    L.append(f'حالات من غير صور إلكترود: {len(ne)} من {d["conditions_total"]}')
    L += [f'  - {n}' for n in ne[:25]] + ([f'  ... و{len(ne) - 25} كمان'] if len(ne) > 25 else [])
    if d['exercises_total'] is not None:
        nx = d['no_exercise_img']
        L.append(f'تمارين من غير صور: {len(nx)} من {d["exercises_total"]}')
        L += [f'  - {n}' for n in nx[:25]] + ([f'  ... و{len(nx) - 25} كمان'] if len(nx) > 25 else [])
    base = site_base()
    if base:
        L += ['', f'لوحة الإدارة: {base}/admin', f'البحثات الناقصة: {base}/admin/missed-searches']
    return 'Physio Expert Pro - تقرير أسبوعي', '\n'.join(L)


def _last_report():
    row = db.session.get(SiteSetting, REPORT_KEY)
    try:
        return datetime.fromisoformat(row.value) if row and row.value else None
    except ValueError:
        return None


def send_weekly_report(now=None, send=None, force=False):
    now = now or datetime.utcnow()
    send = send or send_email
    last = _last_report()
    if not force and last and now - last < timedelta(days=REPORT_EVERY_DAYS - 0.5):
        return {'sent': False, 'skipped': 'already sent', 'last': last.isoformat()}
    if send is send_email and not mail_configured():
        return {'sent': False, 'error': 'mail not configured'}
    to = admin_recipient()
    if not to:
        return {'sent': False, 'error': 'no admin email (set ADMIN_ALERT_EMAIL)'}
    subject, body = format_weekly_report(weekly_report_data(now))
    try:
        send(subject, [to], body)
    except Exception as exc:
        app.logger.exception('weekly report failed')
        return {'sent': False, 'error': f'{type(exc).__name__}'}
    row = db.session.get(SiteSetting, REPORT_KEY) or SiteSetting(key=REPORT_KEY, value='')
    row.value = now.isoformat()
    db.session.add(row)
    db.session.commit()
    return {'sent': True, 'to': to}


def run_daily(now=None):
    out = {}
    for name, fn in (('renewals', send_renewal_reminders), ('weekly', send_weekly_report)):
        try:
            out[name] = fn(now=now)
        except Exception as exc:
            db.session.rollback()
            app.logger.exception('cron job %s failed', name)
            out[name] = {'error': type(exc).__name__}
    return out


# ---------------------------------------------------------------- routes
@app.route('/internal/cron/daily', methods=['GET'], endpoint='cron_daily')
@limiter.limit('60/hour')
def cron_daily():
    expected = (os.environ.get('CRON_TOKEN') or '').strip()
    if len(expected) < 16:                 # مش متظبط (أو ضعيف): الرابط مش موجود أصلًا
        abort(404)
    supplied = request.headers.get('X-Cron-Token') or request.args.get('token') or ''
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        abort(404)
    resp = jsonify(ok=True, **run_daily())
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/admin/jobs', endpoint='admin_jobs')
@admin_required
def admin_jobs():
    now = datetime.utcnow()
    try:
        _s, report = format_weekly_report(weekly_report_data(now))
    except Exception as exc:
        app.logger.exception('report preview failed')
        report = f'تعذر بناء التقرير: {type(exc).__name__}'
    cands = renewal_candidates(now)
    return render_template('admin_jobs.html', report=report, last=_last_report(), candidates=cands[:50], n_candidates=len(cands),
                           mail_ok=mail_configured(), cron_ok=len((os.environ.get('CRON_TOKEN') or '').strip()) >= 16,
                           recipient=admin_recipient(), site=site_base())


@app.route('/admin/jobs/run', methods=['POST'], endpoint='admin_jobs_run')
@admin_required
def admin_jobs_run():
    job = request.form.get('job')
    if job == 'renewals':
        r = send_renewal_reminders()
        flash(f'تنبيهات التجديد: اتبعت {r.get("sent", 0)}، فشل {r.get("failed", 0)}' + (f' ({r["error"]})' if r.get('error') else ''),
              'danger' if r.get('error') or r.get('failed') else 'success')
    elif job == 'weekly':
        r = send_weekly_report(force=True)
        flash('التقرير اتبعت على ' + r['to'] if r.get('sent') else 'ماتبعتش: ' + str(r.get('error') or r.get('skipped')),
              'success' if r.get('sent') else 'danger')
    else:
        abort(400)
    return redirect(url_for('admin_jobs'))
