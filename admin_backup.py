"""تنزيل نسخة كاملة من بيانات الموقع من لوحة الأدمن (ZIP فيه CSV لكل جدول + الصور)."""
import csv
import io
import tempfile
import zipfile
from datetime import date, datetime
from types import SimpleNamespace

from flask import flash, redirect, request, send_file, url_for
from sqlalchemy import LargeBinary

import storage
from core import app, db
from admin_activity import owner_required

IMAGE_TABLES = ('electrode_image', 'exercise_image')
SECRET_COLUMNS = {('user', 'password')}
_EXT = {'image/webp': 'webp', 'image/png': 'png', 'image/jpeg': 'jpg'}


def _cell(v):
    if v is None:
        return ''
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def build_export_zip(include_password_hashes=False):
    """بيرجّع (ملف مؤقت جاهز للقراءة، قاموس عدد الصفوف). مفيش حاجة بتتحمّل كلها في الذاكرة."""
    tmp = tempfile.TemporaryFile()
    counts, notes = {}, []
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
        for table in db.metadata.sorted_tables:
            skip_cols = {c.name for c in table.columns if isinstance(c.type, LargeBinary)}
            if not include_password_hashes:
                skip_cols |= {c for (t, c) in SECRET_COLUMNS if t == table.name}
            cols = [c.name for c in table.columns if c.name not in skip_cols]
            is_img = table.name in IMAGE_TABLES
            header = cols + (['file'] if is_img else [])
            n = 0
            paths = {}
            if is_img:      # الصور الأول (ZIP مينفعش نكتب فيه ملف تاني وملف CSV مفتوح)
                for row in db.session.execute(table.select()).mappings():
                    try:
                        blob = storage.load(SimpleNamespace(storage_key=row.get('storage_key'), data=row.get('data'), mime=row.get('mime')))
                        if blob:
                            path = f"images/{table.name}/{row['id']}.{_EXT.get(row.get('mime'), 'bin')}"
                            z.writestr(path, blob)
                            paths[row['id']] = path
                    except Exception:
                        app.logger.exception("Export: image %s/%s could not be read", table.name, row.get('id'))
                        notes.append(f"{table.name} #{row.get('id')}: image file missing")
            with z.open(f'tables/{table.name}.csv', 'w') as raw:
                out = io.TextIOWrapper(raw, encoding='utf-8-sig', newline='')   # utf-8-sig عشان Excel يقرا العربي
                w = csv.writer(out)
                w.writerow(header)
                result = db.session.execute(table.select()).mappings()
                for row in result:
                    line = [_cell(row[c]) for c in cols]
                    if is_img:
                        line.append(paths.get(row['id'], ''))
                    w.writerow(line)
                    n += 1
                out.flush()
                out.detach()
            counts[table.name] = n
        lines = [f"PhysioExpert Pro - data export - {datetime.utcnow():%Y-%m-%d %H:%M} UTC", "",
                 "tables/*.csv : one file per table (open with Excel, UTF-8).",
                 "images/      : exercise and electrode images, referenced from the 'file' column.",
                 f"password hashes included: {'YES - keep this file private' if include_password_hashes else 'NO (users cannot be restored with their old passwords)'}",
                 "", "NOTE: this is a readable export, not a database dump. For a full restore use scripts/backup_db.py (pg_dump).",
                 "This file contains customer data (emails, payments). Do not share it or upload it anywhere public.", "", "Rows per table:"]
        lines += [f"  {t}: {c}" for t, c in counts.items()]
        if notes:
            lines += ["", "Problems:"] + [f"  {x}" for x in notes]
        z.writestr('README.txt', "\n".join(lines))
    tmp.seek(0)
    return tmp, counts


@app.route('/admin/backup/download', methods=['POST'], endpoint='admin_backup_download')
@owner_required
def admin_backup_download():
    include = bool(request.form.get('include_hashes'))
    try:
        tmp, counts = build_export_zip(include)
    except Exception:
        app.logger.exception("Full export failed")
        flash('Could not build the export.', 'danger')
        return redirect(url_for('admin_dashboard'))
    app.logger.info("Admin full export downloaded (password hashes: %s, tables: %d)", include, len(counts))
    return send_file(tmp, mimetype='application/zip', as_attachment=True,
                     download_name=f"physioexpert_full_export_{datetime.now():%Y-%m-%d_%H%M}.zip")
