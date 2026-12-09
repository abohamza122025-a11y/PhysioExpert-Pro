"""تكامل Paymob (Intention API + Unified Checkout) مع التحقق من الـ HMAC.
مش بيشتغل إلا لما تضيف المتغيرات دي في Render (بعد فتح حساب تاجر عند Paymob):
  PAYMOB_SECRET_KEY, PAYMOB_PUBLIC_KEY, PAYMOB_HMAC_SECRET, PAYMOB_INTEGRATION_IDS (أرقام مفصولة بفاصلة)
اختياري: PAYMOB_BASE_URL (الافتراضي https://accept.paymob.com)
"""
import os
import hmac
import hashlib

BASE_URL = os.environ.get("PAYMOB_BASE_URL", "https://accept.paymob.com").rstrip("/")

# ترتيب الحقول المعتمد من Paymob لحساب HMAC في Transaction Processed Callback
HMAC_FIELDS = [
    "amount_cents", "created_at", "currency", "error_occured", "has_parent_transaction",
    "id", "integration_id", "is_3d_secure", "is_auth", "is_capture", "is_refunded",
    "is_standalone_payment", "is_voided", "order.id", "owner", "pending",
    "source_data.pan", "source_data.sub_type", "source_data.type", "success",
]


def configured():
    return all(os.environ.get(k) for k in
               ("PAYMOB_SECRET_KEY", "PAYMOB_PUBLIC_KEY", "PAYMOB_HMAC_SECRET", "PAYMOB_INTEGRATION_IDS"))


def _val(x):
    if x is True:
        return "true"
    if x is False:
        return "false"
    return "" if x is None else str(x)


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return cur


def compute_hmac(obj, secret):
    s = "".join(_val(_get(obj, f)) for f in HMAC_FIELDS)
    return hmac.new(secret.encode("utf-8"), s.encode("utf-8"), hashlib.sha512).hexdigest()


def verify_hmac(obj, hmac_param, secret):
    if not (obj and hmac_param and secret):
        return False
    return hmac.compare_digest(compute_hmac(obj, secret), str(hmac_param).lower())


def create_checkout(*, amount_egp, reference, email, first_name, item_name,
                    notification_url, redirection_url):
    """بيعمل Intention عند Paymob ويرجّع رابط صفحة الدفع الآمنة."""
    import requests
    cents = int(round(float(amount_egp) * 100))
    ids = [int(x) for x in os.environ["PAYMOB_INTEGRATION_IDS"].split(",") if x.strip()]
    phone = os.environ.get("PAYMOB_DEFAULT_PHONE", "NA")
    payload = {
        "amount": cents,
        "currency": "EGP",
        "payment_methods": ids,
        "items": [{"name": item_name, "amount": cents, "description": item_name, "quantity": 1}],
        "billing_data": {
            "first_name": first_name or "Customer", "last_name": "NA", "email": email,
            "phone_number": phone, "apartment": "NA", "floor": "NA", "street": "NA",
            "building": "NA", "city": "NA", "country": "EG", "state": "NA",
        },
        "customer": {"first_name": first_name or "Customer", "last_name": "NA", "email": email},
        "special_reference": reference,
        "extras": {"payment_ref": reference},
        "notification_url": notification_url,
        "redirection_url": redirection_url,
    }
    r = requests.post(
        f"{BASE_URL}/v1/intention/",
        json=payload,
        headers={"Authorization": f"Token {os.environ['PAYMOB_SECRET_KEY']}",
                 "Content-Type": "application/json"},
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    client_secret = data["client_secret"]
    url = (f"{BASE_URL}/unifiedcheckout/?publicKey={os.environ['PAYMOB_PUBLIC_KEY']}"
           f"&clientSecret={client_secret}")
    # رقم الأوردر اللي Paymob هيرجّعه موقّعًا في الـ webhook (order.id). لو الـ API ماردّش بيه بنرجّع None.
    order_id = data.get("intention_order_id") or (data.get("intention_detail") or {}).get("order_id")
    return url, (str(order_id) if order_id else None)
