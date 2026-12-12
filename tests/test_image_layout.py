"""مقاس وحيّز صور التمارين من لوحة الأدمن."""
from conftest import csrf_token, login


def _admin(make_user, client):
    make_user(email="admin@example.com", is_admin=True)
    login(client, email="admin@example.com")


def test_defaults_when_nothing_saved(ctx):
    import images
    assert images.exercise_image_layout() == {"ex_img_col": 170, "ex_img_scale": 100}


def test_admin_saves_and_values_are_clamped(client, make_user, ctx):
    import images
    _admin(make_user, client)
    tok = csrf_token(client)
    r = client.post("/admin/exercise-images/layout", data={"csrf_token": tok, "ex_img_col": "9999", "ex_img_scale": "5"})
    assert r.status_code == 302
    assert images.exercise_image_layout() == {"ex_img_col": 560, "ex_img_scale": 40}
    client.post("/admin/exercise-images/layout", data={"csrf_token": tok, "ex_img_col": "300", "ex_img_scale": "80"})
    assert images.exercise_image_layout() == {"ex_img_col": 300, "ex_img_scale": 80}
    client.post("/admin/exercise-images/layout", data={"csrf_token": tok, "reset": "1"})
    assert images.exercise_image_layout() == {"ex_img_col": 170, "ex_img_scale": 100}


def test_garbage_input_falls_back_to_default(client, make_user, ctx):
    import images
    _admin(make_user, client)
    client.post("/admin/exercise-images/layout", data={"csrf_token": csrf_token(client), "ex_img_col": "abc", "ex_img_scale": ""})
    assert images.exercise_image_layout() == {"ex_img_col": 170, "ex_img_scale": 100}


def test_non_admin_cannot_change_layout(client, make_user, ctx):
    import images
    make_user()
    login(client)
    r = client.post("/admin/exercise-images/layout", data={"csrf_token": csrf_token(client), "ex_img_col": "400", "ex_img_scale": "50"})
    assert r.status_code == 302
    assert images.exercise_image_layout()["ex_img_col"] == 170


def test_admin_page_and_site_use_saved_values(client, make_user, ctx):
    _admin(make_user, client)
    client.post("/admin/exercise-images/layout", data={"csrf_token": csrf_token(client), "ex_img_col": "320", "ex_img_scale": "70"})
    page = client.get("/admin/exercise-images").get_data(as_text=True)
    assert 'name="ex_img_col"' in page and 'value="320"' in page
    ctx.db.session.add(ctx.Protocol(disease_name="Layout Test Condition", keywords="layout test condition"))
    ctx.db.session.commit()
    home = client.get("/?disease=Layout Test Condition").get_data(as_text=True)
    assert "--ex-img-col:320px" in home and "--ex-img-scale:70%" in home
