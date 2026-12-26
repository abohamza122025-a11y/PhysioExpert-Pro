from datetime import datetime, timedelta

from conftest import csrf_token, login


def test_favorites_toggle_and_library(client, ctx, make_user):
    make_user(email="a@example.com", subscription_end=datetime.utcnow() + timedelta(days=20))
    make_user(email="b@example.com", subscription_end=datetime.utcnow() + timedelta(days=20))
    login(client, email="a@example.com")
    t = csrf_token(client)
    r = client.post("/favorites/toggle", data={"csrf_token": t, "name": "Knee Osteoarthritis"}, headers={"X-Requested-With": "fetch"})
    assert r.get_json() == {"ok": True, "favorite": True}
    # نفس الاسم بحروف مختلفة = نفس المفضلة (يتشال)
    r = client.post("/favorites/toggle", data={"csrf_token": t, "name": "knee  osteoarthritis"}, headers={"X-Requested-With": "fetch"})
    assert r.get_json()["favorite"] is False
    client.post("/favorites/toggle", data={"csrf_token": t, "name": "Stroke"}, headers={"X-Requested-With": "fetch"})
    page = client.get("/my-library").get_data(as_text=True)
    assert "Stroke" in page and "Knee Osteoarthritis" not in page
    # مفضلة مستخدم تاني مش بتظهر
    client.post("/logout", data={"csrf_token": csrf_token(client)})
    login(client, email="b@example.com")
    assert "Stroke" not in client.get("/my-library").get_data(as_text=True)
    assert client.post("/favorites/toggle", data={"csrf_token": csrf_token(client), "name": ""}).status_code == 400


def test_favorites_need_login(client):
    assert client.get("/my-library").status_code in (302, 401)
    assert client.post("/favorites/toggle", data={"csrf_token": csrf_token(client), "name": "x"}).status_code in (302, 401)


def test_history_dedupes_and_clears(client, ctx, make_user):
    uid = make_user(email="h@example.com", subscription_end=datetime.utcnow() + timedelta(days=20))
    other = make_user(email="o@example.com")
    now = datetime.utcnow()
    for i, (q, found, uid_) in enumerate([("Stroke", True, uid), ("stroke", True, uid), ("zzz", False, uid), ("Secret", True, other)]):
        ctx.db.session.add(ctx.SearchLog(user_id=uid_, query=q, found=found, created_at=now - timedelta(minutes=10 - i)))
    ctx.db.session.commit()
    from account import recent_searches
    got = [h["query"] for h in recent_searches(uid, limit=10)]
    assert got == ["zzz", "stroke"]                              # من غير تكرار، وبحثات غيره مش ظاهرة
    login(client, email="h@example.com")
    page = client.get("/my-library").get_data(as_text=True)
    assert "zzz" in page and "Secret" not in page
    client.post("/my-library/clear-history", data={"csrf_token": csrf_token(client)})
    assert recent_searches(uid) == []
    assert recent_searches(other)                                  # مسح سجله بس
    assert ctx.db.session.query(ctx.SearchLog).filter_by(user_id=uid).count() == 3   # البيانات لسه موجودة للإحصائيات


def test_home_shows_chips_and_renewal_banner(client, ctx, make_user):
    uid = make_user(email="c@example.com", subscription_end=datetime.utcnow() + timedelta(days=3, hours=1))
    ctx.db.session.add(ctx.Favorite(user_id=uid, key="stroke", name="Stroke"))
    ctx.db.session.add(ctx.SearchLog(user_id=uid, query="acl", found=True, matched="ACL Reconstruction"))
    ctx.db.session.commit()
    login(client, email="c@example.com")
    html = client.get("/").get_data(as_text=True)
    assert "renew-bar" in html and "جدّد الاشتراك" in html
    assert "مفضلتي" in html and "disease=Stroke" in html and "disease=acl" in html
    # مشترك لسه قدامه وقت كتير: مفيش بانر
    u = ctx.User.query.filter_by(email="c@example.com").first()
    u.subscription_end = datetime.utcnow() + timedelta(days=25)
    ctx.db.session.commit()
    assert 'class="card no-print renew-bar"' not in client.get("/").get_data(as_text=True)


def test_hep_sheet_is_bidi_safe(client, ctx, make_user):
    """ورقة البرنامج المنزلي المطبوعة: القيم العربية جوه <bdi>/dir=auto والفوتر العربي منفصل بـ RTL."""
    make_user(email="p@example.com", subscription_end=datetime.utcnow() + timedelta(days=25))
    login(client, email="p@example.com")
    ctx.db.session.add(ctx.Protocol(disease_name="Zz Knee", category="c", exercises_list="<ul><li><b>Squat</b> - ببطء.</li></ul>"))
    ctx.db.session.commit()
    html = client.get("/?disease=Zz Knee").get_data(as_text=True)
    assert "metaRow(" in html and "hp-foot-ar" in html and "ins.dir = 'auto'" in html
