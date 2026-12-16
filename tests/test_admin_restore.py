"""استعادة كاملة من ملف التصدير (round-trip)."""
import io
import zipfile

from PIL import Image

from conftest import csrf_token, login


def _png(c=(9, 9, 9)):
    b = io.BytesIO(); Image.new("RGB", (8, 8), c).save(b, "PNG"); return b.getvalue()


def _seed(ctx, make_user):
    from models import ExerciseImage, Payment, Protocol, User
    make_user(email="admin@example.com", is_admin=True)
    make_user(email="cust@example.com")
    cid = ctx.db.session.query(User).filter_by(email="cust@example.com").one().id
    cust = ctx.db.session.get(User, cid)
    from datetime import datetime
    cust.subscription_end = datetime(2027, 1, 2, 3, 4, 5)
    cust.extra_prints = 3
    ctx.db.session.add(Payment(user_id=cid, kind="subscription", amount_egp=150, status="paid", provider_txn_id="T1"))
    ctx.db.session.add(Protocol(disease_name="Restore Test", keywords="restore test", description="وصف عربي"))
    ctx.db.session.add(ExerciseImage(exercise_key="knee", exercise_label="Knee", mime="image/png", data=_png(), size_kb=1))
    ctx.db.session.commit()


def _export(client, hashes=True):
    data = {"csrf_token": csrf_token(client)}
    if hashes:
        data["include_hashes"] = "1"
    return client.post("/admin/backup/download", data=data).data


def _restore(client, blob, confirm=""):
    return client.post("/admin/restore", data={"csrf_token": csrf_token(client), "confirm": confirm,
                                               "archive": (io.BytesIO(blob), "x.zip")}, content_type="multipart/form-data")


def _wreck(ctx):
    from models import ExerciseImage, Payment, Protocol, User
    ctx.db.session.query(Payment).delete()
    ctx.db.session.query(ExerciseImage).delete()
    ctx.db.session.query(Protocol).delete()
    ctx.db.session.query(User).filter_by(email="cust@example.com").delete()
    ctx.db.session.add(Protocol(disease_name="Junk", keywords="junk"))
    ctx.db.session.commit()


def test_full_round_trip(client, make_user, ctx):
    from models import ExerciseImage, Payment, Protocol, User
    _seed(ctx, make_user)
    login(client, email="admin@example.com")
    blob = _export(client)
    _wreck(ctx)
    assert ctx.db.session.query(Payment).count() == 0
    r = _restore(client, blob, "RESTORE")
    assert r.status_code == 200 and b"Restore completed" in r.data
    ctx.db.session.expire_all()
    cust = ctx.db.session.query(User).filter_by(email="cust@example.com").one()
    assert cust.extra_prints == 3 and cust.subscription_end.year == 2027 and cust.password
    assert ctx.db.session.query(Payment).one().provider_txn_id == "T1"
    assert [p.disease_name for p in ctx.db.session.query(Protocol).all()] == ["Restore Test"]
    assert ctx.db.session.query(Protocol).one().description == "وصف عربي"
    assert ctx.db.session.query(ExerciseImage).one().data == _png()
    # الترقيم اتظبط: إضافة صف جديد بعد الاستعادة ما تتعارضش مع الـ id القديم
    ctx.db.session.add(Payment(user_id=cust.id, kind="extra_print", amount_egp=10, status="paid", provider_txn_id="T2"))
    ctx.db.session.add(Protocol(disease_name="After Restore", keywords="after restore"))
    ctx.db.session.commit()
    # الأدمن لسه داخل (الجلسة اتحافظ عليها) والموقع شغال
    assert client.get("/admin/restore").status_code == 200


def test_preview_changes_nothing(client, make_user, ctx):
    from models import Payment
    _seed(ctx, make_user)
    login(client, email="admin@example.com")
    blob = _export(client)
    _wreck(ctx)
    r = _restore(client, blob, "")
    assert r.status_code == 200 and b"Preview only" in r.data
    assert ctx.db.session.query(Payment).count() == 0
    r = _restore(client, blob, "restore")           # لازم الكلمة بالظبط
    assert b"Preview only" in r.data and ctx.db.session.query(Payment).count() == 0


def test_refuses_export_without_password_hashes(client, make_user, ctx):
    from models import Protocol
    _seed(ctx, make_user)
    login(client, email="admin@example.com")
    blob = _export(client, hashes=False)
    _wreck(ctx)
    r = _restore(client, blob, "RESTORE")
    assert b"password hashes" in r.data
    assert [p.disease_name for p in ctx.db.session.query(Protocol).all()] == ["Junk"]   # ما اتغيّرش حاجة


def test_failure_rolls_back_everything(client, make_user, ctx):
    from models import Payment, Protocol
    _seed(ctx, make_user)
    login(client, email="admin@example.com")
    blob = _export(client)
    _wreck(ctx)
    src = zipfile.ZipFile(io.BytesIO(blob)); out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n in src.namelist():
            d = src.read(n)
            if n == "tables/payment.csv":
                d = d.replace(b",150,", b",not-a-number,")            # قيمة بوظة في جدول الدفع
            z.writestr(n, d)
    r = _restore(client, out.getvalue(), "RESTORE")
    assert b"rolled back" in r.data
    ctx.db.session.expire_all()
    assert [p.disease_name for p in ctx.db.session.query(Protocol).all()] == ["Junk"]   # لا الحالات ولا الدفع اتغيّروا
    assert ctx.db.session.query(Payment).count() == 0


def test_restore_requires_admin_and_valid_zip(client, make_user, ctx):
    make_user(); login(client)
    assert _restore(client, b"x", "RESTORE").status_code in (302, 403)
    make_user(email="admin@example.com", is_admin=True)
    client.get("/logout"); login(client, email="admin@example.com")
    r = _restore(client, b"not a zip", "RESTORE")
    assert r.status_code == 302
