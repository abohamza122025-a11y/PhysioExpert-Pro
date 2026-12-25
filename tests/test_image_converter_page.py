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
