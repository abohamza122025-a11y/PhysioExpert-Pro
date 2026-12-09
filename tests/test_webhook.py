from datetime import datetime, timedelta

import pytest

from conftest import signed_webhook, webhook_obj


@pytest.fixture
def pending_payment(ctx, make_user):
    uid = make_user()
    p = ctx.Payment(user_id=uid, kind="subscription", amount_egp=150, status="pending")
    ctx.db.session.add(p)
    ctx.db.session.commit()
    return uid, p.id


def fresh(ctx, model, pk):
    ctx.db.session.expire_all()
    return ctx.db.session.get(model, pk)


def events(ctx):
    ctx.db.session.expire_all()
    return ctx.WebhookEvent.query.order_by(ctx.WebhookEvent.id).all()


@pytest.fixture
def alerts(A, monkeypatch):
    import payments   # الدوال بقت في payments.py، فالـ patch لازم يتعمل هناك
    sent = []
    monkeypatch.setattr(payments, "_alert_admin", lambda subject, body: sent.append(subject))
    return sent


def test_bad_hmac_is_rejected_and_nothing_changes(client, ctx, pending_payment):
    uid, pid = pending_payment
    r = client.post("/webhooks/paymob?hmac=deadbeef", json={"obj": webhook_obj(f"pep-{pid}")})
    assert r.status_code == 403
    assert fresh(ctx, ctx.Payment, pid).status == "pending"
    assert events(ctx) == []


def test_missing_hmac_is_rejected(client, pending_payment):
    _, pid = pending_payment
    assert client.post("/webhooks/paymob", json={"obj": webhook_obj(f"pep-{pid}")}).status_code == 403


def test_successful_payment_activates_subscription(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    r = signed_webhook(client, webhook_obj(f"pep-{pid}", amount_cents=15000, txn_id=555))
    assert r.status_code == 200
    pay = fresh(ctx, ctx.Payment, pid)
    user = fresh(ctx, ctx.User, uid)
    assert pay.status == "paid" and pay.provider_txn_id == "555" and pay.paid_at
    assert user.is_paid and user.subscription_end > datetime.utcnow() + timedelta(days=29)
    ev = events(ctx)
    assert [e.outcome for e in ev] == ["applied"] and not ev[0].needs_attention
    assert alerts == []


def test_duplicate_webhook_does_not_extend_twice(client, ctx, pending_payment):
    uid, pid = pending_payment
    obj = webhook_obj(f"pep-{pid}", txn_id=777)
    signed_webhook(client, obj)
    end_after_first = fresh(ctx, ctx.User, uid).subscription_end
    r = signed_webhook(client, obj)
    assert r.status_code == 200 and r.get_json().get("duplicate") is True
    assert fresh(ctx, ctx.User, uid).subscription_end == end_after_first
    assert [e.outcome for e in events(ctx)] == ["applied", "duplicate"]


def test_amount_mismatch_is_flagged_and_not_activated(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    r = signed_webhook(client, webhook_obj(f"pep-{pid}", amount_cents=100))
    assert r.status_code == 200
    assert fresh(ctx, ctx.Payment, pid).status == "pending"
    assert not fresh(ctx, ctx.User, uid).is_paid
    ev = events(ctx)[0]
    assert ev.outcome == "amount_mismatch" and ev.needs_attention
    assert alerts == ["Payment amount mismatch"]


def test_wrong_currency_is_flagged(client, ctx, pending_payment, alerts):
    _, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}", currency="USD"))
    assert events(ctx)[0].outcome == "amount_mismatch"


def test_success_for_unknown_payment_raises_alert(client, ctx, alerts):
    r = signed_webhook(client, webhook_obj("pep-99999"))
    assert r.status_code == 200
    ev = events(ctx)[0]
    assert ev.outcome == "no_payment" and ev.needs_attention
    assert alerts == ["Payment received but no matching record"]


def test_foreign_reference_is_ignored_quietly(client, ctx, alerts):
    signed_webhook(client, webhook_obj("someone-elses-order"))
    assert events(ctx)[0].outcome == "ignored" and alerts == []


def test_failed_payment_is_marked_failed(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}", success=False, pending=False))
    assert fresh(ctx, ctx.Payment, pid).status == "failed"
    assert not fresh(ctx, ctx.User, uid).is_paid
    assert events(ctx)[0].outcome == "failed" and alerts == []


def test_pending_transaction_changes_nothing(client, ctx, pending_payment):
    uid, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}", success=False, pending=True))
    assert fresh(ctx, ctx.Payment, pid).status == "pending"
    assert events(ctx)[0].outcome == "pending"


def test_refund_is_flagged_for_manual_review(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}", refunded=True))
    ev = events(ctx)[0]
    assert ev.outcome == "refunded" and ev.needs_attention
    assert not fresh(ctx, ctx.User, uid).is_paid           # مفيش تفعيل على refund
    assert alerts == ["Refund or void reported by Paymob"]


def test_apply_error_returns_500_so_paymob_retries(client, ctx, pending_payment, alerts, monkeypatch, A):
    uid, pid = pending_payment

    def boom(pay):
        raise RuntimeError("db hiccup")
    import payments
    monkeypatch.setattr(payments, "_apply_payment", boom)
    r = signed_webhook(client, webhook_obj(f"pep-{pid}"))
    assert r.status_code == 500
    assert fresh(ctx, ctx.Payment, pid).status == "pending"      # اتراجع، ينفع الإعادة
    ev = events(ctx)[0]
    assert ev.outcome == "apply_error" and ev.needs_attention
    assert alerts == ["Failed to apply a successful payment"]


def test_extra_print_payment_adds_credit(client, ctx, make_user):
    uid = make_user(subscription_end=datetime.utcnow() + timedelta(days=10))
    p = ctx.Payment(user_id=uid, kind="extra_print", amount_egp=50)
    ctx.db.session.add(p)
    ctx.db.session.commit()
    signed_webhook(client, webhook_obj(f"pep-{p.id}", amount_cents=5000, txn_id=42))
    assert fresh(ctx, ctx.User, uid).extra_prints == 1


# ---------- كشف الحالات الشاذة ----------
def test_anomaly_detector_finds_paid_but_inactive_and_stale_pending(ctx, make_user):
    uid = make_user("a@example.com")
    now = datetime.utcnow()
    ctx.db.session.add(ctx.Payment(user_id=uid, kind="subscription", amount_egp=150, status="paid",
                                   provider="paymob", paid_at=now))          # اتدفع بس الاشتراك مش مفعّل
    ctx.db.session.add(ctx.Payment(user_id=uid, kind="subscription", amount_egp=150, status="pending",
                                   provider="paymob", created_at=now - timedelta(hours=3)))
    ctx.db.session.add(ctx.Payment(user_id=uid, kind="subscription", amount_egp=150, status="pending",
                                   provider="paymob", created_at=now - timedelta(minutes=5)))   # لسه جديدة
    ctx.db.session.commit()
    evs, not_activated, stale = ctx.payment_anomalies()
    assert len(not_activated) == 1 and len(stale) == 1 and evs == []


def test_admin_can_resolve_event_and_alert_page_lists_it(client, ctx, make_user):
    make_user("boss@example.com", is_admin=True)
    from conftest import login, csrf_token
    login(client, "boss@example.com")
    signed_webhook(client, webhook_obj("pep-424242"))              # no_payment
    page = client.get("/admin/payments")
    assert page.status_code == 200 and b"no_payment" in page.data
    ev_id = events(ctx)[0].id
    with client.session_transaction() as s:
        t = s["_csrf_token"]
    assert client.post(f"/admin/payments/resolve/{ev_id}", data={"csrf_token": t}).status_code == 302
    assert events(ctx)[0].resolved is True
    assert ctx.payment_anomalies()[0] == []


# ---------- ربط الـ webhook بالطلب الصح (مراجعة مستقلة لقت إن الـ reference مش موقّع) ----------
def test_order_id_mismatch_blocks_activation(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    p = ctx.db.session.get(ctx.Payment, pid)
    p.provider_order_id = "999"                     # الأوردر اللي اتفتح عند Paymob لهذا الطلب
    ctx.db.session.commit()
    signed_webhook(client, webhook_obj(f"pep-{pid}"))      # الـ payload موقّع لكن order.id = 77
    assert fresh(ctx, ctx.Payment, pid).status == "pending" and not fresh(ctx, ctx.User, uid).is_paid
    ev = events(ctx)[0]
    assert ev.outcome == "order_mismatch" and ev.needs_attention
    assert alerts == ["Webhook order mismatch"]


def test_matching_order_id_activates(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    p = ctx.db.session.get(ctx.Payment, pid)
    p.provider_order_id = "77"
    ctx.db.session.commit()
    signed_webhook(client, webhook_obj(f"pep-{pid}"))
    assert fresh(ctx, ctx.User, uid).is_paid and alerts == []


def test_order_id_is_recorded_from_first_valid_webhook(client, ctx, pending_payment):
    _, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}"))
    assert fresh(ctx, ctx.Payment, pid).provider_order_id == "77"


def test_second_successful_txn_on_paid_payment_is_flagged_as_double_charge(client, ctx, pending_payment, alerts):
    uid, pid = pending_payment
    signed_webhook(client, webhook_obj(f"pep-{pid}", txn_id=1))
    end = fresh(ctx, ctx.User, uid).subscription_end
    r = signed_webhook(client, webhook_obj(f"pep-{pid}", txn_id=2))
    assert r.status_code == 200
    assert fresh(ctx, ctx.User, uid).subscription_end == end            # مفيش تمديد تاني
    assert events(ctx)[-1].outcome == "double_charge" and events(ctx)[-1].needs_attention
    assert alerts == ["Possible double charge"]


def test_txn_id_used_by_another_payment_is_flagged_not_retried_forever(client, ctx, make_user, pending_payment, alerts):
    uid, pid = pending_payment
    other = make_user("other@example.com")
    p2 = ctx.Payment(user_id=other, kind="subscription", amount_egp=150)
    ctx.db.session.add(p2)
    ctx.db.session.commit()
    signed_webhook(client, webhook_obj(f"pep-{pid}", txn_id=5))
    r = signed_webhook(client, webhook_obj(f"pep-{p2.id}", txn_id=5))   # نفس العملية معاد استخدامها لطلب تاني
    assert r.status_code == 200                                         # مش 500: Paymob ماتعيدش للأبد
    assert fresh(ctx, ctx.Payment, p2.id).status == "pending" and not fresh(ctx, ctx.User, other).is_paid
    ev = events(ctx)[-1]
    assert ev.outcome == "duplicate_txn" and ev.payment_id == p2.id
    assert alerts == ["Transaction id already used"]


def test_apply_error_event_is_linked_to_the_payment(client, ctx, pending_payment, alerts, monkeypatch):
    import payments
    uid, pid = pending_payment
    monkeypatch.setattr(payments, "_apply_payment", lambda pay: (_ for _ in ()).throw(RuntimeError("x")))
    signed_webhook(client, webhook_obj(f"pep-{pid}"))
    assert events(ctx)[0].payment_id == pid
