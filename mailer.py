"""إرسال الإيميل عبر Brevo API (HTTPS). مفيد لأن Render المجاني بيمنع منافذ SMTP.

لو BREVO_API_KEY متظبط بنستخدم الـ API، وإلا بنرجع لـ SMTP (Flask-Mail).
المرسِل (MAIL_DEFAULT_SENDER) لازم يكون مؤكَّد (Verified) في Brevo: Senders, Domains & Dedicated IPs ← Senders.
"""
import os

import requests

BREVO_URL = "https://api.brevo.com/v3/smtp/email"
SENDER_NAME = "Physio Expert Pro"


class MailError(RuntimeError):
    pass


def api_enabled():
    return bool(os.environ.get("BREVO_API_KEY", "").strip())


def send_brevo(subject, recipients, body, sender, post=requests.post, timeout=15):
    """بيرفع الرسالة لـ Brevo. بيرمي MailError لو Brevo رفضها (بدون ما يطبع المفتاح)."""
    key = os.environ.get("BREVO_API_KEY", "").strip()
    if not key:
        raise MailError("BREVO_API_KEY is not set")
    payload = {
        "sender": {"email": sender, "name": SENDER_NAME},
        "to": [{"email": r} for r in recipients],
        "subject": subject,
        "textContent": body,
    }
    try:
        resp = post(BREVO_URL, json=payload, timeout=timeout,
                    headers={"api-key": key, "accept": "application/json", "content-type": "application/json"})
    except requests.RequestException as exc:
        raise MailError(f"Brevo API request failed: {type(exc).__name__}: {exc}") from exc
    if resp.status_code >= 300:
        raise MailError(f"Brevo API returned {resp.status_code}: {resp.text[:300]}")
    return resp
