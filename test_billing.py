import json, hmac, hashlib
from billing import *
import paymob

# --- الأسعار ---
assert subscription_price(True) == 100 and subscription_price(False) == 150
assert EXTRA_PRINT_EGP == 50 and INCLUDED_PRINTS == 5

# --- قرار الطباعة ---
d = lambda **k: print_decision(**{**dict(subscriber=True, already_printed=False, used=0, extra_credits=0), **k})
assert d(subscriber=False) == "not_subscriber"
assert d() == "included"
assert d(used=4) == "included"                    # الطباعة الخامسة لسه مشمولة
assert d(used=5) == "quota_exhausted"             # السادسة محتاجة دفع
assert d(used=5, extra_credits=1) == "extra"
assert d(used=5, already_printed=True) == "reprint"   # إعادة طباعة نفس البروتوكول مجانية
assert d(subscriber=False, already_printed=True) == "not_subscriber"
assert remaining_included(3) == 2 and remaining_included(9) == 0

# --- HMAC: نبني callback تجريبي ونحسب التوقيع بشكل مستقل ثم نتحقق ---
obj = {"amount_cents": 15000, "created_at": "2026-12-05T10:00:00.123456", "currency": "EGP",
       "error_occured": False, "has_parent_transaction": False, "id": 99887766, "integration_id": 123,
       "is_3d_secure": True, "is_auth": False, "is_capture": False, "is_refunded": False,
       "is_standalone_payment": True, "is_voided": False, "order": {"id": 555}, "owner": 42,
       "pending": False, "source_data": {"pan": "2346", "sub_type": "MasterCard", "type": "card"},
       "success": True}
expected_str = ("15000" "2026-12-05T10:00:00.123456" "EGP" "false" "false" "99887766" "123" "true" "false"
                "false" "false" "true" "false" "555" "42" "false" "2346" "MasterCard" "card" "true")
sig = hmac.new(b"secret123", expected_str.encode(), hashlib.sha512).hexdigest()
assert paymob.compute_hmac(obj, "secret123") == sig
assert paymob.verify_hmac(obj, sig, "secret123")
assert not paymob.verify_hmac(obj, sig, "wrong")
tampered = json.loads(json.dumps(obj)); tampered["amount_cents"] = 100
assert not paymob.verify_hmac(tampered, sig, "secret123")      # تغيير المبلغ يكسر التوقيع
assert not paymob.verify_hmac(obj, "", "secret123")
print("ALL TESTS PASSED")
