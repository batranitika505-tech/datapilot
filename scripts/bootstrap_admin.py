"""Bootstrap an initial administrator account for DataPilot AI."""

import argparse
import getpass
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal
from app.services.auth import AuthError, claim_legacy_resources, register_user


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap an initial DataPilot admin user.")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument("--display-name", default="Administrator", help="Display name")
    parser.add_argument(
        "--claim-legacy",
        action="store_true",
        help="Assign existing owner_id IS NULL legacy records to this admin",
    )
    args = parser.parse_args()

    password = getpass.getpass("Admin password (min 10 chars, letters + digits): ")
    with SessionLocal() as db:
        try:
            admin = register_user(
                db,
                email=args.email,
                password=password,
                display_name=args.display_name,
                role="admin",
            )
            print(f"Created admin user id={admin.id} email={admin.email}")
            if args.claim_legacy:
                counts = claim_legacy_resources(db, admin_user=admin)
                print(f"Claimed legacy records: {counts}")
            return 0
        except AuthError as exc:
            print(f"Error: {exc.message}", file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
