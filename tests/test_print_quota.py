from datetime import datetime, timedelta

import pytest

from conftest import csrf_token, login


def subscriber(make_user, **kw):
    now = datetime.utcnow()
    defaults = dict(subscription_end=now + timedelta(days=20), subscribed_at=now - timedelta(days=2),
                    prints_cycle_start=now - timedelta(days=2))
    defaults.update(kw)
    return make_user(**defaults)


def authorize(client, title):
    with client.session_transaction() as s:
        t = s["_csrf_token"]
    return client.post("/print/authorize", data={"title": title, "csrf_token": t})


@pytest.fixture
def logged_in(client, make_user):
    def _go(**kw):
        subscriber(make_user, **kw)
        login(client)
        return client
    return _go


def test_anonymous_cannot_authorize_print(client):
    csrf_token(client)
    assert authorize(client, "ACL").status_code in (302, 401)


def test_trial_user_cannot_print(client, make_user):
    make_user()                       # حساب جديد = تجربة مجانية بس
    login(client)
    r = authorize(client, "ACL")
    assert r.status_code == 403 and r.get_json()["reason"] == "not_subscriber"


def test_first_24_hours_after_subscribing_blocks_printing(client, make_user):
    now = datetime.utcnow()
    make_user(subscription_end=now + timedelta(days=30), subscribed_at=now - timedelta(hours=2),
              prints_cycle_start=now - timedelta(hours=2))
    login(client)
    assert authorize(client, "ACL").status_code == 403


def test_five_included_prints_then_payment_required(logged_in):
    c = logged_in()
    for i in range(5):
        r = authorize(c, f"protocol {i}")
        assert r.status_code == 200 and r.get_json()["decision"] == "included"
    assert r.get_json()["remaining"] == 0
    blocked = authorize(c, "protocol 6")
    assert blocked.status_code == 402
    assert blocked.get_json() == {"ok": False, "reason": "quota_exhausted", "price": 50}


def test_reprinting_same_protocol_is_free_and_not_counted(logged_in):
    c = logged_in()
    assert authorize(c, "ACL").get_json()["decision"] == "included"
    again = authorize(c, "  acl ")                      # نفس الاسم بمسافات/حروف مختلفة
    assert again.get_json()["decision"] == "reprint" and again.get_json()["remaining"] == 4


def test_reprint_is_still_free_after_quota_is_exhausted(logged_in):
    c = logged_in()
    for i in range(5):
        authorize(c, f"p{i}")
    assert authorize(c, "p0").status_code == 200
    assert authorize(c, "brand new").status_code == 402


def test_extra_credit_is_consumed_once(logged_in, ctx):
    c = logged_in(extra_prints=1)
    for i in range(5):
        authorize(c, f"p{i}")
    r = authorize(c, "p-extra")
    assert r.status_code == 200 and r.get_json()["decision"] == "extra" and r.get_json()["extra"] == 0
    assert authorize(c, "p-extra-2").status_code == 402


def test_new_cycle_resets_the_five_prints(logged_in, ctx):
    c = logged_in()
    for i in range(5):
        authorize(c, f"p{i}")
    assert authorize(c, "p-next").status_code == 402
    user = ctx.User.query.first()
    user.prints_cycle_start = datetime.utcnow() + timedelta(seconds=1)    # تجديد الاشتراك
    ctx.db.session.commit()
    assert authorize(c, "p-next").status_code == 200


def test_admin_prints_are_unlimited_and_not_logged(client, make_user, ctx):
    make_user("boss@example.com", is_admin=True)
    login(client, "boss@example.com")
    for i in range(8):
        assert authorize(client, f"p{i}").status_code == 200
    assert ctx.PrintLog.query.count() == 0


def test_missing_title_is_a_bad_request(logged_in):
    c = logged_in()
    r = authorize(c, "   ")
    assert r.status_code == 400


def test_print_requires_csrf(logged_in):
    c = logged_in()
    assert c.post("/print/authorize", data={"title": "ACL"}).status_code == 400
