"""نشاط المستخدمين (دخول، مدة، بحث، طباعة) + إدارة الأدمنز (للأدمن الرئيسي بس)."""
import os
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import abort, flash, redirect, render_template, request, session, url_for, jsonify
from flask_login import current_user
from sqlalchemy import func
from werkzeug.security import check_password_hash

from core import app, db
from models import PrintEvent, SearchLog, User, UserSession, admin_required

SESSION_GAP = timedelta(minutes=30)     # بعد كده تبدأ جلسة جديدة
TOUCH_EVERY = 60                        # ثانية: أقصى تكرار لكتابة النشاط في الداتابيز
ONLINE_WINDOW = timedelta(minutes=5)


# ───────────── تتبّع الجلسات ─────────────
@app.before_request
def track_activity():
    try:
        if request.endpoint in (None, 'static') or not current_user.is_authenticated:
            return
        now = time.time()
        sid, ts = session.get('_sid'), session.get('_sid_ts', 0)
        if sid and now - ts < TOUCH_EVERY:
            return
        utc = datetime.utcnow()
        row = db.session.get(UserSession, sid) if sid else None
        if row is not None and (row.user_id != current_user.id or utc - row.last_seen_at > SESSION_GAP):
            row = None
        if row is None:
            row = UserSession(user_id=current_user.id, started_at=utc, last_seen_at=utc)
            db.session.add(row)
        else:
            row.last_seen_at = utc
        db.session.commit()
        session['_sid'], session['_sid_ts'] = row.id, now
    except Exception as exc:
        db.session.rollback()
        app.logger.warning("activity tracking failed: %s", exc)


@app.route('/activity/ping', methods=['POST'], endpoint='activity_ping')
def activity_ping():
    """نبضة من الصفحة المفتوحة (الهوك فوق هو اللي بيسجّل النشاط)."""
    return ('', 204)


# ───────────── الأدمن الرئيسي ─────────────
def owner_user():
    """الأدمن الرئيسي: ADMIN_EMAIL لو متحدد، وإلا أقدم أدمن."""
    email = os.environ.get('ADMIN_EMAIL', '').strip().lower()
    if email:
        u = User.query.filter(func.lower(User.email) == email, User.is_admin.is_(True)).first()
        if u:
            return u
    return User.query.filter(User.is_admin.is_(True)).order_by(User.id).first()


def is_owner(user=None):
    user = user or current_user
    if not getattr(user, 'is_authenticated', False) or not user.is_admin:
        return False
    o = owner_user()
    return bool(o and o.id == user.id)


def owner_required(f):
    @wraps(f)
    @admin_required
    def wrapper(*a, **kw):
        if not is_owner():
            flash('الصفحة دي للأدمن الرئيسي بس.', 'danger')
            return redirect(url_for('admin_dashboard'))
        return f(*a, **kw)
    return wrapper


@app.context_processor
def inject_owner_flag():
    try:
        return {'is_owner': is_owner()}
    except Exception:
        return {'is_owner': False}


def fmt_dur(seconds):
    seconds = int(seconds or 0)
    if seconds < 60:
        return 'أقل من دقيقة' if seconds else '—'
    m = seconds // 60
    h, m = divmod(m, 60)
    return f'{h}س {m:02d}د' if h else f'{m}د'


app.jinja_env.filters['dur'] = fmt_dur


# ───────────── صفحات النشاط ─────────────
def _period():
    try:
        days = int(request.args.get('days', 7))
    except ValueError:
        days = 7
    return days if days in (1, 7, 30, 90) else 7


@app.route('/admin/activity', endpoint='admin_activity')
@admin_required
def admin_activity():
    days = _period()
    since = datetime.utcnow() - timedelta(days=days)
    q = (request.args.get('q') or '').strip().lower()
    stats = {}

    def row(uid):
        return stats.setdefault(uid, {'sessions': 0, 'seconds': 0, 'last': None, 'searches': 0, 'misses': 0, 'prints': 0})

    for s in UserSession.query.filter(UserSession.last_seen_at >= since).all():
        r = row(s.user_id)
        r['sessions'] += 1
        r['seconds'] += s.seconds
        if r['last'] is None or s.last_seen_at > r['last']:
            r['last'] = s.last_seen_at
    for uid, n, miss in (db.session.query(SearchLog.user_id, func.count(SearchLog.id),
                                          func.sum(db.case((SearchLog.found.is_(False), 1), else_=0)))
                         .filter(SearchLog.created_at >= since).group_by(SearchLog.user_id)):
        r = row(uid); r['searches'] = n; r['misses'] = int(miss or 0)
    for uid, n in (db.session.query(PrintEvent.user_id, func.count(PrintEvent.id))
                   .filter(PrintEvent.created_at >= since, PrintEvent.outcome == 'allowed')
                   .group_by(PrintEvent.user_id)):
        row(uid)['prints'] = n

    users = {u.id: u for u in User.query.filter(User.id.in_(list(stats) or [0])).all()} if stats else {}
    now = datetime.utcnow()
    rows = []
    for uid, r in stats.items():
        u = users.get(uid)
        if not u or (q and q not in (u.email or '').lower()):
            continue
        r.update(user=u, online=bool(r['last'] and now - r['last'] <= ONLINE_WINDOW))
        rows.append(r)
    rows.sort(key=lambda r: r['last'] or datetime.min, reverse=True)
    totals = {'users': len(rows), 'online': sum(1 for r in rows if r['online']),
              'searches': sum(r['searches'] for r in rows), 'prints': sum(r['prints'] for r in rows)}
    return render_template('admin_activity.html', rows=rows, days=days, q=q, totals=totals)


@app.route('/admin/activity/<int:user_id>', endpoint='admin_activity_user')
@admin_required
def admin_activity_user(user_id):
    u = db.session.get(User, user_id) or abort(404)
    days = _period()
    since = datetime.utcnow() - timedelta(days=days)
    sessions = (UserSession.query.filter(UserSession.user_id == u.id, UserSession.started_at >= since)
                .order_by(UserSession.started_at.desc()).limit(200).all())
    searches = (db.session.query(SearchLog).filter(SearchLog.user_id == u.id, SearchLog.created_at >= since)
                .order_by(SearchLog.created_at.desc()).limit(300).all())
    prints = (PrintEvent.query.filter(PrintEvent.user_id == u.id, PrintEvent.created_at >= since)
              .order_by(PrintEvent.created_at.desc()).limit(300).all())
    total = sum(s.seconds for s in sessions)
    return render_template('admin_activity_user.html', u=u, days=days, sessions=sessions,
                           searches=searches, prints=prints, total=total)


# ───────────── إدارة الأدمنز (للأدمن الرئيسي) ─────────────
@app.route('/admin/admins', endpoint='admin_admins')
@owner_required
def admin_admins():
    admins = User.query.filter(User.is_admin.is_(True)).order_by(User.id).all()
    return render_template('admin_admins.html', admins=admins, owner_id=owner_user().id)


def _confirm_owner_password():
    if not check_password_hash(current_user.password, request.form.get('owner_password', '')):
        flash('كلمة سرك غلط، مفيش تغيير اتعمل.', 'danger')
        return False
    return True


@app.route('/admin/admins/add', methods=['POST'], endpoint='admin_admins_add')
@owner_required
def admin_admins_add():
    if not _confirm_owner_password():
        return redirect(url_for('admin_admins'))
    email = (request.form.get('email') or '').strip().lower()
    u = User.query.filter(func.lower(User.email) == email).first()
    if not u:
        flash('مفيش مستخدم مسجّل بالإيميل ده. اطلب منه يسجّل حساب الأول.', 'warning')
    elif u.is_admin:
        flash('المستخدم ده أدمن فعلًا.', 'info')
    else:
        u.is_admin = True
        db.session.commit()
        app.logger.warning("admin granted to %s by %s", u.email, current_user.email)
        flash(f'تمت إضافة {u.email} كأدمن.', 'success')
    return redirect(url_for('admin_admins'))


@app.route('/admin/admins/<int:user_id>/remove', methods=['POST'], endpoint='admin_admins_remove')
@owner_required
def admin_admins_remove(user_id):
    if not _confirm_owner_password():
        return redirect(url_for('admin_admins'))
    u = db.session.get(User, user_id) or abort(404)
    if u.id == owner_user().id or u.id == current_user.id:
        flash('مينفعش تشيل الأدمن الرئيسي.', 'danger')
    elif u.is_admin:
        u.is_admin = False
        db.session.commit()
        app.logger.warning("admin revoked from %s by %s", u.email, current_user.email)
        flash(f'تم سحب صلاحية الأدمن من {u.email}.', 'success')
    return redirect(url_for('admin_admins'))
