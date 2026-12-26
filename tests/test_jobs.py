from datetime import datetime, timedelta

import pytest
from conftest import login


class Outbox:
    def __init__(self, fail_for=()):
        self.sent, self.fail_for = [], set(fail_for)

    def __call__(self, subject, recipients, body):
        if recipients[0] in self.fail_for:
            raise RuntimeError('smtp down')
        self.sent.append((subject, recipients[0], body))


NOW = datetime(2026, 12, 26, 10, 0, 0)


def test_renewal_reminder_once_per_cycle(ctx, make_user):
    import jobs
    soon = make_user(email="soon@example.com", subscription_end=NOW + timedelta(days=3))
    make_user(email="later@example.com", subscription_end=NOW + timedelta(days=20))
    make_user(email="expired@example.com", subscription_end=NOW - timedelta(days=1))
    make_user(email="adm@example.com", is_admin=True, subscription_end=NOW + timedelta(days=2))
    make_user(email="trial@example.com")
    box = Outbox()
    r = jobs.send_renewal_reminders(now=NOW, send=box)
    assert r == {'sent': 1, 'failed': 0}
    assert [m[1] for m in box.sent] == ["soon@example.com"]
    assert "جدّد" in box.sent[0][2] and "150" in box.sent[0][2] and "2026-12-29" in box.sent[0][2]
    # تاني مرة: مفيش تكرار
    assert jobs.send_renewal_reminders(now=NOW + timedelta(hours=5), send=box)['sent'] == 0
    assert len(box.sent) == 1
    # جدّد (الدورة الجاية): ينتبه تاني قبل نهايتها
    u = ctx.User.query.filter_by(email="soon@example.com").first()
    u.subscription_end = NOW + timedelta(days=33)
    ctx.db.session.commit()
    assert jobs.send_renewal_reminders(now=NOW + timedelta(days=28), send=box)['sent'] == 1


def test_renewal_failure_is_retried(ctx, make_user):
    import jobs
    make_user(email="a@example.com", subscription_end=NOW + timedelta(days=2))
    make_user(email="b@example.com", subscription_end=NOW + timedelta(days=4))
    box = Outbox(fail_for={"a@example.com"})
    assert jobs.send_renewal_reminders(now=NOW, send=box) == {'sent': 1, 'failed': 1}
    box.fail_for.clear()
    assert jobs.send_renewal_reminders(now=NOW, send=box) == {'sent': 1, 'failed': 0}
    assert sorted(m[1] for m in box.sent) == ["a@example.com", "b@example.com"]


def test_weekly_report_content_and_idempotence(ctx, make_user, monkeypatch):
    import jobs
    monkeypatch.setenv("ADMIN_ALERT_EMAIL", "owner@example.com")
    u = make_user(email="new@example.com", created_at=NOW - timedelta(days=2), subscribed_at=NOW - timedelta(days=1), subscription_end=NOW + timedelta(days=29))
    ctx.db.session.add(ctx.SearchMiss(query="rare thing", user_id=u, created_at=NOW - timedelta(days=1)))
    ctx.db.session.add(ctx.SearchMiss(query="rare thing", user_id=u, created_at=NOW - timedelta(days=2)))
    ctx.db.session.add(ctx.SearchLog(user_id=u, query="x", found=True, created_at=NOW - timedelta(days=1)))
    ctx.db.session.add(ctx.Protocol(disease_name="Zz Condition", category="c"))
    ctx.db.session.commit()
    box = Outbox()
    r = jobs.send_weekly_report(now=NOW, send=box)
    assert r == {'sent': True, 'to': 'owner@example.com'}
    body = box.sent[0][2]
    assert "new@example.com" in body and "rare thing (2)" in body and "Zz Condition" in body
    assert "اشتراكات مدفوعة جديدة: 1" in body
    assert jobs.send_weekly_report(now=NOW + timedelta(days=1), send=box).get('skipped')
    assert len(box.sent) == 1
    assert jobs.send_weekly_report(now=NOW + timedelta(days=1), send=box, force=True)['sent']
    assert jobs.send_weekly_report(now=NOW + timedelta(days=8), send=box)["sent"]   # بعد أسبوع تاني


def test_cron_endpoint_token(client, ctx, monkeypatch):
    assert client.get("/internal/cron/daily").status_code == 404                 # من غير CRON_TOKEN
    monkeypatch.setenv("CRON_TOKEN", "x" * 24)
    assert client.get("/internal/cron/daily").status_code == 404
    assert client.get("/internal/cron/daily?token=wrong").status_code == 404
    r = client.get("/internal/cron/daily?token=" + "x" * 24)
    assert r.status_code == 200 and r.get_json()["ok"] is True and "renewals" in r.get_json()
    assert client.get("/internal/cron/daily", headers={"X-Cron-Token": "x" * 24}).status_code == 200
    monkeypatch.setenv("CRON_TOKEN", "short")
    assert client.get("/internal/cron/daily?token=short").status_code == 404     # توكن ضعيف مرفوض


def test_admin_jobs_page_access(client, make_user):
    make_user(email="u1@example.com")
    login(client, email="u1@example.com")
    assert client.get("/admin/jobs").status_code in (302, 403)
    client.post("/logout")
    make_user(email="boss@example.com", is_admin=True)
    login(client, email="boss@example.com")
    r = client.get("/admin/jobs")
    assert r.status_code == 200 and "التقرير الأسبوعي" in r.get_data(as_text=True)
