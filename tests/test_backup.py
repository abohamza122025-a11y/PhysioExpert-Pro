import gzip
from datetime import datetime, timedelta, timezone

import pytest

from scripts import backup_db


class FakeClient:
    def __init__(self, objects=None):
        self.objects = objects or {}      # key -> LastModified
        self.puts = []

    def put_object(self, **kw):
        self.puts.append(kw)
        self.objects[kw["Key"]] = datetime.now(timezone.utc)

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        items = [{"Key": k, "LastModified": v} for k, v in self.objects.items() if k.startswith(Prefix)]
        return {"Contents": items, "IsTruncated": False}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key)


class FakeBackend:
    bucket = "b"

    def __init__(self, client):
        self.client = client


def fake_pg_dump(cmd, check):
    assert cmd[0] == "pg_dump" and check is True
    out = [a for a in cmd if a.startswith("--file=")][0].split("=", 1)[1]
    open(out, "wb").write(b"CREATE TABLE t(id int);\n" * 100)


def test_refuses_non_postgres_urls(tmp_path):
    with pytest.raises(SystemExit):
        backup_db.dump_database("sqlite:///x.db", str(tmp_path / "o.gz"), runner=fake_pg_dump)


def test_dump_is_gzipped_and_raw_file_removed(tmp_path):
    out = tmp_path / "d.sql.gz"
    size = backup_db.dump_database("postgresql://u:p@h/db", str(out), runner=fake_pg_dump)
    assert size == out.stat().st_size and gzip.open(out).read().startswith(b"CREATE TABLE")
    assert not (tmp_path / "d.sql.gz.sql").exists()


def test_key_layout():
    k = backup_db.backup_key("db-backups/", datetime(2026, 12, 9, 3, 4, 5, tzinfo=timezone.utc))
    assert k == "db-backups/2026/12/physio-20261209-030405.sql.gz"


def test_prune_deletes_only_old_sql_gz_backups():
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    c = FakeClient({
        "db-backups/old.sql.gz": now - timedelta(days=40),
        "db-backups/recent.sql.gz": now - timedelta(days=5),
        "db-backups/notes.txt": now - timedelta(days=400),      # مش نسخة: ما يتلمسش
    })
    assert backup_db.prune(c, "b", "db-backups", 30, now=now) == 1
    assert sorted(c.objects) == ["db-backups/notes.txt", "db-backups/recent.sql.gz"]


def test_main_uploads_then_prunes(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    c = FakeClient()
    assert backup_db.main([], runner=fake_pg_dump, storage_backend=FakeBackend(c)) == 0
    assert len(c.puts) == 1 and c.puts[0]["Key"].startswith("db-backups/") and c.puts[0]["Body"][:2] == b"\x1f\x8b"


def test_dry_run_uploads_nothing(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    c = FakeClient()
    assert backup_db.main(["--dry-run"], runner=fake_pg_dump, storage_backend=FakeBackend(c)) == 0
    assert c.puts == []
