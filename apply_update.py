# -*- coding: utf-8 -*-
"""
تطبيق التحديث مرة واحدة:
1) ضع فولدر update_package جوه فولدر مشروعك (اللي فيه app.py)
2) افتح الـ terminal جوه فولدر المشروع وشغّل:   python update_package/apply_update.py
السكريبت بياخد نسخة احتياطية من الملفات القديمة ثم ينسخ الجديدة في أماكنها الصحيحة.
"""
import os, sys, shutil, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.getcwd()

if not os.path.isfile(os.path.join(ROOT, "app.py")):
    sys.exit("⚠️ مش لاقي app.py في الفولدر الحالي. افتح الـ terminal جوه فولدر المشروع وشغّل الأمر تاني.")
if not os.path.isdir(os.path.join(ROOT, "templates")):
    sys.exit("⚠️ مش لاقي فولدر templates جوه المشروع.")

files = []
for base, _, names in os.walk(HERE):
    for n in names:
        if n == "apply_update.py" or n.endswith(".pyc"):
            continue
        files.append(os.path.relpath(os.path.join(base, n), HERE))

stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
backup = os.path.join(ROOT, f"backup_before_update_{stamp}")
replaced, added = 0, 0
for rel in sorted(files):
    src, dst = os.path.join(HERE, rel), os.path.join(ROOT, rel)
    if os.path.exists(dst):
        bdst = os.path.join(backup, rel)
        os.makedirs(os.path.dirname(bdst), exist_ok=True)
        shutil.copy2(dst, bdst)
        replaced += 1
    else:
        added += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    print("✓", rel)

print(f"\nتم: {replaced} ملف اتبدّل، {added} ملف جديد.")
if replaced:
    print(f"النسخة الاحتياطية في: {backup}")
print('الخطوة الجاية: git add . && git commit -m "Update" && git push')
