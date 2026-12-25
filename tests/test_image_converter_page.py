from conftest import login


def test_converter_page_admin_only_and_static(client, make_user):
    make_user(email="u@example.com")
    login(client, email="u@example.com")
    assert client.get("/admin/image-converter").status_code in (302, 403)
    client.get("/logout")
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")
    r = client.get("/admin/image-converter")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'id="wc-files"' in html and "webp_converter.js" in html
    assert client.get("/static/webp_converter.js").status_code == 200       # السكريبت مخدوم من 'self' (CSP)


def test_copy_names_lists(client, make_user, ctx):
    make_user(email="admin2@example.com", is_admin=True)
    login(client, email="admin2@example.com")
    html = client.get("/admin/exercise-images").get_data(as_text=True)
    assert 'data-copy="without"' in html and 'data-copy="with"' in html
    assert 'id="names-without"' in html and 'id="names-with"' in html


def test_add_form_accepts_many_images(client, make_user, ctx):
    import io
    from PIL import Image
    from conftest import csrf_token
    make_user(email="admin3@example.com", is_admin=True)
    login(client, email="admin3@example.com")

    def png(i):
        b = io.BytesIO(); Image.new("RGB", (40, 40), (i * 5 % 255, 10, 10)).save(b, "PNG"); b.seek(0)
        return (b, f"x{i}.png")
    t = csrf_token(client)
    r = client.post("/admin/exercise-images/add", data={"csrf_token": t, "exercise": "Many Test", "image": [png(i) for i in range(20)]},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    assert ctx.ExerciseImage.query.filter_by(exercise_label="Many Test").count() == 20
    t = csrf_token(client)
    client.post("/admin/exercise-images/add", data={"csrf_token": t, "exercise": "Too Many", "image": [png(i) for i in range(51)]},
                content_type="multipart/form-data")
    assert ctx.ExerciseImage.query.filter_by(exercise_label="Too Many").count() == 0


def test_unmatched_images_listed_and_linkable(client, make_user, ctx, monkeypatch):
    import images
    from conftest import csrf_token
    monkeypatch.setattr(images, "collect_exercise_names", lambda: {images.ex_key("Gluteal Bridges"): ("Gluteal Bridges", 3)})
    make_user(email="admin4@example.com", is_admin=True)
    login(client, email="admin4@example.com")
    for n in range(2):
        ctx.db.session.add(ctx.ExerciseImage(exercise_key=images.ex_key("Glute Bridging Exercise Variation"), exercise_label="Glute Bridging Exercise Variation",
                                             data=b"x", size_kb=1, mime="image/webp", sort_order=n))
    ctx.db.session.commit()
    html = client.get("/admin/exercise-images").get_data(as_text=True)
    assert 'id="unmatched"' in html and "/admin/exercise-images/unmatched" in html
    page = client.get("/admin/exercise-images/unmatched").get_data(as_text=True)
    assert "Glute Bridging Exercise Variation" in page and 'unmatched_link.js' in page and 'name="q"' in page and "<img" in page
    assert "Glute Bridging Exercise Variation" in client.get("/admin/exercise-images/unmatched?q=bridging").get_data(as_text=True)
    assert "Glute Bridging Exercise Variation" not in client.get("/admin/exercise-images/unmatched?q=zzz").get_data(as_text=True).split('id="ul-rows"')[1].split("</tbody>")[0]
    t = csrf_token(client)
    r = client.post("/admin/exercise-images/link", data={"csrf_token": t, "label": "Glute Bridging Exercise Variation", "exercise": "Gluteal Bridges"},
                    headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200 and r.get_json()["linked"] == 2
    html = client.get("/admin/exercise-images").get_data(as_text=True)
    assert 'id="unmatched"' not in html
    assert client.get("/static/unmatched_link.js").status_code == 200


def test_suggest_endpoint(client, make_user, ctx, monkeypatch):
    import images
    monkeypatch.setattr(images, "collect_exercise_names", lambda: {images.ex_key("Gluteal Bridges"): ("Gluteal Bridges", 3), images.ex_key("Pelvic Tilts"): ("Pelvic Tilts", 2)})
    make_user(email="admin5@example.com", is_admin=True)
    login(client, email="admin5@example.com")
    j = client.get("/admin/exercise-images/suggest?text=Pelvic%20Tilt%20Exercise").get_json()
    assert j["ok"] and "Pelvic Tilts" in (j["exact"] + j["matches"])
    assert client.get("/admin/exercise-images/suggest?text=ab").get_json()["matches"] == []
    page = client.get("/admin/exercise-images/unmatched").get_data(as_text=True)
    assert "title_ocr.js" in page and 'id="ul-suggest"' in page
