"""مفضلة المستخدم وسجل بحثاته (لكل مستخدم لوحده)."""
from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from clinical_rules import _norm_name
from core import app, db
from models import Favorite, SearchLog

MAX_FAVORITES = 300


def favorite_names(user_id, limit=None):
    q = Favorite.query.filter_by(user_id=user_id).order_by(Favorite.created_at.desc(), Favorite.id.desc())
    return [f.name for f in (q.limit(limit) if limit else q).all()]


def is_favorite(user_id, name):
    key = _norm_name(name or '')
    return bool(key) and Favorite.query.filter_by(user_id=user_id, key=key).first() is not None


def recent_searches(user_id, limit=10, found_only=False):
    """آخر بحثات المستخدم من غير تكرار: [(query, found, when)]."""
    q = db.session.query(SearchLog.query, SearchLog.found, SearchLog.created_at, SearchLog.matched)
    q = q.filter(SearchLog.user_id == user_id, or_(SearchLog.user_hidden.is_(None), SearchLog.user_hidden.is_(False)))
    if found_only:
        q = q.filter(SearchLog.found.is_(True))
    seen, out = set(), []
    for text, found, when, matched in q.order_by(SearchLog.created_at.desc(), SearchLog.id.desc()).limit(300).all():
        k = (text or '').strip().lower()
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(dict(query=text, found=bool(found), when=when, matched=matched))
        if len(out) >= limit:
            break
    return out


@app.route('/favorites/toggle', methods=['POST'], endpoint='favorite_toggle')
@login_required
def favorite_toggle():
    name = ' '.join((request.form.get('name') or '').split())[:200]
    key = _norm_name(name)
    if not key:
        abort(400)
    wants_json = request.headers.get('X-Requested-With') == 'fetch'
    row = Favorite.query.filter_by(user_id=current_user.id, key=key).first()
    if row:
        db.session.delete(row)
        state = False
    else:
        if Favorite.query.filter_by(user_id=current_user.id).count() >= MAX_FAVORITES:
            if wants_json:
                return jsonify(ok=False, error='limit'), 400
            flash('وصلت للحد الأقصى من المفضلة. امسح شوية الأول.', 'warning')
            return redirect(url_for('my_library'))
        db.session.add(Favorite(user_id=current_user.id, key=key, name=name))
        state = True
    try:
        db.session.commit()
    except IntegrityError:           # ضغطتين في نفس اللحظة
        db.session.rollback()
        state = True
    if wants_json:
        return jsonify(ok=True, favorite=state)
    return redirect(url_for('home', disease=name))


@app.route('/my-library', endpoint='my_library')
@login_required
def my_library():
    return render_template('my_library.html', favorites=favorite_names(current_user.id),
                           history=recent_searches(current_user.id, limit=40))


@app.route('/my-library/clear-history', methods=['POST'], endpoint='clear_search_history')
@login_required
def clear_search_history():
    db.session.query(SearchLog).filter_by(user_id=current_user.id).update({'user_hidden': True}, synchronize_session=False)
    db.session.commit()
    flash('اتمسح سجل البحث.', 'success')
    return redirect(url_for('my_library'))
