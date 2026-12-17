"""استعادة كاملة من ملف التصدير (ZIP) اللي بينزل من لوحة الأدمن.

الأمان: معاينة أولًا (من غير أي تغيير)، والتنفيذ بيحتاج كتابة كلمة RESTORE، وبيتم كله في transaction واحدة
(لو أي خطأ: مفيش أي تغيير). بنستبدل بس الجداول الموجودة في الملف. الملف لازم يكون فيه كلمات السر المشفّرة.
"""
import csv
import io
import zipfile
from datetime import date, datetime
from decimal import Decimal

from flask import flash, redirect, render_template, request, url_for
from sqlalchemy import LargeBinary, text

from core import app, db
from admin_activity import owner_required

RESTORE_WORD = 'RESTORE'
MAX_TOTAL = 400 * 1024 * 1024
IMAGE_TABLES = ('electrode_image', 'exercise_image')
BATCH = 400
csv.field_size_limit(20 * 1024 * 1024)


def _convert(col, raw):
    """قيمة نصية من CSV -> نوع العمود الصح."""
    if raw is None:
        return None
    if raw == '':
        try:
            is_text = issubclass(col.type.python_type, str)
        except NotImplementedError:
            is_text = False
        return '' if (is_text and not col.nullable) else None
    try:
        py = col.type.python_type
    except NotImplementedError:
        return raw
    if py is bool:
        return raw.strip().lower() in ('true', '1', 't', 'yes')
    if py is int:
        return int(raw)
    if py is float:
        return float(raw)
    if py is Decimal:
        return Decimal(raw)
    if py is datetime:
        return datetime.fromisoformat(raw)
    if py is date:
        return date.fromisoformat(raw)
    return raw


def _safe_members(zf):
    names = {i.filename: i for i in zf.infolist() if not i.is_dir()}
    if sum(i.file_size for i in names.values()) > MAX_TOTAL:
        raise ValueError('The ZIP is too large (limit 400 MB uncompressed).')
    return names


def plan_restore(zf):
    """بيفحص الملف ويرجّع (tables_to_restore, report_rows, problems)."""
    members = _safe_members(zf)
    tables = {t.name: t for t in db.metadata.sorted_tables}
    todo, rows, problems = [], [], []
    for name in sorted(members):
        if not (name.startswith('tables/') and name.endswith('.csv')):
            continue
        tname = name[len('tables/'):-4]
        if tname not in tables:
            rows.append(dict(table=tname, in_file=0, now=None, note='unknown table - skipped'))
            continue
        table = tables[tname]
        with zf.open(name) as fh:
            rdr = csv.reader(io.TextIOWrapper(fh, encoding='utf-8-sig', newline=''))
            header = next(rdr, [])
            count = sum(1 for _ in rdr)
        known = {c.name for c in table.columns}
        extra = [h for h in header if h not in known and h != 'file']
        if extra:
            problems.append(f'{tname}: unknown columns {extra}')
        if tname == 'user' and 'password' not in header:
            problems.append('user: the file has no password hashes. Export again with "include password hashes" ticked - '
                            'otherwise nobody (including you) could log in after the restore.')
        now = db.session.execute(text(f'SELECT COUNT(*) FROM "{tname}"')).scalar()
        rows.append(dict(table=tname, in_file=count, now=now, note=''))
        todo.append(tname)
    if not todo:
        problems.append('No tables/*.csv files found - is this a PhysioExpert export?')
    return todo, rows, problems


def _reset_sequence(table):
    pk = list(table.primary_key.columns)
    if db.engine.dialect.name != 'postgresql' or len(pk) != 1 or pk[0].name != 'id':
        return
    db.session.execute(text(
        f"SELECT setval(pg_get_serial_sequence('\"{table.name}\"', 'id'), COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 1), "
        f"(SELECT MAX(id) FROM \"{table.name}\") IS NOT NULL)"))


def apply_restore(zf, todo):
    """استبدال محتوى الجداول بالملف. من غير commit: اللي بيستدعي هو اللي يعمل commit/rollback."""
    members = _safe_members(zf)
    tables = {t.name: t for t in db.metadata.sorted_tables}
    ordered = [t for t in db.metadata.sorted_tables if t.name in todo]
    for table in reversed(ordered):
        db.session.execute(table.delete())
    for table in ordered:
        cols = {c.name: c for c in table.columns}
        bin_cols = [c.name for c in table.columns if isinstance(c.type, LargeBinary)]
        with zf.open(f'tables/{table.name}.csv') as fh:
            rdr = csv.DictReader(io.TextIOWrapper(fh, encoding='utf-8-sig', newline=''))
            batch = []
            for rec in rdr:
                values = {k: _convert(cols[k], v) for k, v in rec.items() if k in cols}
                if table.name in IMAGE_TABLES:
                    path = rec.get('file') or ''
                    blob = zf.read(path) if path in members else b''
                    for b in bin_cols:
                        values[b] = blob
                    if 'storage_key' in cols:
                        values['storage_key'] = None          # الصورة هترجع تتخزن في القاعدة نفسها
                else:
                    for b in bin_cols:
                        values[b] = b''
                batch.append(values)
                if len(batch) >= BATCH:
                    db.session.execute(table.insert(), batch)
                    batch = []
            if batch:
                db.session.execute(table.insert(), batch)
        _reset_sequence(table)
    return len(ordered)


@app.route('/admin/restore', methods=['GET', 'POST'], endpoint='admin_restore')
@owner_required
def admin_restore():
    if request.method == 'GET':
        return render_template('admin_restore.html', rows=None, problems=[], applied=False, word=RESTORE_WORD)
    up = request.files.get('archive')
    if not up or not up.filename or not up.filename.lower().endswith('.zip'):
        flash('Choose the export .zip file.', 'danger')
        return redirect(url_for('admin_restore'))
    try:
        zf = zipfile.ZipFile(up.stream)
        todo, rows, problems = plan_restore(zf)
    except (zipfile.BadZipFile, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else 'This is not a valid ZIP file.', 'danger')
        return redirect(url_for('admin_restore'))
    confirmed = (request.form.get('confirm') or '').strip() == RESTORE_WORD
    if not confirmed or problems:
        if confirmed and problems:
            flash('Fix the problems below first - nothing was changed.', 'danger')
        else:
            flash('Preview only - nothing was changed. Type RESTORE and upload again to apply.', 'info')
        return render_template('admin_restore.html', rows=rows, problems=problems, applied=False, word=RESTORE_WORD)
    try:
        n = apply_restore(zf, todo)
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception('Restore failed - rolled back')
        flash('Restore failed and was rolled back: nothing was changed. See the server log for details.', 'danger')
        return render_template('admin_restore.html', rows=rows, problems=['Restore failed (rolled back).'], applied=False, word=RESTORE_WORD)
    app.logger.warning('Admin restored %d tables from an export file', n)
    for r in rows:
        if r['note'] == '':
            r['now'] = r['in_file']
    flash(f'Restore completed: {n} tables replaced. You may need to log in again.', 'success')
    return render_template('admin_restore.html', rows=rows, problems=[], applied=True, word=RESTORE_WORD)
