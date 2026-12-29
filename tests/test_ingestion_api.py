from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
import unittest
import uuid

from sqlalchemy import select, text

from app.models.dataset import Dataset
from app.models.dataset_import import DatasetImport
from app.services.ingestion import MANAGED_DATA_SCHEMA, execute_dataset_import

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


class TestCSVIngestionAndLineageAPI(unittest.TestCase, DatasetAPITestBase):
    """
    Real PostgreSQL integration & end-to-end acceptance tests for Phase 4 CSV-to-Database Ingestion.
    """

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        with cls.engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))

    @classmethod
    def tearDownClass(cls):
        with cls.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {MANAGED_DATA_SCHEMA} CASCADE"))
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self._clean_managed_tables_and_imports()

    def tearDown(self):
        self._clean_managed_tables_and_imports()
        self.teardown_temp_storage_and_db()

    def _clean_managed_tables_and_imports(self):
        with self.engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {MANAGED_DATA_SCHEMA} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MANAGED_DATA_SCHEMA}"))
        with self.TestingSessionLocal() as session:
            session.query(DatasetImport).delete()
            session.commit()

    def _upload_sample_csv(self, filename: str, content: bytes) -> dict:
        resp = self.client.post(
            "/api/datasets/upload",
            files={"file": (filename, content, "text/csv")},
        )
        self.assertEqual(resp.status_code, 201)
        return resp.json()

    def test_end_to_end_csv_ingestion_acceptance_and_query_verification(self):
        csv_content = (
            b"id,customer_code,amount,is_paid,order_date,created_at,Select\n"
            b"1,0042,125.50,true,2026-11-18,2026-11-18T10:00:00Z,alpha\n"
            b"2,0007,99.75,false,2026-11-19,2026-11-19T12:30:00Z,\n"
            b"3,0999,,true,2026-11-20,2026-11-20T08:45:00Z,gamma\n"
        )
        # 1. Upload & inspect
        uploaded = self._upload_sample_csv("orders_export.csv", csv_content)
        dataset_id = uploaded["id"]

        # 2. Preview inferred schema
        preview_resp = self.client.post(f"/api/datasets/{dataset_id}/import/preview", json={})
        self.assertEqual(preview_resp.status_code, 200)
        preview = preview_resp.json()
        self.assertEqual(preview["destination_schema"], MANAGED_DATA_SCHEMA)
        self.assertEqual(preview["proposed_table_name"], "orders_export_v1")
        self.assertEqual(preview["next_version"], 1)
        self.assertEqual(preview["total_rows"], 3)
        self.assertEqual(preview["total_columns"], 7)

        cols_by_orig = {c["original_name"]: c for c in preview["columns"]}
        self.assertEqual(cols_by_orig["id"]["inferred_type"], "INTEGER")
        self.assertEqual(cols_by_orig["customer_code"]["inferred_type"], "TEXT")
        self.assertEqual(cols_by_orig["amount"]["inferred_type"], "NUMERIC")
        self.assertEqual(cols_by_orig["is_paid"]["inferred_type"], "BOOLEAN")
        self.assertEqual(cols_by_orig["order_date"]["inferred_type"], "DATE")
        self.assertEqual(cols_by_orig["created_at"]["inferred_type"], "TIMESTAMPTZ")
        self.assertEqual(cols_by_orig["Select"]["normalized_name"], "select_col")

        # Invalid type override rejected (422)
        bad_override = self.client.post(
            f"/api/datasets/{dataset_id}/import/preview",
            json={"column_overrides": [{"original_name": "id", "data_type": "INVALID_TYPE"}]},
        )
        self.assertEqual(bad_override.status_code, 422)

        # 3. Execute import with user override on 'Select' column name
        import_resp = self.client.post(
            f"/api/datasets/{dataset_id}/import",
            json={
                "column_overrides": [
                    {"original_name": "Select", "normalized_name": "selection_flag", "data_type": "TEXT"}
                ]
            },
        )
        self.assertEqual(import_resp.status_code, 201)
        imp = import_resp.json()
        import_id = imp["id"]
        self.assertEqual(imp["status"], "succeeded")
        self.assertEqual(imp["import_version"], 1)
        self.assertEqual(imp["destination_schema"], MANAGED_DATA_SCHEMA)
        self.assertEqual(imp["destination_table"], "orders_export_v1")
        self.assertEqual(imp["source_row_count"], 3)
        self.assertEqual(imp["imported_row_count"], 3)
        self.assertEqual(imp["imported_column_count"], 7)
        self.assertEqual(imp["column_mapping"]["Select"], "selection_flag")

        # 4. Query the actual PostgreSQL table in datapilot_data and compare with CSV
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f'SELECT id, customer_code, amount, is_paid, order_date, created_at, selection_flag '
                    f'FROM {MANAGED_DATA_SCHEMA}."orders_export_v1" ORDER BY id'
                )
            ).all()

        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][0], 1)
        self.assertEqual(rows[0][1], "0042")  # Leading zero preserved
        self.assertEqual(rows[0][2], Decimal("125.50"))
        self.assertIs(rows[0][3], True)
        self.assertEqual(rows[0][4], date(2026, 11, 18))
        self.assertEqual(rows[0][5], datetime(2026, 11, 18, 10, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(rows[0][6], "alpha")

        self.assertEqual(rows[1][1], "0007")
        self.assertIsNone(rows[1][6])  # Empty string imported as SQL NULL
        self.assertIsNone(rows[2][2])  # Empty numeric imported as SQL NULL

        # 5. Verify import history & detail APIs
        hist_resp = self.client.get(f"/api/datasets/{dataset_id}/imports")
        self.assertEqual(hist_resp.status_code, 200)
        self.assertEqual(len(hist_resp.json()), 1)
        self.assertEqual(hist_resp.json()[0]["id"], import_id)

        detail_resp = self.client.get(f"/api/datasets/{dataset_id}/imports/{import_id}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.json()["destination_table"], "orders_export_v1")

        # 6. Verify original CSV file still exists untouched
        original_file = self.temp_upload_dir / f"{dataset_id}.csv"
        self.assertTrue(original_file.exists())
        self.assertEqual(original_file.read_bytes(), csv_content)

    def test_versioning_conflict_and_atomic_failure_rollback(self):
        csv_content = b"code,val\n0042,10\nabc,20\n"
        uploaded = self._upload_sample_csv("items.csv", csv_content)
        dataset_id = uploaded["id"]

        # 1. First import succeeds -> version 1 (items_v1)
        r1 = self.client.post(f"/api/datasets/{dataset_id}/import", json={})
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.json()["import_version"], 1)
        self.assertEqual(r1.json()["destination_table"], "items_v1")

        # 2. Failed import (invalid override: 'abc' cannot be cast to INTEGER in COPY)
        r_fail = self.client.post(
            f"/api/datasets/{dataset_id}/import",
            json={"column_overrides": [{"original_name": "code", "data_type": "INTEGER"}]},
        )
        self.assertEqual(r_fail.status_code, 500)

        # Verify items_v2 was NOT left behind in PostgreSQL (atomic rollback!)
        with self.engine.connect() as conn:
            reg = conn.execute(
                text(f"SELECT to_regclass('{MANAGED_DATA_SCHEMA}.items_v2')")
            ).scalar()
            self.assertIsNone(reg)

        # Verify failed import lineage record was persisted with status='failed' and import_version=None
        hist = self.client.get(f"/api/datasets/{dataset_id}/imports").json()
        self.assertEqual(len(hist), 2)
        failed_entry = [h for h in hist if h["status"] == "failed"][0]
        self.assertIsNone(failed_entry["import_version"])
        self.assertEqual(failed_entry["failure_category"], "database_import_failed")

        # 3. Subsequent valid re-import succeeds as version 2 (items_v2), not replacing v1
        r2 = self.client.post(f"/api/datasets/{dataset_id}/import", json={})
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r2.json()["import_version"], 2)
        self.assertEqual(r2.json()["destination_table"], "items_v2")

        # 4. Custom table_name conflict -> 409 Conflict, never overwrites
        r_conflict = self.client.post(
            f"/api/datasets/{dataset_id}/import",
            json={"table_name": "items_v1"},
        )
        self.assertEqual(r_conflict.status_code, 409)

    def test_missing_dataset_and_missing_source_file_handling(self):
        missing_id = uuid.uuid4()
        self.assertEqual(self.client.post(f"/api/datasets/{missing_id}/import/preview", json={}).status_code, 404)
        self.assertEqual(self.client.post(f"/api/datasets/{missing_id}/import", json={}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/datasets/{missing_id}/imports").status_code, 404)

        # Upload then remove CSV file from disk
        uploaded = self._upload_sample_csv("gone.csv", b"a,b\n1,2\n")
        dataset_id = uploaded["id"]
        (self.temp_upload_dir / f"{dataset_id}.csv").unlink()

        self.assertEqual(self.client.post(f"/api/datasets/{dataset_id}/import/preview", json={}).status_code, 404)
        self.assertEqual(self.client.post(f"/api/datasets/{dataset_id}/import", json={}).status_code, 404)

    def test_concurrent_imports_serialize_safely_into_distinct_versions(self):
        uploaded = self._upload_sample_csv("concurrent.csv", b"x,y\n1,a\n2,b\n")
        dataset_uuid = uuid.UUID(uploaded["id"])

        def run_one():
            with self.TestingSessionLocal() as session:
                return execute_dataset_import(session, dataset_uuid, project_root=self.temp_root)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_one)
            f2 = pool.submit(run_one)
            res1 = f1.result()
            res2 = f2.result()

        versions = sorted([res1.import_version, res2.import_version])
        tables = sorted([res1.destination_table, res2.destination_table])
        self.assertEqual(versions, [1, 2])
        self.assertEqual(tables, ["concurrent_v1", "concurrent_v2"])


if __name__ == "__main__":
    unittest.main()
