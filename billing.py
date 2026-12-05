"""قواعد الأسعار والطباعة (دوال بسيطة بدون قاعدة بيانات عشان تتختبر لوحدها)."""

PRICE_REGULAR_EGP = 150   # الاشتراك الشهري العادي
PRICE_STUDENT_EGP = 100   # سعر الطلبة بعد اعتماد إثبات الطالب
EXTRA_PRINT_EGP = 50      # سعر طباعة بروتوكول زيادة
INCLUDED_PRINTS = 5       # عدد الطباعات المشمولة في كل دورة اشتراك


def subscription_price(is_student):
    return PRICE_STUDENT_EGP if is_student else PRICE_REGULAR_EGP


def print_decision(*, subscriber, already_printed, used, extra_credits, included=INCLUDED_PRINTS):
    """
    يقرر إيه اللي يحصل لما المستخدم يدوس طباعة:
      not_subscriber  : مش مشترك -> ممنوع
      reprint         : نفس البروتوكول اتطبع قبل كده في الدورة دي -> مجاني (مش بيتحسب)
      included        : من الخمس طباعات المشمولة
      extra           : من رصيد الطباعات الإضافية المدفوعة
      quota_exhausted : خلصت الطباعات -> لازم يشتري طباعة بـ EXTRA_PRINT_EGP
    """
    if not subscriber:
        return "not_subscriber"
    if already_printed:
        return "reprint"
    if used < included:
        return "included"
    if extra_credits and extra_credits > 0:
        return "extra"
    return "quota_exhausted"


def remaining_included(used, included=INCLUDED_PRINTS):
    return max(included - used, 0)
