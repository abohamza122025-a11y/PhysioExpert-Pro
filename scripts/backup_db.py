"""نسخة احتياطية من قاعدة PostgreSQL → ملف مضغوط → bucket خاص (S3/R2)، مع حذف النسخ الأقدم.

⚠️ ماتحطّش النسخ في GitHub (الريبو عام): النسخة فيها بيانات المستخدمين.
بيحتاج pg_dump (postgresql-client) على الجهاز اللي بيشغّل السكريبت.

متغيرات البيئة: DATABASE_URL (قاعدة الإنتاج)، S3_BUCKET، S3_ENDPOINT_URL (لو R2)، مفاتيح AWS،
BACKUP_PREFIX (الافتراضي db-backups)، BACKUP_KEEP_DAYS (الافتراضي 30).

التشغيل:  python scripts/backup_db.py            # بيعمل ويرفع
          python scripts/backup_db.py --dry-run  # بيعمل الـ dump محليًا بس ويطبع الحجم
"""
import argparse
import gzip
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def dump_database(database_url, out_path, runner=subprocess.run):
    """pg_dump → gzip. الرابط بيتبعت لـ pg_dump كـ argument مش عبر shell."""
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise SystemExit("Backups support PostgreSQL only (DATABASE_URL must start with postgresql://).")
    raw = out_path + ".sql"
    runner(["pg_dump", "--no-owner", "--no-privileges", "--format=plain", f"--file={raw}", database_url],
           check=True)
    with open(raw, "rb") as src, gzip.open(out_path, "wb", compresslevel=6) as dst:
        shutil.copyfileobj(src, dst)
    os.remove(raw)
    return os.path.getsize(out_path)


def backup_key(prefix, now=None):
    now = now or datetime.now(timezone.utc)
    return f"{prefix.strip('/')}/{now:%Y/%m}/physio-{now:%Y%m%d-%H%M%S}.sql.gz"


def prune(backend_client, bucket, prefix, keep_days, now=None):
    """بيمسح النسخ الأقدم من keep_days. بيرجّع عدد اللي اتمسح."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=keep_days)
    deleted, token = 0, None
    while True:
        kw = dict(Bucket=bucket, Prefix=prefix.strip("/") + "/")
        if token:
            kw["ContinuationToken"] = token
        page = backend_client.list_objects_v2(**kw)
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".sql.gz") and obj["LastModified"] < cutoff:
                backend_client.delete_object(Bucket=bucket, Key=obj["Key"])
                deleted += 1
        if not page.get("IsTruncated"):
            return deleted
        token = page.get("NextContinuationToken")


def main(argv=None, runner=subprocess.run, storage_backend=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    url = os.environ.get("DATABASE_URL", "")
    prefix = os.environ.get("BACKUP_PREFIX", "db-backups")
    keep = int(os.environ.get("BACKUP_KEEP_DAYS", "30"))

    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "dump.sql.gz")
        size = dump_database(url, out, runner=runner)
        print(f"dump ok: {size / 1024:.0f} KB (compressed)")
        if args.dry_run:
            return 0
        import storage
        backend = storage_backend or storage.S3Storage(os.environ.get("S3_BUCKET"),
                                                       os.environ.get("S3_ENDPOINT_URL"), os.environ.get("S3_REGION"))
        key = backup_key(prefix)
        with open(out, "rb") as fh:
            kwargs = dict(Bucket=backend.bucket, Key=key, Body=fh.read(), ContentType="application/gzip")
        if os.environ.get("BACKUP_SSE") == "1":      # تشفير على الـ bucket (غير مدعوم في بعض مزودي S3 المتوافقين)
            kwargs["ServerSideEncryption"] = "AES256"
        backend.client.put_object(**kwargs)
        print(f"uploaded: {key}")
        print(f"pruned {prune(backend.client, backend.bucket, prefix, keep)} backup(s) older than {keep} days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
