"""CLI utility for automated DataPilot AI database & storage backups, verification, and restore."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
from app.services.backup import (
    BackupError,
    create_backup,
    restore_backup,
    verify_backup_integrity,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DataPilot AI backup and restore CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="Create a verified PostgreSQL + files backup")
    p_create.add_argument("--backup-dir", type=Path, default=ROOT_DIR / "backups")
    p_create.add_argument("--retention", type=int, default=7)

    p_verify = sub.add_parser("verify", help="Verify backup manifest checksums and pg_restore TOC")
    p_verify.add_argument("backup_path", type=Path)

    p_restore = sub.add_parser("restore", help="Restore a verified backup into a target database")
    p_restore.add_argument("backup_path", type=Path)
    p_restore.add_argument("--target-database-url", required=True)
    p_restore.add_argument("--uploads-dir", type=Path, default=None)
    p_restore.add_argument("--documents-dir", type=Path, default=None)
    p_restore.add_argument("--no-clean", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            res = create_backup(
                args.backup_dir,
                database_url=settings.DATABASE_URL,
                uploads_dir=ROOT_DIR / "data" / "uploads",
                documents_dir=ROOT_DIR / "data" / "documents",
                encryption_key=settings.DATAPILOT_ENCRYPTION_KEY,
                retention_count=args.retention,
            )
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "backup_dir": str(res.backup_dir),
                        "manifest": res.manifest,
                        "pruned_backups": res.pruned_backups,
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "verify":
            manifest = verify_backup_integrity(args.backup_path)
            print(json.dumps({"status": "verified", "manifest": manifest}, indent=2))
            return 0
        if args.command == "restore":
            out = restore_backup(
                args.backup_path,
                target_database_url=args.target_database_url,
                target_uploads_dir=args.uploads_dir,
                target_documents_dir=args.documents_dir,
                clean=not args.no_clean,
            )
            print(json.dumps({"status": "restored", **out}, indent=2))
            return 0
    except BackupError as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}), file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
