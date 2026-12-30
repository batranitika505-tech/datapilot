import os
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlparse, urlunparse
import uuid

from sqlalchemy import create_engine, text

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.backup import (
    BackupError,
    create_backup,
    restore_backup,
    verify_backup_integrity,
)


def _get_test_db_url() -> str:
    return os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://postgres:postgres123@localhost:5432/datapilot_test",
    )


def _replace_db_name(db_url: str, new_db: str) -> str:
    parsed = urlparse(db_url)
    return urlunparse((parsed.scheme, parsed.netloc, f"/{new_db}", "", "", ""))


class TestBackupAndRecovery(unittest.TestCase):
    def test_backup_verify_retention_secret_redaction_and_disposable_restore(self):
        test_db_url = _get_test_db_url()
        parsed = urlparse(test_db_url)
        db_password = parsed.password or ""
        secret_key = "test-fernet-secret-must-not-appear-in-manifest"

        with tempfile.TemporaryDirectory(prefix="datapilot_bk_test_") as tmp:
            tmp_path = Path(tmp)
            uploads_dir = tmp_path / "uploads"
            documents_dir = tmp_path / "documents"
            backup_root = tmp_path / "backups"
            uploads_dir.mkdir()
            documents_dir.mkdir()
            (uploads_dir / "sample.csv").write_text("id,val\n1,42\n", encoding="utf-8")
            (documents_dir / "note.txt").write_text("Evidence backup note.\n", encoding="utf-8")

            # Create 3 backups with retention=2 to verify retention pruning
            r1 = create_backup(
                backup_root,
                database_url=test_db_url,
                uploads_dir=uploads_dir,
                documents_dir=documents_dir,
                encryption_key=secret_key,
                retention_count=2,
            )
            r2 = create_backup(
                backup_root,
                database_url=test_db_url,
                uploads_dir=uploads_dir,
                documents_dir=documents_dir,
                encryption_key=secret_key,
                retention_count=2,
            )
            r3 = create_backup(
                backup_root,
                database_url=test_db_url,
                uploads_dir=uploads_dir,
                documents_dir=documents_dir,
                encryption_key=secret_key,
                retention_count=2,
            )

            remaining = [p.name for p in backup_root.iterdir() if p.is_dir()]
            self.assertEqual(len(remaining), 2)
            self.assertFalse(r1.backup_dir.exists())
            self.assertTrue(r2.backup_dir.exists())
            self.assertTrue(r3.backup_dir.exists())

            # Manifest must never contain plaintext DB password or encryption key
            manifest_text = r3.manifest_path.read_text(encoding="utf-8")
            if db_password:
                self.assertNotIn(db_password, manifest_text)
            self.assertNotIn(secret_key, manifest_text)
            self.assertTrue(r3.manifest["encryption_key_configured"])

            # Verify integrity succeeds on valid backup
            verified = verify_backup_integrity(r3.backup_dir)
            self.assertEqual(verified["db_dump_sha256"], r3.manifest["db_dump_sha256"])

            # Tamper detection on files archive
            tampered_dir = tmp_path / "tampered"
            tampered_dir.mkdir()
            for item in r3.backup_dir.iterdir():
                (tampered_dir / item.name).write_bytes(item.read_bytes())
            (tampered_dir / "files.tar.gz").write_bytes(b"corrupted")
            with self.assertRaises(BackupError):
                verify_backup_integrity(tampered_dir)

            # Disposable database restore verification
            scratch_db = f"datapilot_restore_test_{uuid.uuid4().hex[:8]}"
            admin_url = _replace_db_name(test_db_url, "postgres")
            scratch_url = _replace_db_name(test_db_url, scratch_db)
            admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
            try:
                with admin_engine.connect() as conn:
                    conn.execute(text(f"CREATE DATABASE {scratch_db}"))

                # Ensure pgvector extension exists in scratch DB if source uses vector
                scratch_engine = create_engine(scratch_url, isolation_level="AUTOCOMMIT")
                try:
                    with scratch_engine.connect() as sconn:
                        sconn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                finally:
                    scratch_engine.dispose()

                restored_uploads = tmp_path / "restored_uploads"
                restored_docs = tmp_path / "restored_docs"
                restore_out = restore_backup(
                    r3.backup_dir,
                    target_database_url=scratch_url,
                    target_uploads_dir=restored_uploads,
                    target_documents_dir=restored_docs,
                    clean=False,
                )
                self.assertEqual(restore_out["restored_database"], scratch_db)
                self.assertEqual(
                    (restored_uploads / "sample.csv").read_text(encoding="utf-8"),
                    "id,val\n1,42\n",
                )
                self.assertEqual(
                    (restored_docs / "note.txt").read_text(encoding="utf-8"),
                    "Evidence backup note.\n",
                )

                # Verify core tables were restored into scratch DB
                verify_engine = create_engine(scratch_url)
                try:
                    with verify_engine.connect() as vconn:
                        alembic_ver = vconn.execute(
                            text("SELECT version_num FROM alembic_version LIMIT 1")
                        ).scalar()
                        self.assertIsNotNone(alembic_ver)
                finally:
                    verify_engine.dispose()
            finally:
                with admin_engine.connect() as conn:
                    conn.execute(
                        text(
                            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"
                        ),
                        {"db": scratch_db},
                    )
                    conn.execute(text(f"DROP DATABASE IF EXISTS {scratch_db}"))
                admin_engine.dispose()

    def test_backup_failure_redacts_password(self):
        with tempfile.TemporaryDirectory(prefix="datapilot_bk_fail_") as tmp:
            tmp_path = Path(tmp)
            secret_pw = "SuperSecretDBPass987"
            bad_url = f"postgresql+psycopg://postgres:{secret_pw}@127.0.0.1:59999/nonexistent"
            with self.assertRaises(BackupError) as ctx:
                create_backup(
                    tmp_path / "backups",
                    database_url=bad_url,
                    uploads_dir=tmp_path / "uploads",
                    documents_dir=tmp_path / "docs",
                )
            self.assertNotIn(secret_pw, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
