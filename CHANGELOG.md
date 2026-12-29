# DataPilot AI — Changelog

All notable verified changes to the project are documented in this file.

---

## [Phase 2 Completed] — 2026-11-19

### Added
- Root `README.md` covering architecture, environment setup, migrations, API endpoints, validation rules, and safe testing (`09d153d`).
- Global unhandled `Exception` handler in `backend/app/main.py` returning sanitized `{"detail": "Internal server error"}` JSON (`02bfd84`).
- Dataset service layer (`backend/app/services/dataset.py`) with exclusive `"xb"` file creation and hardened rollback/partial-write cleanup (`a9137ee`).
- `Settings` enhancements: optional `DATABASE_URL` precedence, validated port and pool bounds, `extra="ignore"`, `lifespan` `engine.dispose()`, and `get_db()` rollback (`61142e1`).
- `create_app()` factory and modular `backend/app/api/` routers (`b2ad215`).

### Fixed
- Handled `SQLAlchemyError` in `list_datasets` and `get_dataset` (`02bfd84`).
- Hardened external upload directory path resolution (`24b50d8`).

---

## [Phase 1 Completed] — 2026-11-15

### Added
- CSV inspection (`POST /api/datasets/inspect`), upload (`POST /api/datasets/upload`), listing (`GET /api/datasets/`), and detail (`GET /api/datasets/{dataset_id}`) endpoints.
- Statistical profiling engine (`backend/app/profiling.py`).
- `Dataset` SQLAlchemy model and initial Alembic migration (`f424885817e6`).
- Isolated `_test` database safety fixtures (`tests/fixtures.py`).

---

## [Phase 3 Completion & Hardening] — 2026-12-29

### Fixed
- Fixed `backend/app/models/__init__.py` duplicate `__all__` declaration so all 7 ORM models are cleanly exported.
- Fixed partial schema refresh in `backend/app/services/schema_metadata.py` to preserve prior metadata for inaccessible schemas (`is_accessible=False`), update accessible schemas, and remove schemas confirmed absent.
- Aligned `compute_schema_diff()` with `compute_schema_fingerprint()` to report `table_type` changes, column `ordinal_position` changes, structured index diffs (`added_indexes`, `removed_indexes`, `modified_indexes`), and relationship diffs (`added_relationships`, `removed_relationships`, `modified_relationships`).

### Added
- Composite foreign-key discovery, persistence, and API retrieval integration tests with non-alphabetical column ordering (`tests/test_schema_discovery.py`, `tests/test_connections_api.py`).
- Real PostgreSQL read-only enforcement test verifying DDL/DML rejection and continued read usability (`tests/test_schema_discovery.py`).
- Partial refresh preservation, absent schema removal, relationship/index diff consistency, and model export tests (`tests/test_schema_metadata.py`).
- Complete Phase 3 documentation in `README.md`, `ARCHITECTURE.md`, `docs/PROJECT_SPEC.md`, and `DECISIONS.md` (`ADR-006`).
- Added unit and integration tests for table type changes, column ordinal position/nullability/default/type changes, index modification/removal, FK addition/removal/composite ordering, descriptive/volatile field stability, partial refresh access restoration, and excluded system schema preservation (`87/87` total tests passing).
- Fresh Alembic migration verification from an empty scratch database (`alembic upgrade head` and `alembic check`).

## [Milestone 3.4 & 3.5 — Phase 3 Completed] — 2026-12-29

### Added
- Pydantic request/response schemas in `backend/app/schemas/connection.py` (omitting all password/ciphertext fields).
- `/api/connections` FastAPI router in `backend/app/api/connections.py` wired into `api_router` (`backend/app/api/__init__.py`).
- External engine pool disposal (`connection_manager.dispose_all()`) integrated into `lifespan` in `backend/app/main.py`.
- `tests/test_connections_api.py` covering API validation, error codes, secret protection in responses/logs, and the full end-to-end Phase 3 PostgreSQL acceptance test (78/78 total suite tests passing).

## [Milestone 3.3] — 2026-12-29

### Added
- Normalized metadata ORM models (`DiscoveredSchema`, `DiscoveredTable`, `DiscoveredColumn`, `DiscoveredRelationship`, `DiscoveredIndex`) in `backend/app/models/schema_metadata.py` and Alembic migration `44aa0e9b2789`.
- `backend/app/services/schema_metadata.py` with deterministic SHA-256 `schema_fingerprint`, schema diffing, atomic transactional refresh, and stored metadata retrieval.
- `tests/test_schema_metadata.py` verifying persistence, deterministic fingerprinting, change detection, failure preservation, and connection isolation.

## [Milestone 3.2] — 2026-12-29

### Added
- `backend/app/services/schema_discovery.py` using PostgreSQL system catalogs with read-only transaction enforcement, privilege-aware partial discovery, composite PK/FK ordering, expression vs. column index distinction, and comment retrieval.
- `tests/test_schema_discovery.py` verifying discovery against a real multi-schema PostgreSQL test database with a least-privilege role.

## [Milestone 3.1] — 2026-12-29

### Added
- `cryptography==51.0.1` dependency for Fernet authenticated encryption-at-rest.
- `DATAPILOT_ENCRYPTION_KEY` setting in `backend/app/config.py` and `.env.example`.
- `backend/app/services/crypto.py` for secret encryption/decryption.
- `DatabaseConnection` SQLAlchemy model (`backend/app/models/connection.py`) and Alembic migration `74a2d4b2a52c`.
- `backend/app/services/connection_manager.py` with isolated bounded engines, `connect_timeout`, read-only inspection defaults, engine cache invalidation, and safe driver error classification.
- `backend/app/services/connection.py` for connection CRUD, credential rotation, deletion, and connectivity testing.
- `tests/test_connection_architecture.py` (10 unit & PostgreSQL integration tests).

## [Phase 3 Documentation Baseline] — 2026-12-29

### Added
- Project tracking and architecture baseline files: `PROJECT_TRACKER.md`, `CURRENT_STATE.md`, `ARCHITECTURE.md`, `DECISIONS.md`, and `CHANGELOG.md`.
