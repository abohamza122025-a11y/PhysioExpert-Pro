import io

import pytest
from PIL import Image

import storage
from conftest import csrf_token, login


class FakeS3(storage.S3Storage):
    """نفس منطق S3Storage لكن على dict في الذاكرة."""
    def __init__(self):
        self.bucket = "test"
        self.objects = {}
        self.fail_put = False

    def put(self, key, data, mime):
        if self.fail_put:
            raise RuntimeError("s3 down")
        self.objects[key] = (data, mime)

    def get(self, key):
        if key not in self.objects:
            raise storage.StorageError("missing")
        return self.objects[key][0]

    def delete(self, key):
        self.objects.pop(key, None)


def png_bytes(color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def admin(client, make_user):
    make_user("boss@example.com", is_admin=True)
    login(client, "boss@example.com")
    return client


@pytest.fixture
def s3():
    fake = FakeS3()
    storage.set_backend(fake)
    yield fake
    storage.reset_backend()


@pytest.fixture(autouse=True)
def db_backend_default():
    storage.set_backend(None)
    yield
    storage.reset_backend()


def upload(client, label="Squat"):
    with client.session_transaction() as s:
        t = s["_csrf_token"]
    return client.post("/admin/exercise-images/add", data={
        "exercise": label, "csrf_token": t,
        "image": (io.BytesIO(png_bytes()), "x.png", "image/png")}, content_type="multipart/form-data")


def test_default_mode_stores_in_database(admin, ctx):
    assert upload(admin).status_code == 302
    img = ctx.ExerciseImage.query.one()
    assert img.storage_key is None and len(img.data) > 0
    r = admin.get(f"/exercise-image/{img.id}")
    assert r.status_code == 200 and r.mimetype == "image/webp" and r.data == img.data


def test_s3_mode_stores_in_bucket_and_serves_it(admin, ctx, s3):
    upload(admin)
    img = ctx.ExerciseImage.query.one()
    assert img.storage_key and img.storage_key.startswith("exercise/")
    assert img.data == b""                                   # القاعدة مبقتش شايلة الصورة
    assert list(s3.objects) == [img.storage_key]
    r = admin.get(f"/exercise-image/{img.id}")
    assert r.status_code == 200 and r.data == s3.objects[img.storage_key][0]


def test_legacy_db_images_still_served_after_switching_to_s3(admin, ctx):
    upload(admin)                                            # اتخزنت في القاعدة (الوضع الافتراضي)
    legacy = ctx.ExerciseImage.query.one()
    storage.set_backend(FakeS3())                            # بعدين فعّلنا S3
    r = admin.get(f"/exercise-image/{legacy.id}")
    assert r.status_code == 200 and r.data == legacy.data


def test_delete_removes_object_from_bucket(admin, ctx, s3):
    upload(admin)
    img = ctx.ExerciseImage.query.one()
    t = csrf_token(admin)
    admin.post(f"/admin/exercise-images/{img.id}/delete", data={"csrf_token": t})
    assert ctx.ExerciseImage.query.count() == 0 and s3.objects == {}


def test_update_replaces_file_and_removes_the_old_one(admin, ctx, s3):
    upload(admin)
    img = ctx.ExerciseImage.query.one()
    old_key = img.storage_key
    with admin.session_transaction() as s:
        t = s["_csrf_token"]
    admin.post(f"/admin/exercise-images/{img.id}/update", data={
        "exercise_label": "Squat", "csrf_token": t,
        "image": (io.BytesIO(png_bytes((10, 10, 200))), "y.png", "image/png")}, content_type="multipart/form-data")
    ctx.db.session.expire_all()
    new_key = ctx.ExerciseImage.query.one().storage_key
    assert new_key != old_key and list(s3.objects) == [new_key]


def test_upload_failure_leaves_no_database_row(admin, ctx, s3):
    s3.fail_put = True
    upload(admin)
    assert ctx.ExerciseImage.query.count() == 0


def test_missing_object_gives_404_not_500(admin, ctx, s3):
    upload(admin)
    img = ctx.ExerciseImage.query.one()
    s3.objects.clear()
    assert admin.get(f"/exercise-image/{img.id}").status_code == 404


def test_images_require_login(client, ctx):
    assert client.get("/exercise-image/1").status_code == 302


def test_migration_script_dry_run_then_apply(admin, ctx, capsys):
    upload(admin)                                            # صورة قديمة في القاعدة
    fake = FakeS3()
    storage.set_backend(fake)
    from scripts import migrate_images_to_storage as m
    assert m.main([]) == 0
    assert fake.objects == {} and ctx.ExerciseImage.query.one().storage_key is None     # معاينة: مفيش تغيير
    assert m.main(["--apply"]) == 0
    ctx.db.session.expire_all()
    img = ctx.ExerciseImage.query.one()
    assert img.storage_key in fake.objects and len(img.data) > 0                # القاعدة محتفظة بنسخة
    assert m.main(["--apply", "--clear-db"]) == 0                              # بيتحقق وبعدين يفضّي نسخة القاعدة
    ctx.db.session.expire_all()
    img = ctx.ExerciseImage.query.one()
    assert img.data == b"" and fake.get(img.storage_key)                       # الصورة لسه موجودة في S3
    assert "done:" in capsys.readouterr().out


def test_failed_batch_does_not_leave_orphan_objects(admin, ctx, s3):
    with admin.session_transaction() as s:
        t = s["_csrf_token"]
    admin.post("/admin/exercise-images/add", data={
        "exercise": "Squat", "csrf_token": t,
        "image": [(io.BytesIO(png_bytes()), "ok.png", "image/png"),
                  (io.BytesIO(b"not an image"), "bad.png", "image/png")]},
        content_type="multipart/form-data")
    assert ctx.ExerciseImage.query.count() == 0
    assert s3.objects == {}                                  # الملف الأول اللي اترفع اتمسح
