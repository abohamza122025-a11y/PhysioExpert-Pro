"""مطابقة اسم صورة التمرين مع أسماء التمارين الموجودة في البروتوكولات (بدون أي شغل يدوي).

القاعدة: المطابقة بتتم على "جوهر" الاسم (من غير الأقواس وكلمات زي exercise/exercises)،
والأقواس بتتحط كمان كاسم بديل مستقل. محافظين: نفضّل نفوّت مطابقة على إننا نركّب صورة غلط.
"""
import re
from difflib import SequenceMatcher

_STOP = {'exercise', 'exercises', 'the', 'a', 'an', 'of', 'with', 'and', 'drill'}
_GENERIC_EXTRA = {'transfer', 'transfers', 'practice', 'training'}
_SYN = {'bridging': 'bridge', 'gluteal': 'glute', 'strech': 'stretch', 'strenghening': 'strengthening',
        'polymetric': 'plyometric', 'quadreiceps': 'quadriceps', 'transfer': 'transfers'}


def _tok(word):
    w = _SYN.get(word, word)
    if len(w) > 3 and w.endswith('s') and not w.endswith('ss'):
        w = w[:-1]
    return w


def _core(text):
    """الاسم من غير الأقواس، كلمات مفتاحية مطبّعة."""
    base = re.sub(r'\([^)]*\)', ' ', str(text or ''))
    words = re.findall(r'[a-z0-9]+', base.casefold())
    return [t for t in (_tok(w) for w in words) if t not in _STOP]


def _inside(text):
    return [m for m in re.findall(r'\(([^)]*)\)', str(text or '')) if m.strip()]


def candidates(label):
    """كل الصيغ اللي نقدر نطابق بيها صورة اسمها label (الجوهر + محتوى الأقواس)."""
    out = [_core(label)]
    for ins in _inside(label):
        for part in re.split(r'[/,;]', ins):
            c = _core(part)
            if len(c) >= 2:
                out.append(c)
    return [c for c in out if c]


def same_exercise(image_label, exercise_name):
    """True لو الاسمين لنفس التمرين بدرجة ثقة عالية."""
    a = _core(image_label)
    b = _core(exercise_name)
    if not a or not b:
        return False
    if sorted(a) == sorted(b):
        return True
    ja = ' '.join(sorted(a)); jb = ' '.join(sorted(b))
    if len(a) >= 2 and len(b) >= 2 and SequenceMatcher(None, ja, jb).ratio() >= 0.93:
        return True
    # نفس الاسم + كلمة عامة زيادة (Sit to Stand ~ Sit-to-Stand Transfers)
    sa, sb = set(a), set(b)
    if (sa < sb and len(sb - sa) == 1 and (sb - sa) <= _GENERIC_EXTRA) or (sb < sa and len(sa - sb) == 1 and (sa - sb) <= _GENERIC_EXTRA):
        return True
    # اسم التمرين (بدون أقواس) = محتوى قوسين الصورة أو العكس: "Plank Exercise" ~ "Plank (Full)" لا؛ لكن "PROM" الكامل نعم
    for ca in candidates(image_label):
        for cb in candidates(exercise_name):
            if len(ca) >= 2 and sorted(ca) == sorted(cb):
                return True
    # الاسمين بيتشاركوا نفس الجوهر وأحدهما فيه أقواس بس (مثال: Squats  ~  Squats (Bodyweight/Goblet))
    if sorted(a) == sorted(b):
        return True
    return False


_NUM_PREFIX = re.compile(r'^\s*\d{1,3}\s*[\s._)\-]+\s*(?=\D)')


def strip_number_prefix(label):
    """"004 Gluteal Bridges" -> "Gluteal Bridges" (ترقيم الملفات مش جزء من اسم التمرين)."""
    out = _NUM_PREFIX.sub('', str(label or ''), count=1).strip()
    return out or str(label or '').strip()


def clean_label_from_filename(filename):
    """اسم الملف -> اسم تمرين: شيل الامتداد و __2 للصور المتعددة، وخلي الحروف مقروءة."""
    name = re.sub(r'\.[A-Za-z0-9]+$', '', str(filename or '').rsplit('/', 1)[-1])
    name = re.sub(r'__\d+$', '', name).replace('_', ' ')
    return strip_number_prefix(re.sub(r'\s+', ' ', name).strip())[:250]


def aliases_for(image_label, exercise_names):
    """أسماء التمارين الفعلية اللي الصورة دي تخصها (بدون الاسم نفسه)."""
    found = []
    seen = set()
    for n in exercise_names:
        if n and same_exercise(image_label, n):
            k = re.sub(r'[\W_]+', ' ', n.casefold()).strip()
            if k not in seen:
                seen.add(k); found.append(n)
    return found


def split_aliases(raw):
    """الأسماء البديلة: لو فيه | هو الفاصل (عشان أسماء فيها فاصلة)، وإلا الفاصلة."""
    raw = str(raw or '')
    parts = raw.split('|') if '|' in raw else raw.split(',')
    return [p.strip() for p in parts if p.strip()]
