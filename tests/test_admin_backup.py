"""تنزيل نسخة كاملة من لوحة الأدمن."""
import csv
import io
import zipfile

from PIL import Image

from conftest import csrf_token, login


def _png():
    b = io.BytesIO(); Image.new("RGB", (8, 8), (9, 9, 9)).save(b, "PNG"); return b.getvalue()


def _dl(client, **extra):
    return client.post("/admin/backup/download", data={"csrf_token": csrf_token(client), **extra})


def test_export_has_users_payments_images_and_hides_hashes(client, make_user, ctx):
    from models import ExerciseImage, Payment, User
    make_user(email="admin@example.com", is_admin=True)
    u = make_user(email="cust@example.com")
    ctx.db.session.add(Payment(user_id=u.id if hasattr(u, "id") else ctx.db.session.query(User).filter_by(email="cust@example.com").one().id,
                               kind="subscription", amount_egp=150, status="paid", provider_txn_id="T1"))
    ctx.db.session.add(ExerciseImage(exercise_key="knee extension", exercise_label="Knee Extension", mime="image/png", data=_png(), size_kb=1))
    ctx.db.session.commit()
    login(client, email="admin@example.com")
    r = _dl(client)
    assert r.status_code == 200 and r.mimetype == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.data))
    names = z.namelist()
    assert "README.txt" in names and "tables/user.csv" in names and "tables/payment.csv" in names
    users = list(csv.DictReader(io.StringIO(z.read("tables/user.csv").decode("utf-8-sig"))))
    assert {x["email"] for x in users} == {"admin@example.com", "cust@example.com"}
    assert "password" not in users[0]                                  # كلمات السر مش بتتنزل افتراضيًا
    pays = list(csv.DictReader(io.StringIO(z.read("tables/payment.csv").decode("utf-8-sig"))))
    assert pays[0]["amount_egp"] == "150" and pays[0]["status"] == "paid"
    imgs = list(csv.DictReader(io.StringIO(z.read("tables/exercise_image.csv").decode("utf-8-sig"))))
    assert imgs[0]["file"] in names and z.read(imgs[0]["file"]) == _png()


def test_export_can_include_hashes_when_asked(client, make_user, ctx):
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    z = zipfile.ZipFile(io.BytesIO(_dl(client, include_hashes="1").data))
    users = list(csv.DictReader(io.StringIO(z.read("tables/user.csv").decode("utf-8-sig"))))
    assert users[0]["password"]


def test_export_requires_admin(client, make_user, ctx):
    make_user(); login(client)
    r = _dl(client)
    assert r.status_code in (302, 403) and r.mimetype != "application/zip"
