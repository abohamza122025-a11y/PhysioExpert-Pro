"""إعداد الاختبارات: قاعدة SQLite مؤقتة، إيميل مكتوم، وrate limiting مقفول افتراضيًا."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="physio-tests-")
os.environ.pop("RENDER", None)
os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_TMP}/test.db",   # TEST_DATABASE_URL لتجربة Postgres حقيقي
    MAIL_SUPPRESS_SEND="1",
    MAIL_SERVER="smtp.test.local",
    MAIL_DEFAULT_SENDER="noreply@test.local",
    PAYMOB_HMAC_SECRET="test-hmac-secret",
    ADMIN_ALERT_EMAIL="owner@test.local",
)
os.environ.pop("GEMINI_API_KEY", None)

import pytest  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import paymob  # noqa: E402

PASSWORD = "correct-horse-battery"


@pytest.fixture(scope="session")
def A():
    import app as app_module
    app_module.app.config.update(TESTING=True)
    app_module.limiter.enabled = False      # الـ rate limit مقفول إلا في اختبار الـ limiter نفسه
    return app_module


@pytest.fixture
def ctx(A):
    """قاعدة نضيفة لكل اختبار + app context."""
    with A.app.app_context():
        A.db.drop_all()
        A.db.create_all()
        yield A
        A.db.session.remove()


@pytest.fixture
def make_user(ctx):
    def _make(email="dr@example.com", password=PASSWORD, **fields):
        u = ctx.User(email=email, password=generate_password_hash(password, method="pbkdf2:sha256"), **fields)
        ctx.db.session.add(u)
        ctx.db.session.commit()
        return u.id
    return _make


@pytest.fixture
def client(ctx):
    return ctx.app.test_client()


def csrf_token(client):
    """بيجيب CSRF token صالح للجلسة الحالية."""
    client.get("/login")
    with client.session_transaction() as s:
        return s["_csrf_token"]


def login(client, email="dr@example.com", password=PASSWORD):
    t = csrf_token(client)
    return client.post("/login", data={"email": email, "password": password, "csrf_token": t})


def signed_webhook(client, obj, secret="test-hmac-secret"):
    sig = paymob.compute_hmac(obj, secret)
    return client.post(f"/webhooks/paymob?hmac={sig}", json={"obj": obj})


def webhook_obj(ref, *, amount_cents=15000, txn_id=1001, success=True, pending=False,
                currency="EGP", refunded=False, voided=False):
    return {
        "amount_cents": amount_cents, "created_at": "2026-12-08T10:00:00.000000", "currency": currency,
        "error_occured": False, "has_parent_transaction": False, "id": txn_id, "integration_id": 1,
        "is_3d_secure": True, "is_auth": False, "is_capture": False, "is_refunded": refunded,
        "is_standalone_payment": True, "is_voided": voided, "order": {"id": 77, "merchant_order_id": ref},
        "owner": 5, "pending": pending, "source_data": {"pan": "2346", "sub_type": "Visa", "type": "card"},
        "success": success,
    }


def new_request_context():
    """الـ fixture شايل app context واحد طول الاختبار، وFlask-Login بيكاش المستخدم في g.
    في الإنتاج كل طلب له context لوحده، فبنمسح الكاش يدويًا عشان نحاكي ده."""
    from flask import g
    g.pop("_login_user", None)
