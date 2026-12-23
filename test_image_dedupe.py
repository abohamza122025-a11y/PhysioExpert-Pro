"""نفس الصورة بعد ضغط مختلف (ZIP على السيرفر + WebP من المتصفح) لازم ما تتكررش."""
import io

from PIL import Image, ImageDraw

from conftest import csrf_token, login


def _art(pose):
    """رسمة بسيطة فيها شكل (pose) عشان نفرّق بين صورتين مختلفتين."""
    im = Image.new("RGB", (800, 600), (235, 244, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((40, 460, 760, 520), fill=(30, 90, 200))
    if pose == "a":
        d.ellipse((120, 300, 220, 400), fill=(30, 40, 90)); d.rectangle((220, 330, 560, 420), fill=(30, 40, 90))
        d.polygon([(560, 330), (700, 200), (740, 240), (600, 420)], fill=(60, 60, 70))
    else:
        d.ellipse((120, 260, 220, 360), fill=(30, 40, 90)); d.rectangle((220, 250, 520, 330), fill=(30, 40, 90))
        d.polygon([(520, 250), (690, 330), (650, 400), (500, 330)], fill=(60, 60, 70))
    return im


def _enc(im, fmt, **kw):
    b = io.BytesIO(); im.save(b, fmt, **kw); return b.getvalue()


def _upload(client, files):
    data = {"csrf_token": csrf_token(client),
            "images": [(io.BytesIO(raw), name) for name, raw in files]}
    r = client.post("/admin/exercise-images/upload-multi", data=data, content_type="multipart/form-data")
    assert r.status_code == 200, r.data
    return r.get_json()["report"]


def test_same_picture_different_compression_is_skipped(client, make_user, ctx):
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    a = _art("a")
    rep = _upload(client, [("004 Gluteal Bridges.png", _enc(a, "PNG"))])
    assert rep[0]["status"] == "added"
    # نفس الصورة بترميز مختلف وحجم مختلف (زي تحويل المتصفح) = مكررة
    rep = _upload(client, [("Gluteal Bridges.webp", _enc(a.resize((640, 480)), "WEBP", quality=70))])
    assert rep[0]["status"] == "skipped" and "same picture" in rep[0]["note"]
    assert ctx.db.session.query(ExerciseImage).count() == 1


def test_different_picture_same_exercise_is_kept(client, make_user, ctx):
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    _upload(client, [("Gluteal Bridges.png", _enc(_art("a"), "PNG"))])
    rep = _upload(client, [("Gluteal Bridges__2.png", _enc(_art("b"), "PNG"))])
    assert rep[0]["status"] == "added"
    assert ctx.db.session.query(ExerciseImage).count() == 2


def test_number_prefix_is_not_part_of_the_name():
    from image_match import clean_label_from_filename as c, same_exercise
    assert c("004 Gluteal Bridges.png") == "Gluteal Bridges"
    assert c("12_Knee Extension__2.jpg") == "Knee Extension"
    assert c("2026 Plan.png") == "2026 Plan"          # 4 أرقام = مش ترقيم
    assert same_exercise(c("004 Gluteal Bridges.png"), "Gluteal Bridges")


def test_upload_with_number_prefix_dedupes_against_plain_name(client, make_user, ctx):
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    a = _art("a")
    _upload(client, [("004 Gluteal Bridges.png", _enc(a, "PNG"))])
    rep = _upload(client, [("Gluteal Bridges.webp", _enc(a.resize((640, 480)), "WEBP", quality=70))])
    assert rep[0]["status"] == "skipped"
    assert ctx.db.session.query(ExerciseImage).one().exercise_key == "gluteal bridges"


def test_dedupe_tool_preview_then_apply(client, make_user, ctx):
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    a, b = _art("a"), _art("b")
    for n, (raw, mime) in enumerate([(_enc(a, "WEBP", quality=88), "image/webp"), (_enc(a.resize((700, 525)), "WEBP", quality=60), "image/webp"),
                                      (_enc(b, "WEBP", quality=88), "image/webp")]):
        ctx.db.session.add(ExerciseImage(exercise_key="004 gluteal bridges", exercise_label="004 Gluteal Bridges", mime=mime,
                                         data=raw, size_kb=10 + n, sort_order=n))
    ctx.db.session.commit()
    client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client)})
    assert ctx.db.session.query(ExerciseImage).count() == 3            # معاينة فقط
    client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client), "confirm": "DELETE"})
    left = ctx.db.session.query(ExerciseImage).order_by(ExerciseImage.sort_order).all()
    assert len(left) == 2 and [i.sort_order for i in left] == [0, 1]
    assert {i.exercise_label for i in left} == {"Gluteal Bridges"} and {i.exercise_key for i in left} == {"gluteal bridges"}
