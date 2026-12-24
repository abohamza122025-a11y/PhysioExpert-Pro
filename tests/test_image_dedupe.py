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


def test_coverage_list_filters_and_csv(client, make_user, ctx):
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    html = ("<h4>Phase 1</h4><ul><li><b>Pelvic Tilts</b><span>x</span><i>10</i></li>"
            "<li><b>Gluteal Bridges</b><span>y</span><i>5</i></li></ul>")
    ctx.db.session.add(ctx.Protocol(disease_name="Cov", keywords="cov", exercises_list=html))
    ctx.db.session.commit()
    _upload(client, [("004 Gluteal Bridges.png", _enc(_art("a"), "PNG"))])
    page = client.get("/admin/exercise-images?show=without").get_data(as_text=True)
    without = page.split('id="coverage"')[1]
    assert "Pelvic Tilts" in without and "Gluteal Bridges" not in without
    with_ = client.get("/admin/exercise-images?show=with").get_data(as_text=True).split('id="coverage"')[1]
    assert "Gluteal Bridges" in with_ and "Pelvic Tilts" not in with_
    csv_ = client.get("/admin/exercise-images/coverage.csv?show=without").get_data(as_text=True)
    assert "Pelvic Tilts,1,0,missing" in csv_ and "Gluteal" not in csv_
    r = client.get("/admin/exercise-images/coverage.csv")
    assert r.status_code == 200 and "Gluteal Bridges,1,1,has image" in r.get_data(as_text=True)


def test_coverage_requires_admin(client, make_user):
    make_user(email="u@example.com")
    login(client, email="u@example.com")
    assert client.get("/admin/exercise-images/coverage.csv").status_code in (302, 403)


def test_cleanup_stops_at_time_budget_and_continues(client, make_user, ctx, monkeypatch):
    import images
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    ctx.db.session.add(ExerciseImage(exercise_key="004 breathing exercises", exercise_label="004 Breathing Exercises",
                                     mime="image/webp", data=_enc(_art("a"), "WEBP"), size_kb=5, sort_order=0))
    ctx.db.session.commit()
    monkeypatch.setattr(images, "DEDUPE_TIME_BUDGET", -1)
    r = client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client), "confirm": "DELETE"}, follow_redirects=True)
    assert b"press again" in r.data
    assert ctx.db.session.query(ExerciseImage).one().exercise_label == "004 Breathing Exercises"     # ما اتلمسش
    monkeypatch.setattr(images, "DEDUPE_TIME_BUDGET", 60)
    client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client), "confirm": "DELETE"})
    row = ctx.db.session.query(ExerciseImage).one()
    assert row.exercise_label == "Breathing Exercises" and row.exercise_key == "breathing exercises"


def test_download_all_images_zip(client, make_user, ctx):
    import zipfile
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    for n, pose in enumerate(["a", "b"]):
        ctx.db.session.add(ExerciseImage(exercise_key="gluteal bridges", exercise_label="Gluteal Bridges", mime="image/webp",
                                         data=_enc(_art(pose), "WEBP"), size_kb=5, sort_order=n, caption="cap"))
    ctx.db.session.add(ExerciseImage(exercise_key="side plank", exercise_label="Side/Plank: (Modified)", mime="image/png",
                                     data=_enc(_art("a"), "PNG"), size_kb=5, sort_order=0))
    ctx.db.session.commit()
    r = client.get("/admin/exercise-images/download")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.data))
    names = sorted(z.namelist())
    assert "Gluteal Bridges.webp" in names and "Gluteal Bridges__2.webp" in names and "index.csv" in names
    assert any(n.startswith("Side-Plank") and n.endswith(".png") for n in names)
    assert "Gluteal Bridges__2.webp" in z.read("index.csv").decode("utf-8-sig")
    assert Image.open(io.BytesIO(z.read("Gluteal Bridges.webp"))).size == (800, 600)


def test_download_all_images_requires_admin(client, make_user):
    make_user(email="u@example.com")
    login(client, email="u@example.com")
    assert client.get("/admin/exercise-images/download").status_code in (302, 403)


def test_cleanup_failure_shows_message_not_500(client, make_user, ctx, monkeypatch):
    import images
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    raw = _enc(_art("a"), "WEBP")
    for n in range(2):
        ctx.db.session.add(ExerciseImage(exercise_key="x", exercise_label="X", mime="image/webp", data=raw, size_kb=1, sort_order=n))
    ctx.db.session.commit()
    monkeypatch.setattr(images, "strip_number_prefix", lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    r = client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client)}, follow_redirects=True)
    assert r.status_code == 200 and b"Cleanup failed" in r.data and b"boom" in r.data


def test_cleanup_accepts_memoryview_blobs(client, make_user, ctx, monkeypatch):
    import images
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    raw = _enc(_art("a"), "WEBP")
    for n in range(2):
        ctx.db.session.add(ExerciseImage(exercise_key="x", exercise_label="X", mime="image/webp", data=raw, size_kb=1, sort_order=n))
    ctx.db.session.commit()
    monkeypatch.setattr(images, "_image_bytes_light", lambda i, k: memoryview(raw))     # زي Postgres BYTEA
    r = client.post("/admin/exercise-images/dedupe", data={"csrf_token": csrf_token(client)}, follow_redirects=True)
    assert b"1 duplicate(s)" in r.data


def test_new_uploads_are_1000px_webp_q80(client, make_user, ctx):
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    _upload(client, [("Big One.png", _enc(_art("a").resize((2400, 1800)), "PNG"))])
    img = ctx.db.session.query(ExerciseImage).one()
    assert img.mime == "image/webp" and max(Image.open(io.BytesIO(img.data)).size) == 1000


def test_shrink_existing_images_preview_then_apply(client, make_user, ctx):
    import random
    from models import ExerciseImage
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    rnd = random.Random(1)
    noisy = Image.effect_noise((1600, 1200), 40).convert("RGB")           # صورة تقيلة (ضوضاء)
    big = _enc(noisy, "PNG")
    small = _enc(_art("a"), "WEBP")                                       # صغيرة أصلًا
    ctx.db.session.add_all([
        ExerciseImage(exercise_key="big", exercise_label="Big", mime="image/png", data=big, size_kb=len(big) // 1024, sort_order=0),
        ExerciseImage(exercise_key="small", exercise_label="Small", mime="image/webp", data=small, size_kb=1, sort_order=0)])
    ctx.db.session.commit()
    r = client.post("/admin/exercise-images/recompress", data={"csrf_token": csrf_token(client)}, follow_redirects=True)
    assert b"1 image(s) can be compressed" in r.data
    assert ctx.db.session.query(ExerciseImage).filter_by(exercise_key="big").one().mime == "image/png"      # معاينة فقط
    client.post("/admin/exercise-images/recompress", data={"csrf_token": csrf_token(client), "confirm": "DELETE"})
    ctx.db.session.expire_all()
    b = ctx.db.session.query(ExerciseImage).filter_by(exercise_key="big").one()
    assert b.mime == "image/webp" and len(b.data) < len(big) * 0.85 and max(Image.open(io.BytesIO(b.data)).size) == 1000
    assert ctx.db.session.query(ExerciseImage).filter_by(exercise_key="small").one().data == small          # ما اتلمسش
