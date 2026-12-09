"""نقل صور التمارين/الإلكترود من قاعدة البيانات إلى S3 (أو R2).

الافتراضي معاينة فقط (DRY RUN). النقل الفعلي: --apply

الأمان:
  * بيرفع الملف الأول، وبعدين بيقرأه تاني ويقارنه بالأصل، وبعدها بس بيحدّث الصف.
  * بيفضّي عمود data بعد التحقق فقط لو أضفت --clear-db (من غيره الصور بتفضل في القاعدة كنسخة احتياطية).
  * خد backup من قاعدة البيانات قبل --apply --clear-db.

مثال:
  IMAGE_STORAGE=s3 S3_BUCKET=physio-images S3_ENDPOINT_URL=... DATABASE_URL=... \\
  python scripts/migrate_images_to_storage.py            # معاينة
  python scripts/migrate_images_to_storage.py --apply    # نقل (القاعدة تحتفظ بنسخة)
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="نفّذ فعلاً (الافتراضي معاينة)")
    ap.add_argument("--clear-db", action="store_true", help="فضّي data بعد التحقق من الرفع")
    ap.add_argument("--limit", type=int, default=0, help="أقصى عدد صور في التشغيلة (0 = الكل)")
    args = ap.parse_args(argv)

    import storage
    if storage.get_backend() is None:
        raise SystemExit("Set IMAGE_STORAGE=s3 (and S3_BUCKET) before running this script.")
    from app import app, db
    from models import ElectrodeImage, ExerciseImage

    moved = skipped = failed = 0
    with app.app_context():
        for model, prefix in ((ExerciseImage, "exercise"), (ElectrodeImage, "electrode")):
            rows = model.query.filter(model.storage_key.is_(None)).order_by(model.id).all()
            if args.clear_db and args.apply:
                # صور اتنقلت قبل كده وفاضل منها نسخة في القاعدة: نتحقق من الملف وبعدين نفضّي
                for img in model.query.filter(model.storage_key.isnot(None)).all():
                    if not img.data:
                        continue
                    try:
                        if storage.get_backend().get(img.storage_key) == img.data:
                            img.data = b""
                            db.session.commit()
                            print(f"cleared DB copy of {model.__name__} #{img.id}")
                        else:
                            print(f"SKIP {model.__name__} #{img.id}: stored file differs from DB copy")
                    except Exception as exc:
                        db.session.rollback()
                        failed += 1
                        print(f"FAILED verify {model.__name__} #{img.id}: {exc}")
            for img in rows:
                if args.limit and moved >= args.limit:
                    break
                size = len(img.data or b"")
                if not size:
                    skipped += 1
                    continue
                if not args.apply:
                    print(f"[dry-run] {model.__name__} #{img.id}: {size // 1024} KB would be uploaded")
                    moved += 1
                    continue
                original = img.data
                try:
                    key = f"{prefix}/{__import__('uuid').uuid4().hex}"
                    storage.get_backend().put(key, original, img.mime)
                    if storage.get_backend().get(key) != original:
                        raise RuntimeError("verification mismatch")
                    img.storage_key = key
                    if args.clear_db:
                        img.data = b""
                    db.session.commit()
                    moved += 1
                    print(f"moved {model.__name__} #{img.id} -> {key}")
                except Exception as exc:
                    db.session.rollback()
                    failed += 1
                    print(f"FAILED {model.__name__} #{img.id}: {exc}")
    print(f"done: {'moved' if args.apply else 'would move'}={moved} skipped_empty={skipped} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
