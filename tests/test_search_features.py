"""ميزات البحث: الاقتراحات وتسجيل البحثات الفاشلة وتذكّر الدخول."""
import pytest

from conftest import csrf_token, login, new_request_context


@pytest.fixture(autouse=True)
def reset_suggest_cache(A):
    import pages
    pages._SUGGEST_CACHE.update(t=0, names=[])
    yield


def test_suggest_requires_login(client):
    assert client.get("/suggest?q=knee").status_code == 302


def test_suggest_needs_two_characters(client, make_user):
    make_user()
    login(client)
    assert client.get("/suggest?q=k").get_json() == []
    assert client.get("/suggest?q=").get_json() == []


def test_suggest_matches_protocols_and_clinical_library(client, make_user, ctx):
    make_user()
    ctx.db.session.add(ctx.Protocol(disease_name="Frozen Shoulder Test Protocol"))
    cond = ctx.CLINICAL_MODELS["ClinicalCondition"]
    ctx.db.session.add(cond(condition_id="zz-test", canonical_name={"en": "Zzqx Library Condition", "ar": "حالة اختبار"}, specialty="msk", record_relationship="primary"))
    ctx.db.session.commit()
    login(client)
    values = [x["value"] for x in client.get("/suggest?q=zzqx").get_json()]
    assert "Zzqx Library Condition" in values                    # كان بيتبلع بصمت في النسخة المرفوعة
    assert any("Frozen Shoulder Test" in x["value"] for x in client.get("/suggest?q=frozen%20shoulder").get_json())


def test_suggest_returns_at_most_eight(client, make_user, ctx):
    make_user()
    for i in range(12):
        ctx.db.session.add(ctx.Protocol(disease_name=f"Qwerty condition {i}"))
    ctx.db.session.commit()
    login(client)
    assert len(client.get("/suggest?q=qwerty").get_json()) == 8


def test_missed_searches_page_is_admin_only(client, make_user):
    make_user()
    login(client)
    assert client.get("/admin/missed-searches").status_code == 302


def test_search_with_no_result_is_logged_and_shown_to_admin(client, make_user, ctx, monkeypatch):
    import pages
    monkeypatch.setattr(pages, "search_protocol", lambda q, **kw: None)
    monkeypatch.setattr(pages, "find_clinical_protocol", lambda q, **kw: None)
    monkeypatch.setattr(pages, "ai_retrieve_or_generate", lambda q: (None, None))
    make_user(subscription_end=None)
    make_user("boss@example.com", is_admin=True)
    login(client)
    r = client.get("/?disease=Totally%20%20Unknown%20Thing")
    assert r.status_code == 200
    miss = ctx.db.session.query(ctx.SearchMiss).one()      # (عمود اسمه query بيغطي SearchMiss.query بتاع Flask-SQLAlchemy)
    assert miss.query == "totally unknown thing"                    # مسافات متطبّعة وحروف صغيرة
    admin = ctx.app.test_client()
    login(admin, "boss@example.com")
    page = admin.get("/admin/missed-searches")
    assert page.status_code == 200 and b"totally unknown thing" in page.data


def test_login_sets_a_remember_cookie(client, make_user):
    make_user()
    r = login(client)
    cookies = r.headers.getlist("Set-Cookie")
    assert any(c.startswith("remember_token=") and "HttpOnly" in c for c in cookies)


def test_remember_cookie_dies_after_password_change(make_user, ctx):
    """الكوكي المحفوظ مربوط بنفس بصمة الباسورد: تغيير الباسورد بيطرد الجلسات اللي فاكراني."""
    uid = make_user()
    c = ctx.app.test_client()
    login(c)
    import password_reset
    from werkzeug.security import generate_password_hash
    user = ctx.db.session.get(ctx.User, uid)
    user.password = generate_password_hash("changed-password-123", method="pbkdf2:sha256")
    ctx.db.session.commit()
    c.cookie_jar.clear() if hasattr(c, "cookie_jar") else None
    with c.session_transaction() as s:
        s.clear()                                                   # نفس حالة المتصفح بعد انتهاء الجلسة: يفضل الـ remember cookie بس
    new_request_context()
    assert c.get("/exercise-image/1").status_code == 302
