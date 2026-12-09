"""تخزين الصور: قاعدة البيانات (الافتراضي) أو تخزين ملفات متوافق مع S3 (AWS S3 / Cloudflare R2 / Backblaze...).

التحكم بمتغيرات البيئة:
  IMAGE_STORAGE=db        (الافتراضي) الصور في عمود data زي ما هي دلوقتي. مفيش أي تغيير في السلوك.
  IMAGE_STORAGE=s3        الصور الجديدة بتتحفظ في bucket، وعمود data بيفضل فاضي (b"") والمفتاح في storage_key.
  S3_BUCKET               (إجباري مع s3)
  S3_ENDPOINT_URL         (اختياري؛ مطلوب مع R2 وغيره، مثال https://<account>.r2.cloudflarestorage.com)
  S3_REGION               (اختياري، الافتراضي auto)
  AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY   بيانات الدخول (boto3 بيقراها لوحده)

الصور القديمة (storage_key فاضي) بتفضل تتقرأ من قاعدة البيانات، فالتحويل تدريجي وآمن.
لنقل الصور الموجودة: scripts/migrate_images_to_storage.py
"""
import os
import uuid


class StorageError(RuntimeError):
    pass


class S3Storage:
    def __init__(self, bucket, endpoint_url=None, region=None, client=None):
        if not bucket:
            raise StorageError("S3_BUCKET is required when IMAGE_STORAGE=s3")
        self.bucket = bucket
        if client is None:
            try:
                import boto3
            except ImportError as exc:  # pragma: no cover - depends on deployment
                raise StorageError("boto3 is required for IMAGE_STORAGE=s3 (pip install -r requirements-storage.txt)") from exc
            client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region or "auto")
        self.client = client

    def put(self, key, data, mime):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=mime,
                               CacheControl="private, max-age=31536000")

    def get(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:
            raise StorageError(f"could not read {key}: {exc}") from exc

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)


_backend = None
_configured = False


def get_backend():
    """None = قاعدة البيانات."""
    global _backend, _configured
    if not _configured:
        mode = (os.environ.get("IMAGE_STORAGE") or "db").strip().lower()
        if mode == "s3":
            _backend = S3Storage(os.environ.get("S3_BUCKET"), os.environ.get("S3_ENDPOINT_URL"),
                                 os.environ.get("S3_REGION"))
        elif mode in ("", "db"):
            _backend = None
        else:
            raise StorageError(f"Unknown IMAGE_STORAGE value: {mode!r} (use 'db' or 's3')")
        _configured = True
    return _backend


def set_backend(backend):
    """للاختبارات وسكريبتات الهجرة."""
    global _backend, _configured
    _backend, _configured = backend, True


def reset_backend():
    global _backend, _configured
    _backend, _configured = None, False


def store_new(obj, raw, mime, prefix, created=None):
    """بيحفظ الصورة على الـ object (ElectrodeImage/ExerciseImage) حسب الـ backend.

    بيرجّع المفتاح القديم (لو الصورة كانت متخزنة برّه) عشان المتصل يحذفه بعد الـ commit.
    """
    old_key = getattr(obj, "storage_key", None)
    backend = get_backend()
    obj.mime = mime
    if backend is None:
        obj.data, obj.storage_key = raw, None
    else:
        key = f"{prefix}/{uuid.uuid4().hex}"
        backend.put(key, raw, mime)       # لو فشل بيطلع exception قبل أي تعديل على قاعدة البيانات
        if created is not None:
            created.append(key)           # عشان المتصل يمسحه لو العملية فشلت بعد كده
        obj.data, obj.storage_key = b"", key   # data NOT NULL في الجداول القديمة، فبنحط bytes فاضية
    return old_key


def load(obj):
    key = getattr(obj, "storage_key", None)
    if key:
        backend = get_backend()
        if backend is None:
            raise StorageError("This image is stored externally but IMAGE_STORAGE is not set to s3")
        return backend.get(key)
    return obj.data


def delete_key(key, logger=None):
    """حذف الملف من الـ bucket بعد نجاح الـ commit. الفشل بيتسجّل بس ومبيوقفش حاجة."""
    if not key:
        return
    try:
        backend = get_backend()
        if backend is not None:
            backend.delete(key)
    except Exception:
        if logger:
            logger.exception("Could not delete stored image %s", key)
