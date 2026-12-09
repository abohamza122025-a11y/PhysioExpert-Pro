import re
from datetime import datetime, timedelta

import pytest

from conftest import PASSWORD, csrf_token, login, new_request_context


# ---------- تسجيل الدخول ----------
def test_login_success_redirects_home(client, make_user):
    make_user()
    r = login(client)
    assert r.status_code == 302


def test_login_is_case_insensitive_on_email(client, make_user):
    make_user("dr@example.com")
    assert login(client, "DR@Example.COM").status_code == 302


def test_login_wrong_password_returns_401(client, make_user):
    make_user()
    r = login(client, password="wrong-password-123")
    assert r.status_code == 401


def test_login_unknown_email_returns_401(client):
    assert login(client, "ghost@example.com").status_code == 401


# ---------- CSRF ----------
def test_post_without_csrf_token_is_rejected(client, make_user):
    make_user()
    r = client.post("/login", data={"email": "dr@example.com", "password": PASSWORD})
    assert r.status_code == 400


def test_post_with_wrong_csrf_token_is_rejected(client, make_user):
    make_user()
    csrf_token(client)
    r = client.post("/login", data={"email": "dr@example.com", "password": PASSWORD, "csrf_token": "forged"})
    assert r.status_code == 400


def test_logout_needs_post_and_csrf(client, make_user):
    make_user()
    login(client)
    assert client.get("/logout").status_code == 405
    assert client.post("/logout").status_code == 400
    with client.session_transaction() as s:
        t = s["_csrf_token"]
    assert client.post("/logout", data={"csrf_token": t}).status_code == 302


def test_webhook_is_exempt_from_csrf_but_needs_valid_hmac(client):
    r = client.post("/webhooks/paymob?hmac=bad", json={"obj": {}})
    assert r.status_code == 403          # مش 400: يعني عدّى الـ CSRF ووقف عند الـ HMAC


# ---------- التسجيل ----------
def register(client, email, password):
    t = csrf_token(client)
    return client.post("/register", data={"email": email, "password": password, "csrf_token": t})


def test_register_rejects_short_password(client):
    assert register(client, "new@example.com", "short").status_code == 400


def test_register_creates_account_and_logs_in(client, ctx):
    r = register(client, "new@example.com", PASSWORD)
    assert r.status_code == 302
    assert ctx.User.query.filter_by(email="new@example.com").first() is not None


def test_register_blocks_gmail_dot_and_plus_aliases(client, make_user):
    make_user("john.doe@gmail.com")
    assert register(client, "johndoe+trial@gmail.com", PASSWORD).status_code == 400
    assert register(client, "j.o.h.n.doe@gmail.com", PASSWORD).status_code == 400


def test_register_stores_hashed_password(client, ctx):
    register(client, "new@example.com", PASSWORD)
    u = ctx.User.query.filter_by(email="new@example.com").first()
    assert u.password != PASSWORD and u.password.startswith("pbkdf2:")


# ---------- صلاحيات الأدمن ----------
@pytest.mark.parametrize("path", ["/admin", "/admin/payments", "/admin/exercise-images"])
def test_admin_pages_redirect_anonymous_users(client, path):
    r = client.get(path)
    assert r.status_code == 302


def test_admin_pages_block_regular_users(client, make_user):
    make_user()
    login(client)
    assert client.get("/admin").status_code == 302
    assert client.get("/admin/payments").status_code == 302


def test_admin_can_open_admin_pages(client, make_user):
    make_user("boss@example.com", is_admin=True)
    login(client, "boss@example.com")
    assert client.get("/admin").status_code == 200
    assert client.get("/admin/payments").status_code == 200


def test_legacy_dangerous_routes_are_closed(client):
    assert client.get("/setup-sys-secure-hmna12-4-2026").status_code == 404
    assert client.get("/admin/update-db-schema").status_code == 404


# ---------- Rate limiting ----------
def test_login_is_rate_limited(client, make_user, A):
    make_user()
    A.limiter.enabled = True
    A.limiter.reset()
    try:
        codes = [login(client, password="wrong-password-123").status_code for _ in range(7)]
    finally:
        A.limiter.enabled = False
        A.limiter.reset()
    assert codes[:5] == [401] * 5
    assert 429 in codes[5:]


# ---------- استعادة كلمة السر ----------
def test_password_reset_full_flow(client, make_user, A):
    make_user()
    t = csrf_token(client)
    with A.mail.record_messages() as outbox:
        assert client.post("/forgot-password", data={"email": "DR@example.com", "csrf_token": t}).status_code == 302
        assert client.post("/forgot-password", data={"email": "nobody@example.com", "csrf_token": t}).status_code == 302
    assert len(outbox) == 1                       # الإيميل الغير مسجّل ما بيتبعتلوش حاجة
    assert outbox[0].recipients == ["dr@example.com"]
    path = re.search(r"/reset-password/\S+", outbox[0].body).group(0)

    assert client.get(path).status_code == 200
    assert client.post(path, data={"password": "short", "confirm": "short", "csrf_token": t}).status_code == 400
    assert client.post(path, data={"password": "brand-new-pass-1", "confirm": "different-pass-22", "csrf_token": t}).status_code == 400
    ok = client.post(path, data={"password": "brand-new-pass-1", "confirm": "brand-new-pass-1", "csrf_token": t})
    assert ok.status_code == 302

    assert client.get(path).status_code == 302    # اللينك اتستهلك
    assert login(client, password=PASSWORD).status_code == 401
    assert login(client, password="brand-new-pass-1").status_code == 302


def test_reset_rejects_garbage_and_expired_tokens(client, make_user, ctx):
    uid = make_user()
    assert client.get("/reset-password/garbage").status_code == 302
    import password_reset
    user = ctx.db.session.get(ctx.User, uid)
    token = password_reset.make_token(user, ctx.app.secret_key)
    assert password_reset.read_token(token, ctx.app.secret_key, lambda i: ctx.db.session.get(ctx.User, i)) is not None
    assert password_reset.read_token(token, ctx.app.secret_key, lambda i: ctx.db.session.get(ctx.User, i), max_age=-1) is None
    assert password_reset.read_token(token, "another-secret", lambda i: ctx.db.session.get(ctx.User, i)) is None


def test_forgot_password_page_falls_back_to_support_when_mail_not_configured(client, A, monkeypatch):
    monkeypatch.setitem(A.app.config, "MAIL_SERVER", "")
    r = client.get("/forgot-password")
    assert r.status_code == 200 and b"mailto:" in r.data and b'name="email"' not in r.data


# ---------- إبطال الجلسات القديمة بعد تغيير كلمة السر ----------
def test_password_reset_logs_out_existing_sessions(make_user, ctx, A):
    uid = make_user()
    attacker = ctx.app.test_client()
    login(attacker)
    assert attacker.get("/exercise-image/1").status_code == 404           # مسجّل دخول (الصورة مش موجودة)
    import password_reset
    user = ctx.db.session.get(ctx.User, uid)
    token = password_reset.make_token(user, ctx.app.secret_key)
    victim = ctx.app.test_client()
    t = csrf_token(victim)
    victim.post(f"/reset-password/{token}", data={"password": "brand-new-pass-1", "confirm": "brand-new-pass-1", "csrf_token": t})
    new_request_context()
    assert attacker.get("/exercise-image/1").status_code == 302           # الجلسة القديمة اتبطلت


def test_admin_password_reset_also_invalidates_sessions(make_user, ctx):
    uid = make_user()
    make_user("boss@example.com", is_admin=True)
    user_client = ctx.app.test_client()
    login(user_client)
    assert user_client.get("/exercise-image/1").status_code == 404        # لسه مسجّل دخول
    admin = ctx.app.test_client()
    login(admin, "boss@example.com")
    with admin.session_transaction() as s:
        t = s["_csrf_token"]
    admin.post(f"/admin/reset-user-password/{uid}", data={"new_password": "admin-chosen-pass-1", "csrf_token": t})
    new_request_context()
    assert user_client.get("/exercise-image/1").status_code == 302


def test_reset_link_base_requires_site_url_on_render(monkeypatch, A):
    import auth
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.delenv("SITE_URL", raising=False)
    with A.app.test_request_context("/", base_url="http://evil.example"):
        assert auth._reset_link_base() is None                              # مفيش fallback على Host المزوّر
    monkeypatch.setenv("SITE_URL", "https://real.example/")
    with A.app.test_request_context("/", base_url="http://evil.example"):
        assert auth._reset_link_base() == "https://real.example"


def test_forgot_password_returns_same_response_for_known_and_unknown_email(client, make_user):
    make_user()
    t = csrf_token(client)
    a = client.post("/forgot-password", data={"email": "dr@example.com", "csrf_token": t})
    b = client.post("/forgot-password", data={"email": "ghost@example.com", "csrf_token": t})
    assert (a.status_code, a.headers["Location"]) == (b.status_code, b.headers["Location"])


def test_reset_email_is_sent_from_a_real_background_thread(client, make_user, A, monkeypatch):
    """هذا هو مسار الإنتاج: الرابط يتبني في الطلب، والإرسال في thread (كان بيفشل بـ url_for برّه الطلب)."""
    import threading
    import auth
    make_user()
    started = []
    real_thread = threading.Thread

    class Recording(real_thread):
        def start(self):
            started.append(self)
            super().start()

    monkeypatch.setattr(auth.threading, "Thread", Recording)
    monkeypatch.setitem(A.app.config, "FORCE_ASYNC_MAIL", True)
    t = csrf_token(client)
    with A.mail.record_messages() as outbox:
        assert client.post("/forgot-password", data={"email": "dr@example.com", "csrf_token": t}).status_code == 302
        for th in started:
            th.join(timeout=10)
    assert len(started) == 1
    assert len(outbox) == 1 and re.search(r"https?://\S+/reset-password/\S+", outbox[0].body)


def test_unknown_email_starts_no_thread_and_sends_nothing(client, make_user, A, monkeypatch):
    import auth
    started = []
    monkeypatch.setattr(auth.threading, "Thread", lambda *a, **k: started.append(1))
    monkeypatch.setitem(A.app.config, "FORCE_ASYNC_MAIL", True)
    t = csrf_token(client)
    with A.mail.record_messages() as outbox:
        client.post("/forgot-password", data={"email": "ghost@example.com", "csrf_token": t})
    assert started == [] and outbox == []


def test_info_logs_are_visible_and_report_the_reset_outcome(client, make_user, A, caplog):
    import logging
    assert A.app.logger.getEffectiveLevel() <= logging.INFO       # بدونها سطور INFO بتختفي على Render
    make_user()
    t = csrf_token(client)
    with caplog.at_level(logging.INFO, logger=A.app.logger.name):
        client.post("/forgot-password", data={"email": "ghost@example.com", "csrf_token": t})
        client.post("/forgot-password", data={"email": "dr@example.com", "csrf_token": t})
    text = caplog.text
    assert "no account: nothing sent" in text and "sending email" in text
    assert "ghost@example.com" not in text and "dr@example.com" not in text      # مفيش إيميلات في اللوج
