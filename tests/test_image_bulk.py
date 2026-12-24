"""رفع ZIP جماعي لصور التمارين + المطابقة التلقائية مع أسماء التمارين."""
import io
import zipfile

from PIL import Image

from conftest import csrf_token, login
from image_match import aliases_for, clean_label_from_filename, same_exercise, split_aliases


def _jpg(color=(200, 30, 30)):
    b = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(b, "JPEG")
    return b.getvalue()


def _zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    b.seek(0)
    return b


def _admin(make_user, client):
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")


def test_matching_rules():
    assert same_exercise("Pelvic Tilt", "Pelvic Tilts")
    assert same_exercise("Bridge", "Bridging")
    assert same_exercise("Sit to Stand", "Sit-to-Stand Transfers")
    assert same_exercise("Agility Drills (Cone Drills)", "Agility Drills")
    assert not same_exercise("Knee Extension", "Passive Knee Extension")
    assert not same_exercise("Knee Flexion", "Knee Extension")
    assert not same_exercise("Squats", "Wall Squats")
    assert aliases_for("Lunges", ["Lunges (Forward/Reverse)", "Wall Squats"]) == ["Lunges (Forward/Reverse)"]


def test_filename_and_alias_helpers():
    assert clean_label_from_filename("folder/Knee Extension__2.JPG") == "Knee Extension"
    assert split_aliases("A (x, y) | B") == ["A (x, y)", "B"]
    assert split_aliases("A, B") == ["A", "B"]


def _protocol(ctx):
    html = ("<h4>Phase 1</h4><ul><li><b>Pelvic Tilts</b><span>x</span><i>10</i></li>"
            "<li><b>Agility Drills (e.g., Shuttle Runs, Cone Drills)</b><span>y</span><i>5</i></li></ul>")
    ctx.db.session.add(ctx.Protocol(disease_name="Bulk Test", keywords="bulk test", exercises_list=html))
    ctx.db.session.commit()


def test_preview_saves_nothing_then_apply_links_aliases(client, make_user, ctx):
    from models import ExerciseImage
    _admin(make_user, client)
    _protocol(ctx)
    tok = csrf_token(client)
    files = {"site images/pelvic tilt.jpg": _jpg(), "site images/agility drills.jpg": _jpg((5, 5, 200)), "readme.txt": b"x"}
    r = client.post("/admin/exercise-images/bulk", data={"csrf_token": tok, "preview": "1", "archive": (_zip(files), "x.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 200 and b"preview" in r.data
    assert ctx.db.session.query(ExerciseImage).count() == 0
    r = client.post("/admin/exercise-images/bulk", data={"csrf_token": tok, "archive": (_zip(files), "x.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 200
    rows = {x.exercise_label: x for x in ctx.db.session.query(ExerciseImage).all()}
    assert set(rows) == {"pelvic tilt", "agility drills"}
    assert "Pelvic Tilts" in rows["pelvic tilt"].aliases
    assert "Shuttle Runs, Cone Drills" in rows["agility drills"].aliases      # اسم فيه فاصلة يتحفظ كامل
    # رفع نفس الـ ZIP تاني ما يكرّرش الصور
    client.post("/admin/exercise-images/bulk", data={"csrf_token": tok, "archive": (_zip(files), "x.zip")}, content_type="multipart/form-data")
    assert ctx.db.session.query(ExerciseImage).count() == 2


def test_images_show_on_protocol_via_alias(client, make_user, ctx):
    from images import exercise_images_for
    _admin(make_user, client)
    _protocol(ctx)
    client.post("/admin/exercise-images/bulk", data={"csrf_token": csrf_token(client), "archive": (_zip({"pelvic tilt.jpg": _jpg()}), "x.zip")},
                content_type="multipart/form-data")
    prot = ctx.db.session.query(ctx.Protocol).filter_by(disease_name="Bulk Test").one()
    from core import app
    with app.test_request_context():
        assert "pelvic tilts" in exercise_images_for(prot)


def test_bulk_rejects_non_admin_and_bad_zip(client, make_user, ctx):
    make_user(); login(client)
    r = client.post("/admin/exercise-images/bulk", data={"csrf_token": csrf_token(client), "archive": (_zip({"a.jpg": _jpg()}), "x.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    from models import ExerciseImage
    assert ctx.db.session.query(ExerciseImage).count() == 0


def test_webp_passthrough_and_time_budget(client, make_user, ctx, monkeypatch):
    import images
    from models import ExerciseImage
    _admin(make_user, client)
    b = io.BytesIO(); Image.new("RGB", (80, 60), (1, 2, 3)).save(b, "WEBP"); w = b.getvalue()
    raw, mime = images.process_exercise_image(images._ZipMember("a.webp", w))
    assert raw == w and mime == "image/webp"                       # من غير إعادة ضغط
    monkeypatch.setattr(images, "BULK_TIME_BUDGET", -1)            # الميزانية خلصت: ما يعالجش أي ملف ويقول كده
    r = client.post("/admin/exercise-images/bulk", data={"csrf_token": csrf_token(client), "archive": (_zip({"x.webp": w}), "x.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 200 and b"upload the same ZIP again" in r.data
    assert ctx.db.session.query(ExerciseImage).count() == 0
    monkeypatch.setattr(images, "BULK_TIME_BUDGET", 70)
    client.post("/admin/exercise-images/bulk", data={"csrf_token": csrf_token(client), "archive": (_zip({"x.webp": w}), "x.zip")},
                content_type="multipart/form-data")
    assert ctx.db.session.query(ExerciseImage).count() == 1


def test_delete_upload_batch_by_day(A, ctx, client, make_user):
    from datetime import datetime, timedelta
    from conftest import csrf_token, login
    make_user(email='o@example.com', is_admin=True)
    old = datetime.utcnow() - timedelta(days=6)
    for i, when in enumerate([old, datetime.utcnow(), datetime.utcnow()]):
        A.db.session.add(A.ExerciseImage(exercise_key=f'k{i}', exercise_label=f'L{i}', mime='image/webp',
                                         data=b'x', size_kb=1, created_at=when))
    A.db.session.commit()
    login(client, 'o@example.com')
    t = csrf_token(client)
    day = datetime.utcnow().strftime('%Y-%m-%d')
    # without DELETE nothing happens
    client.post('/admin/exercise-images/delete-day', data={'csrf_token': t, 'day': day, 'confirm': 'no'})
    assert A.ExerciseImage.query.count() == 3
    client.post('/admin/exercise-images/delete-day', data={'csrf_token': t, 'day': day, 'confirm': 'DELETE'})
    left = A.ExerciseImage.query.all()
    assert [i.exercise_key for i in left] == ['k0']
    assert b'Delete an upload batch' in client.get('/admin/exercise-images').data


def test_reupload_skips_by_hash_without_reencoding(A, ctx, client, make_user, monkeypatch):
    import io, zipfile
    from PIL import Image
    from conftest import csrf_token, login
    make_user(email='o@example.com', is_admin=True)
    login(client, 'o@example.com')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for n in ('Alpha Move', 'Beta Move'):
            b = io.BytesIO(); Image.new('RGB', (40, 40), (n == 'Alpha Move' and 200 or 20, 50, 90)).save(b, 'PNG')
            z.writestr(f'{n}.png', b.getvalue())
    data = buf.getvalue()
    t = csrf_token(client)
    r = client.post('/admin/exercise-images/bulk', data={'csrf_token': t, 'archive': (io.BytesIO(data), 'a.zip')},
                    content_type='multipart/form-data')
    assert b'2 added' in r.data
    assert A.BulkImageHash.query.count() == 2
    import images
    calls = []
    real = images.process_exercise_image
    monkeypatch.setattr(images, 'process_exercise_image', lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    r = client.post('/admin/exercise-images/bulk', data={'csrf_token': t, 'archive': (io.BytesIO(data), 'a.zip')},
                    content_type='multipart/form-data')
    assert b'0 added, 2 skipped' in r.data
    assert not calls          # ما اتعملش ترميز تاني
    assert A.ExerciseImage.query.count() == 2


def test_direct_multi_upload_json(A, ctx, client, make_user):
    import io
    from PIL import Image
    from conftest import csrf_token, login
    make_user(email='o@example.com', is_admin=True)
    login(client, 'o@example.com')
    t = csrf_token(client)
    def png(c):
        b = io.BytesIO(); Image.new('RGB', (30, 30), c).save(b, 'WEBP'); b.seek(0); return b
    r = client.post('/admin/exercise-images/upload-multi', content_type='multipart/form-data',
                    data={'csrf_token': t, 'images': [(png((1, 2, 3)), 'Direct One.webp'), (png((9, 9, 9)), 'Direct Two.webp')]})
    j = r.get_json()
    assert j['ok'] and [x['status'] for x in j['report']] == ['added', 'added']
    again = client.post('/admin/exercise-images/upload-multi', content_type='multipart/form-data',
                        data={'csrf_token': t, 'images': [(png((1, 2, 3)), 'Direct One.webp')]}).get_json()
    assert again['report'][0]['status'] == 'skipped'
    assert A.ExerciseImage.query.count() == 2
    page = client.get('/admin/exercise-images').get_data(as_text=True)
    assert 'Upload images directly' in page and 'multi_upload.js' in page
    # not logged in / not admin -> no access
    client.get('/logout')
    assert client.post('/admin/exercise-images/upload-multi', data={'csrf_token': t}).status_code in (302, 400, 401, 403)


def test_direct_upload_uses_label_from_image_text(A, ctx, client, make_user):
    import io, json
    from PIL import Image
    from conftest import csrf_token, login
    make_user(email='o@example.com', is_admin=True)
    login(client, 'o@example.com')
    t = csrf_token(client)
    def img(c):
        b = io.BytesIO(); Image.new('RGB', (30, 30), c).save(b, 'WEBP'); b.seek(0); return b
    r = client.post('/admin/exercise-images/upload-multi', content_type='multipart/form-data',
                    data={'csrf_token': t, 'labels': json.dumps(['Wall Squats', '', 'ab']),
                          'images': [(img((1, 2, 3)), 'IMG_0001.webp'), (img((4, 5, 6)), 'Plain Name.webp'),
                                     (img((7, 8, 9)), 'Short Fallback.webp')]})
    rep = r.get_json()['report']
    assert [(x['label'], x['source']) for x in rep] == [
        ('Wall Squats', 'image text'), ('Plain Name', 'file name'), ('Short Fallback', 'file name')]
