"""استعادة كلمة المرور: توكن موقّع ومحدود المدة، بدون تخزين أي حاجة في قاعدة البيانات.

التوكن بيحتوي على رقم المستخدم + بصمة من هاش كلمة السر الحالية. ده معناه إن التوكن
بيتبطل تلقائيًا بمجرد ما كلمة السر تتغيّر (يعني اللينك يشتغل مرة واحدة فقط).
"""
import hashlib

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SALT = "physio-password-reset"
MAX_AGE_SECONDS = 60 * 60  # ساعة واحدة


def _fingerprint(password_hash):
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:20]


def _serializer(secret_key):
    return URLSafeTimedSerializer(secret_key, salt=SALT)


def make_token(user, secret_key):
    return _serializer(secret_key).dumps({"uid": user.id, "pf": _fingerprint(user.password)})


def read_token(token, secret_key, get_user, max_age=MAX_AGE_SECONDS):
    """بيرجّع المستخدم لو التوكن سليم وما استُخدمش، وإلا None.

    get_user: دالة بتاخد user_id وترجّع المستخدم (أو None).
    """
    try:
        data = _serializer(secret_key).loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    user = get_user(data.get("uid"))
    if user is None or data.get("pf") != _fingerprint(user.password):
        return None
    return user


RESET_SUBJECT = "إعادة تعيين كلمة المرور - Physio Expert Pro"


def reset_email_body(link, minutes=MAX_AGE_SECONDS // 60):
    return (
        "أهلاً،\n\n"
        "وصلنا طلب لإعادة تعيين كلمة المرور لحسابك في Physio Expert Pro.\n"
        f"اضغط على الرابط التالي لاختيار كلمة مرور جديدة (صالح لمدة {minutes} دقيقة ولمرة واحدة):\n\n"
        f"{link}\n\n"
        "لو مطلبتش ده، تجاهل الرسالة وكلمة المرور الحالية هتفضل كما هي.\n"
    )
