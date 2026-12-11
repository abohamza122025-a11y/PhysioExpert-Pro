import re

import pytest
import requests

import mailer
from conftest import csrf_token


class FakeResp:
    def __init__(self, status=201, text="{}"):
        self.status_code, self.text = status, text


def test_api_disabled_without_key(monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    assert not mailer.api_enabled()
    monkeypatch.setenv("BREVO_API_KEY", "   ")
    assert not mailer.api_enabled()


def test_send_brevo_builds_the_expected_request(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "k-123")
    seen = {}

    def post(url, json, timeout, headers):
        seen.update(url=url, json=json, timeout=timeout, headers=headers)
        return FakeResp(201)
    mailer.send_brevo("Subj", ["a@x.com"], "Body", "me@x.com", post=post)
    assert seen["url"] == "https://api.brevo.com/v3/smtp/email" and seen["timeout"] == 15
    assert seen["headers"]["api-key"] == "k-123"
    assert seen["json"] == {"sender": {"email": "me@x.com", "name": "Physio Expert Pro"},
                            "to": [{"email": "a@x.com"}], "subject": "Subj", "textContent": "Body"}


def test_send_brevo_raises_on_api_error_without_leaking_the_key(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "super-secret-key")
    with pytest.raises(mailer.MailError) as e:
        mailer.send_brevo("s", ["a@x.com"], "b", "me@x.com", post=lambda *a, **k: FakeResp(401, '{"message":"Key not found"}'))
    assert "401" in str(e.value) and "super-secret-key" not in str(e.value)


def test_send_brevo_wraps_network_errors(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "k")

    def boom(*a, **k):
        raise requests.ConnectTimeout("timed out")
    with pytest.raises(mailer.MailError, match="ConnectTimeout"):
        mailer.send_brevo("s", ["a@x.com"], "b", "me@x.com", post=boom)


def test_reset_flow_uses_brevo_api_when_key_is_set(client, make_user, A, monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "k")
    monkeypatch.setitem(A.app.config, "MAIL_SERVER", "")          # SMTP مش متظبط خالص: الـ API وحده يكفي
    sent = []
    monkeypatch.setattr(mailer, "send_brevo", lambda subject, recipients, body, sender, **kw: sent.append((recipients, body, sender)))
    make_user()
    page = client.get("/forgot-password")
    assert b'name="email"' in page.data                          # الخانة بتظهر بالـ API بس
    t = csrf_token(client)
    client.post("/forgot-password", data={"email": "dr@example.com", "csrf_token": t})
    assert len(sent) == 1
    recipients, body, sender = sent[0]
    assert recipients == ["dr@example.com"] and sender == "noreply@test.local"
    assert re.search(r"https?://\S+/reset-password/\S+", body)


def test_provider_failure_is_logged_not_raised(client, make_user, A, monkeypatch, caplog):
    monkeypatch.setenv("BREVO_API_KEY", "k")

    def fail(*a, **k):
        raise mailer.MailError("Brevo API returned 401")
    monkeypatch.setattr(mailer, "send_brevo", fail)
    make_user()
    t = csrf_token(client)
    r = client.post("/forgot-password", data={"email": "dr@example.com", "csrf_token": t})
    assert r.status_code == 302                                    # المستخدم يشوف نفس الرسالة
    assert "Unable to send password reset email" in caplog.text and "401" in caplog.text


def test_payment_alert_goes_through_the_same_sender(A, monkeypatch):
    import payments
    monkeypatch.setenv("BREVO_API_KEY", "k")
    sent = []
    monkeypatch.setattr(mailer, "send_brevo", lambda subject, recipients, body, sender, **kw: sent.append((subject, recipients)))
    payments._alert_admin("Possible double charge", "details")
    assert sent == [("[Physio Expert Pro] Possible double charge", ["owner@test.local"])]
