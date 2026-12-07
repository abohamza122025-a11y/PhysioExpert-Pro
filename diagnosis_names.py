# -*- coding: utf-8 -*-
"""أسماء التشخيصات: العرض دايمًا بالإنجليزي وبجانبه الاسم العربي بين قوسين.
البحث بيفضل شغال بالعربي أو الإنجليزي أو الكلمات المفتاحية (ده في app.py)، ودي بس لعرض العنوان.
"""
import re

# اسم إنجليزي أساسي (بدون الأقواس) -> الاسم العربي
AR_NAMES = {
    "ACL Reconstruction": "إعادة بناء الرباط الصليبي الأمامي",
    "ACL Reconstruction Rehab": "تأهيل إعادة بناء الرباط الصليبي الأمامي",
    "ACL Reconstruction Rehabilitation": "تأهيل إعادة بناء الرباط الصليبي الأمامي",
    "Achilles Tendinitis": "التهاب وتر أخيل",
    "Achilles Tendinopathy": "اعتلال وتر أخيل",
    "Adductor Tendinopathy": "اعتلال وتر العضلات المقرّبة",
    "Adhesive Capsulitis": "الكتف المتجمد - التهاب المحفظة الالتصاقي",
    "Adolescent Idiopathic Scoliosis": "الجنف مجهول السبب لدى المراهقين",
    "Ankle Sprain": "التواء الكاحل",
    "Ankle Sprain - Sports": "التواء الكاحل الرياضي",
    "Anterior Shoulder Instability": "عدم ثبات الكتف الأمامي",
    "Bankart Repair": "إصلاح إصابة بانكارت - خلع الكتف",
    "Bell's Palsy": "شلل الوجه النصفي - شلل بيل",
    "Bicipital Tendinitis": "التهاب وتر العضلة ذات الرأسين",
    "Burn Injury": "إصابات الحروق",
    "CABG Rehabilitation": "تأهيل ما بعد جراحة تحويل مسار الشريان التاجي",
    "Carpal Tunnel Syndrome": "متلازمة النفق الرسغي",
    "Cerebral Palsy": "الشلل الدماغي",
    "Cervical Radiculopathy": "اعتلال الجذور العصبية العنقية",
    "Chronic Heart Failure": "قصور القلب المزمن",
    "Chronic Obstructive Pulmonary Disease": "مرض الانسداد الرئوي المزمن",
    "Cystic Fibrosis": "التليف الكيسي",
    "De Quervain's Tenosynovitis": "التهاب غمد الوتر عند الإبهام - دي كيرفان",
    "Developmental Delay": "التأخر النمائي",
    "Diabetic Peripheral Neuropathy": "اعتلال الأعصاب الطرفية السكري",
    "Diastasis Recti": "انفصال عضلات البطن المستقيمة",
    "Duchenne Muscular Dystrophy": "الحثل العضلي دوشين",
    "ESRD & Hemodialysis Rehabilitation": "تأهيل الفشل الكلوي في مرحلته الأخيرة والغسيل الكلوي",
    "Fall Risk in Older Adults": "خطر السقوط عند كبار السن",
    "Fibromyalgia": "الألم العضلي الليفي - الفيبروميالجيا",
    "Greater Trochanteric Pain Syndrome": "متلازمة ألم المدور الكبير",
    "Groin Strain": "شد عضلات الفخذ الداخلية - الأربية",
    "Guillain-Barre Syndrome": "متلازمة غيلان باريه",
    "Hamstring Muscle Strain": "شد العضلات الخلفية للفخذ",
    "Hamstring Strain": "شد العضلات الخلفية للفخذ",
    "Hip Osteoarthritis": "خشونة مفصل الورك",
    "Incomplete Spinal Cord Injury": "إصابة الحبل الشوكي غير الكاملة",
    "Knee Osteoarthritis": "خشونة مفصل الركبة",
    "Labor Pain Management": "تخفيف آلام الولادة",
    "Lateral Ankle Sprain": "التواء الكاحل الخارجي",
    "Lateral Epicondylitis": "التهاب اللقمة الوحشية للعضد - كوع التنس",
    "Low Back Pain": "ألم أسفل الظهر",
    "Lumbar Disc Herniation": "انزلاق غضروفي قطني",
    "Lumbar Spinal Stenosis": "ضيق القناة الشوكية القطنية",
    "Lymphedema": "الوذمة الليمفاوية",
    "Lymphedema Management": "علاج الوذمة الليمفاوية",
    "Mechanical Low Back Pain": "ألم أسفل الظهر الميكانيكي",
    "Mechanical Neck Pain": "ألم الرقبة الميكانيكي",
    "Medial Epicondylitis": "التهاب اللقمة الأنسية للعضد - كوع لاعب الجولف",
    "Medial Tibial Stress Syndrome": "متلازمة إجهاد الظنبوب الأنسي - التهاب مقدمة الساق",
    "Meniscal Injury": "إصابة الغضروف الهلالي",
    "Meniscus Tear": "تمزق الغضروف الهلالي",
    "Multiple Sclerosis": "التصلب المتعدد",
    "Myocardial Infarction": "احتشاء عضلة القلب",
    "Neck Pain": "ألم الرقبة",
    "Osgood-Schlatter Disease": "مرض أوزجود شلاتر",
    "Osteoporosis": "هشاشة العظام",
    "Osteoporosis & Fall Prevention": "هشاشة العظام والوقاية من السقوط",
    "Parkinson's Disease": "مرض باركنسون",
    "Patellar Tendinopathy": "اعتلال الوتر الرضفي - ركبة القافز",
    "Patellofemoral Pain Syndrome": "متلازمة ألم الرضفة والفخذ",
    "Peripheral Neuropathy": "اعتلال الأعصاب الطرفية",
    "Piriformis Syndrome": "متلازمة العضلة الكمثرية",
    "Plantar Fasciitis": "التهاب اللفافة الأخمصية - التهاب الكعب",
    "Post-COVID-19 Rehabilitation": "التأهيل بعد الإصابة بكوفيد-19",
    "Post-Coronary Artery Bypass Grafting": "ما بعد جراحة تحويل مسار الشريان التاجي",
    "Pressure Ulcer": "قرحة الفراش - قرحة الضغط",
    "Pulmonary Fibrosis": "التليف الرئوي",
    "Quadriceps Muscle Strain": "شد العضلة الرباعية الرؤوس",
    "Rheumatoid Arthritis": "التهاب المفاصل الروماتويدي",
    "Rotator Cuff Repair": "إصلاح الكفة المدورة للكتف",
    "Rotator Cuff Tear": "تمزق الكفة المدورة للكتف",
    "Rotator Cuff Tendinitis": "التهاب أوتار الكفة المدورة",
    "Sacroiliac Joint Dysfunction": "اختلال وظيفة المفصل العجزي الحرقفي",
    "Sciatica": "عرق النسا",
    "Scoliosis": "الجنف - انحناء العمود الفقري",
    "Shin Splints": "التهاب مقدمة الساق - شين سبلنت",
    "Spina Bifida": "السنسنة المشقوقة",
    "Spinal Cord Injury": "إصابة الحبل الشوكي",
    "Spondylolisthesis": "انزلاق فقري",
    "Stenosis": "الضيق - ضيق القناة الشوكية",
    "Stress Fracture": "كسر الإجهاد",
    "Stress Urinary Incontinence": "سلس البول الإجهادي",
    "Stroke": "السكتة الدماغية",
    "Stroke Rehabilitation": "تأهيل السكتة الدماغية",
    "Subacromial Impingement": "انحشار تحت الأخرم",
    "Supraspinatus Tendinopathy": "اعتلال وتر العضلة فوق الشوكية",
    "Temporomandibular Joint Dysfunction": "اختلال المفصل الصدغي الفكي",
    "Thoracic Outlet Syndrome": "متلازمة مخرج الصدر",
    "Torticollis": "الصعر - التواء الرقبة",
    "Total Hip Arthroplasty": "استبدال مفصل الورك الكامل",
    "Total Knee Arthroplasty": "استبدال مفصل الركبة الكامل",
    "Total Knee Replacement": "استبدال مفصل الركبة",
    "Traumatic Brain Injury": "إصابة الدماغ الرضية",
    "Vestibular Hypofunction": "ضعف وظيفة الجهاز الدهليزي",
    "Whiplash Injury": "إصابة السوط العنقية",
}

_AR = re.compile(r"[\u0600-\u06FF]")
_SUFFIX = re.compile(r"\s*-\s*(Pediatrics|Geriatrics|Neurology|Orthopedics|Sports Medicine|General)\s*$", re.I)


def _norm(s):
    s = (s or "").replace("’", "'")
    return re.sub(r"\s+", " ", s).strip().lower()


def base_name(en):
    """بيشيل اللواحق والأقواس عشان نلاقي الاسم في القاموس."""
    s = _SUFFIX.sub("", en or "")
    s = re.sub(r"\(.*?\)", "", s)
    return re.sub(r"\s+", " ", s).strip()


_LOOKUP = {_norm(k): v for k, v in AR_NAMES.items()}
_REVERSE = {_norm(v): k for k, v in AR_NAMES.items()}


def has_arabic(s):
    return bool(_AR.search(s or ""))


def arabic_for(en):
    return _LOOKUP.get(_norm(base_name(en)), "")


def english_for(ar):
    return _REVERSE.get(_norm(ar), "")


def display_title(name, ar=None):
    """الناتج: 'English Name (الاسم العربي)'. لو الاسم عربي بس بنرجّعه للإنجليزي من القاموس."""
    name = (name or "").strip()
    if not name:
        return ""
    if has_arabic(name) and not re.search(r"[A-Za-z]", name):
        en = english_for(name)
        if en:
            return f"{en} ({name})"
        return name  # مفيش مقابل إنجليزي معروف
    ar = (ar or "").strip() or arabic_for(name)
    if ar and ar not in name:
        return f"{name} ({ar})"
    return name
