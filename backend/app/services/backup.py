"""Automated PostgreSQL + file storage backup, integrity verification, retention, and restore."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from typing import Any
from urllib.parse import urlparse, urlunparse
import uuid


class BackupError(Exception):
    """Sanitized backup/restore error that never leaks database credentials or secret keys."""


@dataclass(frozen=True)
class BackupResult:
    backup_dir: Path
    manifest_path: Path
    manifest: dict[str, Any]
    pruned_backups: list[str]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _redact_secrets(text: str, secrets: list[str]) -> str:
    out = text
    for sec in secrets:
        if sec:
            out = out.replace(sec, "***")
    return out


def _sqlalchemy_url_to_pg_env(database_url: str) -> tuple[str, str, str]:
    """Return (dsn_without_password, password, database_name) for pg_dump/pg_restore."""
    normalized = database_url.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+psycopg2://", "postgresql://"
    )
    parsed = urlparse(normalized)
    if parsed.scheme not in {"postgresql", "postgres"}:
        raise BackupError("Unsupported database URL scheme for PostgreSQL backup.")
    password = parsed.password or ""
    username = parsed.username or ""
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{username}@{host}{port}" if username else f"{host}{port}"
    clean_dsn = urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
    db_name = parsed.path.lstrip("/") or "postgres"
    return clean_dsn, password, db_name


def _run_pg_tool(
    args: list[str],
    *,
    password: str,
    timeout_seconds: int = 120,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if password:
        env["PGPASSWORD"] = password
    try:
        proc = subprocess.run(
            args,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise BackupError(f"Required PostgreSQL tool not found: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupError(f"PostgreSQL backup/restore command timed out after {timeout_seconds}s.") from exc
    if proc.returncode != 0:
        detail = _redact_secrets((proc.stderr or proc.stdout or "unknown error").strip(), [password])
        raise BackupError(f"{args[0]} failed (exit {proc.returncode}): {detail[:400]}")
    return proc


def _prune_old_backups(backup_root: Path, retention_count: int) -> list[str]:
    if retention_count < 1:
        raise BackupError("retention_count must be >= 1.")
    candidates = sorted(
        [p for p in backup_root.iterdir() if p.is_dir() and p.name.startswith("backup_")],
        key=lambda p: (p.stat().st_mtime_ns, p.name),
        reverse=True,
    )
    pruned: list[str] = []
    for old_dir in candidates[retention_count:]:
        shutil.rmtree(old_dir, ignore_errors=False)
        pruned.append(old_dir.name)
    return pruned


def create_backup(
    backup_root: Path,
    *,
    database_url: str,
    uploads_dir: Path,
    documents_dir: Path,
    encryption_key: str | None = None,
    retention_count: int = 7,
) -> BackupResult:
    if retention_count < 1:
        raise BackupError("retention_count must be >= 1.")
    backup_root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = backup_root / f"backup_{ts}_{uuid.uuid4().hex[:8]}"
    backup_dir.mkdir(parents=True, exist_ok=False)

    dsn, password, db_name = _sqlalchemy_url_to_pg_env(database_url)
    dump_path = backup_dir / "db.dump"
    files_archive_path = backup_dir / "files.tar.gz"

    try:
        _run_pg_tool(
            [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                f"--file={dump_path}",
                dsn,
            ],
            password=password,
        )

        with tarfile.open(files_archive_path, "w:gz") as tf:
            if uploads_dir.exists():
                tf.add(uploads_dir, arcname="uploads")
            if documents_dir.exists():
                tf.add(documents_dir, arcname="documents")

        key_fingerprint = (
            hashlib.sha256(encryption_key.encode("utf-8")).hexdigest()[:12]
            if encryption_key
            else None
        )
        manifest: dict[str, Any] = {
            "version": 1,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "database_name": db_name,
            "db_dump_file": dump_path.name,
            "db_dump_bytes": dump_path.stat().st_size,
            "db_dump_sha256": _sha256_file(dump_path),
            "files_archive": files_archive_path.name,
            "files_archive_bytes": files_archive_path.stat().st_size,
            "files_archive_sha256": _sha256_file(files_archive_path),
            "encryption_key_configured": bool(encryption_key),
            "encryption_key_fingerprint": key_fingerprint,
            "retention_count": retention_count,
        }
        manifest_path = backup_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    except Exception:
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise

    pruned = _prune_old_backups(backup_root, retention_count)
    return BackupResult(
        backup_dir=backup_dir,
        manifest_path=manifest_path,
        manifest=manifest,
        pruned_backups=pruned,
    )


def verify_backup_integrity(backup_dir: Path) -> dict[str, Any]:
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        raise BackupError(f"Backup manifest missing in {backup_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    dump_path = backup_dir / str(manifest.get("db_dump_file", "db.dump"))
    files_path = backup_dir / str(manifest.get("files_archive", "files.tar.gz"))
    if not dump_path.exists() or not files_path.exists():
        raise BackupError("Backup archive files are missing.")

    if _sha256_file(dump_path) != manifest.get("db_dump_sha256"):
        raise BackupError("Database dump SHA-256 checksum mismatch.")
    if _sha256_file(files_path) != manifest.get("files_archive_sha256"):
        raise BackupError("Files archive SHA-256 checksum mismatch.")

    _run_pg_tool(["pg_restore", "--list", str(dump_path)], password="")
    return manifest


def _safe_extract_tar(archive_path: Path, *, uploads_dir: Path | None, documents_dir: Path | None) -> list[str]:
    extracted: list[str] = []
    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise BackupError(f"Unsafe path in backup archive: {member.name}")
            parts = rel.parts
            if not parts:
                continue
            root_bucket = parts[0]
            sub_rel = Path(*parts[1:]) if len(parts) > 1 else Path(".")
            if root_bucket == "uploads" and uploads_dir is not None:
                dest_base = uploads_dir
            elif root_bucket == "documents" and documents_dir is not None:
                dest_base = documents_dir
            else:
                continue
            dest_path = (dest_base / sub_rel).resolve()
            if not str(dest_path).startswith(str(dest_base.resolve())):
                raise BackupError(f"Archive path escapes target directory: {member.name}")
            if member.isdir():
                dest_path.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    with src, dest_path.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    extracted.append(member.name)
    return extracted


def restore_backup(
    backup_dir: Path,
    *,
    target_database_url: str,
    target_uploads_dir: Path | None = None,
    target_documents_dir: Path | None = None,
    clean: bool = True,
) -> dict[str, Any]:
    manifest = verify_backup_integrity(backup_dir)
    dsn, password, db_name = _sqlalchemy_url_to_pg_env(target_database_url)
    dump_path = backup_dir / str(manifest.get("db_dump_file", "db.dump"))
    files_path = backup_dir / str(manifest.get("files_archive", "files.tar.gz"))

    args = [
        "pg_restore",
        "--no-owner",
        "--no-privileges",
    ]
    if clean:
        args.extend(["--clean", "--if-exists"])
    args.extend([f"--dbname={dsn}", str(dump_path)])

    _run_pg_tool(args, password=password)
    extracted = _safe_extract_tar(
        files_path,
        uploads_dir=target_uploads_dir,
        documents_dir=target_documents_dir,
    )
    return {
        "restored_database": db_name,
        "extracted_files": extracted,
        "manifest": manifest,
    }
