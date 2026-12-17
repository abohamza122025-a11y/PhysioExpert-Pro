"""تتبّع النشاط + إدارة الأدمنز."""
from datetime import datetime, timedelta

from conftest import csrf_token, login


def _admin(make_user, email="owner@example.com"):
    return make_user(email=email, is_admin=True)


def test_session_tracked_and_search_print_logged(A, ctx, client, make_user):
    make_user(email="u@example.com")
    login(client, "u@example.com")
    client.get("/?disease=zzzz-nothing-xyz")
    t = csrf_token(client)
    client.post("/print/authorize", data={"csrf_token": t, "title": "Some Protocol"})
    s = A.UserSession.query.all()
    assert len(s) == 1
    sl = A.db.session.query(A.SearchLog).all()
    assert len(sl) == 1 and sl[0].found is False
    assert A.db.session.query(A.SearchMiss).count() == 1
    assert len(A.PrintEvent.query.all()) == 1


def test_gap_starts_new_session(A, ctx, client, make_user):
    make_user(email="u@example.com")
    login(client, "u@example.com")
    client.get("/")
    s = A.UserSession.query.one()
    s.last_seen_at = datetime.utcnow() - timedelta(hours=2)
    A.db.session.commit()
    with client.session_transaction() as ss:
        ss["_sid_ts"] = 0
    client.get("/")
    assert A.UserSession.query.count() == 2


def test_activity_pages_admin_only(A, ctx, client, make_user):
    make_user(email="u@example.com")
    login(client, "u@example.com")
    assert client.get("/admin/activity").status_code == 302
    client.get("/logout")


def test_activity_pages_render(A, ctx, client, make_user):
    aid = _admin(make_user)
    login(client, "owner@example.com")
    client.get("/?disease=nothingfound123")
    r = client.get("/admin/activity")
    assert r.status_code == 200 and b"owner@example.com" in r.data
    r = client.get(f"/admin/activity/{aid}?days=30")
    assert r.status_code == 200 and b"nothingfound123" in r.data


def test_owner_adds_and_removes_admin(A, ctx, client, make_user):
    _admin(make_user)
    make_user(email="doc@example.com")
    login(client, "owner@example.com")
    t = csrf_token(client)
    # wrong password -> nothing
    client.post("/admin/admins/add", data={"csrf_token": t, "email": "doc@example.com", "owner_password": "bad"})
    assert not A.User.query.filter_by(email="doc@example.com").one().is_admin
    from conftest import PASSWORD
    client.post("/admin/admins/add", data={"csrf_token": t, "email": "doc@example.com", "owner_password": PASSWORD})
    d = A.User.query.filter_by(email="doc@example.com").one()
    assert d.is_admin
    did = d.id
    client.post(f"/admin/admins/{did}/remove", data={"csrf_token": t, "owner_password": PASSWORD})
    assert not A.User.query.filter_by(email="doc@example.com").one().is_admin


def test_second_admin_cannot_manage_admins_or_backup(A, ctx, client, make_user):
    _admin(make_user)
    _admin(make_user, "second@example.com")
    login(client, "second@example.com")
    t = csrf_token(client)
    assert client.get("/admin/admins").status_code == 302
    assert client.post("/admin/backup/download", data={"csrf_token": t}).status_code == 302
    assert client.get("/admin/restore").status_code == 302
    assert client.get("/admin/activity").status_code == 200
